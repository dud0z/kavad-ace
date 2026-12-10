"""Linux /proc 정보와 pidfd로 프로세스 재사용을 구분한다."""
from __future__ import annotations

import mmap
import os
import signal
import sys
import uuid
from pathlib import Path
from typing import Any

PROC = Path("/proc")
INSTANCE_ENV = "KAVAD_WORKER_INSTANCE"


def worker_instance() -> str:
    """워커 주 프로세스에서 만든 값을 prefork 자식에게 상속한다."""
    value = os.environ.get(INSTANCE_ENV)
    if not value:
        value = uuid.uuid4().hex
        os.environ[INSTANCE_ENV] = value
    return value


def namespace_identity() -> dict[str, str]:
    return {"host_boot_id": (PROC / "sys/kernel/random/boot_id").read_text().strip(),
            "pid_namespace": os.readlink(PROC / "self/ns/pid")}


def runtime_supported() -> bool:
    """운영 실행은 PID 재사용 방지 신호 기능을 갖춘 Linux에서만 허용한다."""
    if not sys.platform.startswith("linux") or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        return False
    try:
        namespace_identity()
        descriptor = os.pidfd_open(os.getpid())
        os.close(descriptor)
        return read_process(os.getpid()) is not None
    except OSError:
        return False


def parse_stat(value: str) -> dict[str, Any]:
    # comm에는 공백과 괄호가 들어갈 수 있어 마지막 닫는 괄호 뒤부터 해석한다.
    prefix, separator, tail = value.rpartition(") ")
    if not separator:
        raise ValueError("프로세스 상태 형식이 올바르지 않습니다.")
    fields = tail.split()
    return {"pid": int(prefix.split("(", 1)[0].strip()),
            "state": fields[0], "ppid": int(fields[1]), "pgid": int(fields[2]),
            "sid": int(fields[3]), "start_ticks": int(fields[19]),
            "rss_bytes": max(0, int(fields[21])) * mmap.PAGESIZE}


def read_process(pid: int) -> dict[str, Any] | None:
    try:
        return parse_stat((PROC / str(pid) / "stat").read_text())
    except (FileNotFoundError, ProcessLookupError):
        return None


def process_identity(pid: int | None = None) -> dict[str, Any]:
    info = read_process(os.getpid() if pid is None else pid)
    if info is None:
        raise ProcessLookupError("프로세스가 이미 종료되었습니다.")
    return {**namespace_identity(), **info}


def same_namespace(identity: dict[str, Any]) -> bool:
    try:
        current = namespace_identity()
        return all(identity.get(key) == current[key] for key in current)
    except OSError:
        return False


def same_process(expected: dict[str, Any], observed: dict[str, Any] | None) -> bool:
    return bool(observed and int(expected.get("pid", -1)) == observed["pid"]
                and int(expected.get("start_ticks", -1)) == observed["start_ticks"])


def identity_alive(identity: dict[str, Any]) -> bool | None:
    """다른 부팅·네임스페이스나 접근 실패는 부재 증거로 취급하지 않는다."""
    if not same_namespace(identity):
        return None
    try:
        observed = read_process(int(identity["pid"]))
        return same_process(identity, observed) and observed is not None and observed["state"] not in ("Z", "X")
    except (OSError, ValueError, KeyError):
        return None


def scan_processes() -> tuple[dict[int, dict[str, Any]], bool]:
    processes: dict[int, dict[str, Any]] = {}
    complete = True
    try:
        entries = list(PROC.iterdir())
    except OSError:
        return processes, False
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        try:
            info = read_process(int(entry.name))
            if info is not None:
                processes[info["pid"]] = info
        except (OSError, ValueError, IndexError):
            complete = False
    return processes, complete


