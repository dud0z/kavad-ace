"""Linux 호스트 운영자가 Docker·cgroup 종료를 확인하는 읽기 우선 CLI다."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

MAX_JSON = 64 * 1024
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
JOB = re.compile(r"[A-Za-z0-9_-]{1,50}")

# Config.Env·전체 HostConfig·State.Error 등 불필요한 값은 요청하거나 출력하지 않는다.
INSPECT = '''{"id":{{json .Id}},"created_at":{{json .Created}},"hostname":{{json .Config.Hostname}},
"project":{{json (index .Config.Labels "com.docker.compose.project")}},
"service":{{json (index .Config.Labels "com.docker.compose.service")}},
"status":{{json .State.Status}},"pid":{{json .State.Pid}},"running":{{json .State.Running}},
"paused":{{json .State.Paused}},"restarting":{{json .State.Restarting}},"finished_at":{{json .State.FinishedAt}},
"pid_mode":{{json .HostConfig.PidMode}},"privileged":{{json .HostConfig.Privileged}},
"cap_add":{{json .HostConfig.CapAdd}},"cgroup_parent":{{json .HostConfig.CgroupParent}},
"cgroupns_mode":{{json .HostConfig.CgroupnsMode}},"uts_mode":{{json .HostConfig.UTSMode}},
"ipc_mode":{{json .HostConfig.IpcMode}},"network_mode":{{json .HostConfig.NetworkMode}},
"security_opt":{{json .HostConfig.SecurityOpt}},"devices":{{json .HostConfig.Devices}},"mounts":{{json .Mounts}}}'''
INFO = '''{"name":{{json .Name}},"os":{{json .OperatingSystem}},"os_type":{{json .OSType}},
"kernel":{{json .KernelVersion}},"cgroup_version":{{json .CgroupVersion}},"cgroup_driver":{{json .CgroupDriver}},
"security":{{json .SecurityOptions}},"swarm":{{json .Swarm.LocalNodeState}}}'''


class Refused(ValueError):
    """추정으로 예약을 반환하지 않는다."""


def docker(*arguments: str, payload: bytes | None = None) -> str:
    try:
        completed = subprocess.run(["docker", *arguments], input=payload, capture_output=True,
            timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Refused("Docker 명령을 제한 시간 안에 확인하지 못했습니다.") from exc
    if completed.returncode or len(completed.stdout) > MAX_JSON:
        raise Refused("Docker 조회 또는 private CLI가 요청을 거부했습니다. 내부 출력은 표시하지 않습니다.")
    return completed.stdout.decode("utf-8").strip()


def docker_json(*arguments: str, payload: bytes | None = None) -> Any:
    try:
        return json.loads(docker(*arguments, payload=payload))
    except (ValueError, UnicodeError) as exc:
        raise Refused("Docker 또는 private CLI의 JSON 응답을 확인하지 못했습니다.") from exc


def read_small(path: Path, limit: int = 4096) -> str:
    with path.open(encoding="ascii") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise Refused("호스트 근거 파일이 예상 크기를 넘습니다.")
    return value.strip()


def host_environment() -> dict[str, str]:
    if not sys.platform.startswith("linux") or not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise Refused("native Linux 호스트의 root 운영 권한이 필요합니다.")
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        raise Refused("컨테이너 안에서는 호스트 종료 근거를 수집할 수 없습니다.")
    if Path("/run/systemd/container").exists():
        raise Refused("중첩 컨테이너 호스트 구성은 지원하지 않습니다.")
    if read_small(Path("/proc/1/comm")) not in ("systemd", "init"):
        raise Refused("지원하는 native 호스트 PID 1 구성이 아닙니다.")
    if any(os.environ.get(name) for name in ("DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")):
        raise Refused("Docker 접속 환경 덮어쓰기는 지원하지 않습니다. 로컬 Unix context를 선택하세요.")
    context = docker("context", "show")
    endpoint = docker_json("context", "inspect", context, "--format", "{{json .Endpoints.docker.Host}}")
    if endpoint not in ("unix:///var/run/docker.sock", "unix:///run/docker.sock"):
        raise Refused("기본 로컬 Unix Docker socket만 지원합니다.")
    socket_info = Path(endpoint.removeprefix("unix://")).stat()
    if not stat.S_ISSOCK(socket_info.st_mode) or socket_info.st_uid != 0:
        raise Refused("root 소유의 로컬 Docker socket을 확인하지 못했습니다.")
    config_path = Path("/etc/docker/daemon.json")
    if config_path.exists():
        config = json.loads(read_small(config_path, 32768))
        if not isinstance(config, dict) or config.get("cgroup-parent") or config.get("userns-remap"):
            raise Refused("custom cgroup parent 또는 user namespace Docker 구성은 지원하지 않습니다.")
    daemon_pid = read_small(Path("/run/docker.pid"), 16)
    if not daemon_pid.isdecimal() or read_small(Path(f"/proc/{daemon_pid}/comm")) != "dockerd":
        raise Refused("기본 PID 파일의 로컬 Docker daemon을 확인하지 못했습니다.")
    arguments = read_small(Path(f"/proc/{daemon_pid}/cmdline"), 32768).split("\x00")
    for index, argument in enumerate(arguments):
        if argument.split("=", 1)[0] in ("--cgroup-parent", "--userns-remap"):
            raise Refused("명령행으로 지정한 custom cgroup·사용자 namespace는 지원하지 않습니다.")
        if argument.split("=", 1)[0] == "--config-file":
            source = argument.split("=", 1)[1] if "=" in argument else arguments[index + 1] if index + 1 < len(arguments) else None
            if source != "/etc/docker/daemon.json":
                raise Refused("기본 경로 밖의 Docker daemon 설정은 지원하지 않습니다.")
    info = docker_json("info", "--format", INFO)
    if (not isinstance(info, dict) or info.get("name") != socket.gethostname() or info.get("kernel") != os.uname().release
            or info.get("os_type") != "linux" or "docker desktop" in str(info.get("os", "")).lower()
            or info.get("cgroup_version") != "2" or info.get("cgroup_driver") not in ("systemd", "cgroupfs")
            or any("rootless" in str(value).lower() or "userns" in str(value).lower() for value in info.get("security") or [])
            or info.get("swarm") not in ("inactive", "")):
        raise Refused("같은 native 호스트의 기본 cgroup v2 Docker 구성을 확인하지 못했습니다.")
    mounts = read_small(Path("/proc/self/mountinfo"), 65536)
    if not any(" /sys/fs/cgroup " in line and " - cgroup2 " in line for line in mounts.splitlines()):
        raise Refused("호스트 cgroup v2 마운트를 확인하지 못했습니다.")
    if not Path("/sys/fs/cgroup/cgroup.controllers").is_file():
        raise Refused("cgroup v2의 호스트 루트를 확인하지 못했습니다.")
    boot, machine = read_small(Path("/proc/sys/kernel/random/boot_id")), read_small(Path("/etc/machine-id"))
    if not BOOT.fullmatch(boot) or not HEX32.fullmatch(machine):
        raise Refused("현재 호스트의 부팅·machine-id 형식을 확인하지 못했습니다.")
    return {"boot_id": boot, "machine_id": machine, "cgroup_driver": info["cgroup_driver"]}


def inspect_container(container_id: str) -> dict[str, Any]:
    if not HEX64.fullmatch(container_id):
        raise Refused("Docker 전체 컨테이너 ID가 필요합니다.")
    value = docker_json("inspect", "--format", INSPECT, container_id)
    if not isinstance(value, dict) or value.get("id") != container_id:
        raise Refused("Docker 컨테이너 신원이 일치하지 않습니다.")
    return value


def assert_standard_container(entry: dict[str, Any], project: str, service: str) -> None:
    if (entry.get("project") != project or entry.get("service") != service
            or entry.get("privileged") is not False or entry.get("pid_mode") not in ("", "private")
            or entry.get("uts_mode") not in ("", "private") or entry.get("ipc_mode") != "private"
            or entry.get("cgroupns_mode") not in ("", "private") or entry.get("cgroup_parent")
            or entry.get("network_mode") == "host" or str(entry.get("network_mode", "")).startswith("container:")
            or any(str(capability).upper().removeprefix("CAP_") in ("SYS_ADMIN", "ALL") for capability in entry.get("cap_add") or [])
            or any("unconfined" in str(option).lower() for option in entry.get("security_opt") or [])
            or entry.get("devices")):
        raise Refused("표준 Compose의 private 컨테이너만 회복할 수 있습니다.")
    for mount in entry.get("mounts") or []:
        storage = mount.get("Type") == "volume" and mount.get("Destination") == "/app/storage"
        host_id = (mount.get("Type") == "bind" and mount.get("Source") == "/etc/machine-id"
                   and mount.get("Destination") == "/run/kavad-host-id" and mount.get("RW") is False)
        if not storage and not host_id:
            raise Refused("호스트 PID·sys·cgroup·socket을 포함한 비표준 마운트는 지원하지 않습니다.")


def api_container(project: str) -> str:
    ids = docker("ps", "--no-trunc", "-q", "--filter", f"label=com.docker.compose.project={project}",
                 "--filter", "label=com.docker.compose.service=api").split()
    if len(ids) != 1:
        raise Refused("해당 Compose 프로젝트의 실행 중 API 컨테이너 한 개가 필요합니다.")
    entry = inspect_container(ids[0])
    assert_standard_container(entry, project, "api")
    if entry.get("status") != "running" or entry.get("running") is not True or entry.get("paused") or entry.get("restarting"):
        raise Refused("API 컨테이너가 안정적으로 실행 중이어야 합니다.")
    return ids[0]


def backend(api: str, action: str, *, job_id: str | None = None, proof: dict[str, Any] | None = None) -> dict[str, Any]:
    arguments = ["exec", "-i", api, "python", "-m", "scripts.worker_recovery", action]
    if job_id is not None:
        arguments.extend(["--job-id", job_id])
    payload = json.dumps(proof, separators=(",", ":")).encode() if proof is not None else None
    if payload is not None and len(payload) > MAX_JSON:
        raise Refused("종료 근거가 입력 한도를 넘습니다.")
    result = docker_json(*arguments, payload=payload)
    if not isinstance(result, dict) or result.get("status") != "OK" or not isinstance(result.get("execution"), dict):
        raise Refused("private 회복 CLI의 결과를 확인하지 못했습니다.")
    return result["execution"]


def assert_description(description: dict[str, Any], job_id: str) -> None:
    if (description.get("job_id") != job_id or description.get("pool_paused") is not True
            or description.get("attempt_token") != description.get("reservation_token")
            or not isinstance(description.get("attempt_token"), str) or not HEX32.fullmatch(description["attempt_token"])
            or description.get("gpu_uuid") and description.get("gpu_enabled") is not False):
        raise Refused("풀 중지·GPU 비활성·같은 실행 시도의 예약을 먼저 확인하세요.")
    repeated = description.get("state") == "EXITED" and description.get("recovered") is True
    if (description.get("state") not in ("UNVERIFIED", "EXITED")
            or not repeated and description.get("state") != "UNVERIFIED"
            or description.get("reservation_state") != ("RELEASED" if repeated else "HELD")):
        raise Refused("미확인 실행의 보유 예약만 회복할 수 있습니다.")


def date(value: Any) -> datetime.datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise Refused("UTC 종료 시각이 필요합니다.")
    try:
        parsed = datetime.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(datetime.UTC)
    except ValueError as exc:
        raise Refused("UTC 종료 시각을 해석하지 못했습니다.") from exc


def cgroup_receipt(container_id: str, driver: str, *, root: Path = Path("/sys/fs/cgroup")) -> dict[str, str]:
    if not HEX64.fullmatch(container_id) or driver not in ("systemd", "cgroupfs"):
        raise Refused("기본 cgroup 경로를 결정할 수 없습니다.")
    relative = f"system.slice/docker-{container_id}.scope" if driver == "systemd" else f"docker/{container_id}"
    path = root / relative
    if not path.parent.is_dir() or root.resolve() != root.absolute() or path.resolve() != path.absolute():
        raise Refused("cgroup 경로가 없거나 symlink·비표준 부모를 사용합니다.")
    canonical = f"/sys/fs/cgroup/{relative}"
    if not path.exists():
        return {"cgroup_path": canonical, "cgroup_state": "ABSENT"}
    values: dict[str, str] = {}
    for line in read_small(path / "cgroup.events").splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[0] in values:
            raise Refused("cgroup.events를 모호하지 않게 읽지 못했습니다.")
        values[parts[0]] = parts[1]
    if values.get("populated") != "0" or values.get("frozen", "0") != "0":
        raise Refused("cgroup 하위 트리에 실행이 남아 있거나 동결 상태입니다.")
    return {"cgroup_path": canonical, "cgroup_state": "EMPTY"}


def collect_proof(project: str, description: dict[str, Any], host: dict[str, str]) -> dict[str, Any]:
    identity = description.get("identity")
    if not isinstance(identity, dict) or not isinstance(identity.get("host_boot_id"), str) or not BOOT.fullmatch(identity["host_boot_id"]):
        raise Refused("실행 당시 부팅 기록이 없습니다.")
    machine_id = identity.get("host_machine_id")
    if machine_id is not None and machine_id != host["machine_id"]:
        raise Refused("실행 기록과 다른 호스트입니다.")
    proof: dict[str, Any] = {"version": 1, "job_id": description["job_id"], "attempt_token": description["attempt_token"],
        "started_at": description["started_at"], "worker_instance": description["worker_instance"], "identity": identity,
        "project": project, "host_boot_id": host["boot_id"], "host_machine_id": host["machine_id"], "worker": None}
    if identity["host_boot_id"] != host["boot_id"]:
        if not isinstance(machine_id, str) or not HEX32.fullmatch(machine_id):
            raise Refused("재부팅 경로에는 실행 당시에 저장한 host machine-id가 필요합니다.")
        proof["kind"] = "HOST_REBOOT"
    else:
        hostname = identity.get("container_hostname")
        if not isinstance(hostname, str) or not re.fullmatch(r"[0-9a-f]{12}", hostname):
            raise Refused("Docker 기본 12자리 컨테이너 호스트명이 기록되지 않았습니다.")
        candidates = docker("ps", "-a", "--no-trunc", "-q", "--filter", f"id={hostname}").split()
        if len(candidates) != 1 or not candidates[0].startswith(hostname):
            raise Refused("옛 워커 컨테이너를 유일하게 찾지 못했습니다. 삭제된 컨테이너는 추정하지 않습니다.")
        worker = inspect_container(candidates[0])
        assert_standard_container(worker, project, "worker")
        if (worker.get("hostname") != hostname or worker.get("status") != "exited" or worker.get("pid") != 0
                or worker.get("running") is not False or worker.get("paused") is not False or worker.get("restarting") is not False):
            raise Refused("워커 컨테이너가 완전히 종료되지 않았습니다.")
        now = datetime.datetime.now(datetime.UTC)
        if not date(worker.get("created_at")) <= date(description["started_at"]) <= date(worker.get("finished_at")) <= now + datetime.timedelta(seconds=5):
            raise Refused("Docker 생성·실행 시작·종료 시각이 일치하지 않습니다.")
        receipt = cgroup_receipt(worker["id"], host["cgroup_driver"])
        # 조회 사이의 재시작이나 컨테이너 교체도 거부한다.
        if inspect_container(worker["id"]) != worker:
            raise Refused("확인 중 워커 상태가 바뀌었습니다. 다시 조회하세요.")
        fields = ("id", "hostname", "project", "service", "created_at", "finished_at", "status", "pid", "running", "paused", "restarting")
        proof["kind"] = "CONTAINER_CGROUP_EMPTY"
        proof["worker"] = {**{key: worker[key] for key in fields}, "safe_topology": True,
                           "cgroup_driver": host["cgroup_driver"], **receipt}
    proof["checked_at"] = datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z")
    return proof


def recover(project: str, job_id: str, *, apply: bool = False) -> dict[str, Any]:
    if not PROJECT.fullmatch(project) or not JOB.fullmatch(job_id):
        raise Refused("Compose 프로젝트·작업 식별자가 올바르지 않습니다.")
    host = host_environment()
    api = api_container(project)
    description = backend(api, "describe", job_id=job_id)
    assert_description(description, job_id)
    if description["state"] == "EXITED":
        return {"status": "ALREADY_EXITED", "job_id": job_id, "changed": False}
    proof = collect_proof(project, description, host)
    if backend(api, "describe", job_id=job_id) != description:
        raise Refused("확인 중 실행·예약·정책이 바뀌었습니다. 다시 조회하세요.")
    if apply:
        confirmed = backend(api, "apply", proof=proof)
        if confirmed.get("state") != "EXITED" or confirmed.get("reservation_state") != "RELEASED":
            raise Refused("확정 결과를 확인하지 못했습니다. 재조회 전에는 재시작하지 마세요.")
    return {"status": "APPLIED" if apply else "DRY_RUN", "job_id": job_id, "changed": apply,
            "proof_kind": proof["kind"], "checked_at": proof["checked_at"],
            "authority": "호스트 Docker exec 운영 권한을 신뢰하며 위조 방지 원격 증명이 아닙니다."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="중지한 워커의 종료 근거 확인. 기본값은 DB를 바꾸지 않는 dry-run")
    parser.add_argument("--project", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(recover(args.project, args.job_id, apply=args.apply), ensure_ascii=False))
        return 0
    except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        detail = str(exc) if isinstance(exc, Refused) else "호스트의 읽기 전용 종료 근거를 확인하지 못했습니다."
        print(json.dumps({"status": "REFUSED", "detail": detail}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