def discover_tree(root: dict[str, Any], known: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], bool]:
    """관측한 모든 세션의 세대를 보존하고 신원이 이어지는 구성원만 새로 채택한다."""
    if not same_namespace(root):
        return list(known or []), False
    processes, complete = scan_processes()
    namespace = namespace_identity()
    root_key = (int(root["pid"]), int(root["start_ticks"]))
    tracked = {root_key: dict(root)}
    sessions: dict[int, dict[str, Any]] = {}

    def remember_session(sid: int, leader_birth: int | None = None) -> None:
        entry = sessions.setdefault(sid, {"sid": sid, "leader_start_ticks": None,
                                          "tombstoned": True, "reuse_detected": False})
        if leader_birth is not None:
            previous = entry["leader_start_ticks"]
            if previous is not None and previous != leader_birth:
                entry["reuse_detected"] = True
            elif previous is None:
                entry["leader_start_ticks"] = leader_birth

    # 종료된 리더의 세션도 지우지 않는다. 감독자와 watchdog의 별도 관측도 합친다.
    for item in [root, *(known or [])]:
        for previous in item.get("observed_sessions") or []:
            sid = int(previous["sid"])
            remember_session(sid, previous.get("leader_start_ticks"))
            sessions[sid]["reuse_detected"] |= bool(previous.get("reuse_detected"))
        key = (int(item["pid"]), int(item["start_ticks"]))
        tracked[key] = dict(item)
        if all(item.get(name) == value for name, value in namespace.items()):
            sid = int(item["sid"])
            remember_session(sid, key[1] if key[0] == sid else None)
        else:
            complete = False

    owned: dict[int, dict[str, Any]] = {}
    for key, expected in tracked.items():
        observed = processes.get(key[0])
        if (all(expected.get(name) == value for name, value in namespace.items())
                and same_process(expected, observed) and observed is not None):
            owned[key[0]] = observed
            tracked[key] = {**namespace, **observed}

    changed = True
    while changed:
        changed = False
        # SID 숫자보다 먼저 현재 확인된 부모·자식 관계로 소유권을 확장한다.
        for pid, info in processes.items():
            parent = owned.get(info["ppid"])
            if pid not in owned and parent is not None and info["start_ticks"] >= parent["start_ticks"]:
                owned[pid] = info
                tracked[(pid, info["start_ticks"])] = {**namespace, **info}
                changed = True
        for pid, info in owned.items():
            remember_session(int(info["sid"]), info["start_ticks"] if pid == info["sid"] else None)
        for sid, session in sessions.items():
            leader = processes.get(sid)
            birth = session["leader_start_ticks"]
            if leader is not None and birth is not None and leader["start_ticks"] != birth:
                session["reuse_detected"] = True
            # 같은 시작 시각의 알려진 구성원이 여전히 이 세션에 있을 때만 연속성이 있다.
            anchored = any(info["sid"] == sid for info in owned.values())
            session["tombstoned"] = not anchored
            if not anchored or session["reuse_detected"]:
                continue
            for pid, info in processes.items():
                if (pid not in owned and info["sid"] == sid
                        and (birth is None or info["start_ticks"] >= birth)):
                    owned[pid] = info
                    tracked[(pid, info["start_ticks"])] = {**namespace, **info}
                    changed = True

    # 리더가 없다는 사실은 세대 일치의 증거가 아니다. 모호한 구성원은 신호 대상에서 제외한다.
    for pid, info in processes.items():
        if info["sid"] in sessions and pid not in owned:
            complete = False
    tracked[root_key]["observed_sessions"] = list(sessions.values())
    return list(tracked.values()), complete


def signal_process(identity: dict[str, Any], signum: int) -> bool:
    """pidfd를 연 뒤 정체성을 다시 검사하여 다른 PID 소유자에게 신호를 보내지 않는다."""
    if not same_namespace(identity):
        return False
    descriptor = None
    try:
        descriptor = getattr(os, "pidfd_open")(int(identity["pid"]))
        if not same_process(identity, read_process(int(identity["pid"]))):
            return False
        getattr(signal, "pidfd_send_signal")(descriptor, signum)
        return True
    except ProcessLookupError:
        return True
    except (OSError, KeyError, ValueError):
        return False
    finally:
        if descriptor is not None:
            os.close(descriptor)
