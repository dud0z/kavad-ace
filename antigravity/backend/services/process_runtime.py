"""Celery 작업을 별도 Linux 프로세스에서 감독하고 실제 종료 후에만 확정한다."""
from __future__ import annotations

import json
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from services.process_identity import (
    discover_tree, identity_alive, namespace_identity, process_identity,
    runtime_supported, same_namespace, signal_process, worker_instance,
)

logger = logging.getLogger("kavad.process_runtime")
BACKEND_DIR = Path(__file__).resolve().parents[1]


def runtime_limits() -> dict[str, float | int]:
    from config import settings
    return {
        "ram_limit_bytes": int(settings.JOB_RAM_LIMIT_MB) * 1024 * 1024,
        "wall_timeout_seconds": float(settings.JOB_WALL_TIMEOUT_SECONDS),
        "poll_interval_seconds": float(settings.JOB_POLL_INTERVAL_SECONDS),
        "stop_grace_seconds": float(settings.JOB_STOP_GRACE_SECONDS),
        "start_timeout_seconds": float(settings.JOB_START_TIMEOUT_SECONDS),
    }


def _runner_command(job_id: str, token: str, hostname: str, parent: dict, ready_fd: int,
                    timeout: float) -> list[str]:
    return [sys.executable, "-m", "job_runner", job_id, token, hostname,
            json.dumps(parent, separators=(",", ":")), str(ready_fd), str(timeout)]


def _runner_environment(allocation: dict | None) -> dict[str, str]:
    from services.resource_runtime import is_physical_gpu_uuid
    platform = "CPU" if allocation is None else allocation.get("resolved_platform")
    gpu_uuid = None if allocation is None else allocation.get("gpu_uuid")
    if platform not in ("CPU", "Reference", "CUDA"):
        raise ValueError("예약된 실행 플랫폼을 확인할 수 없습니다.")
    if (platform == "CUDA" and not is_physical_gpu_uuid(gpu_uuid)) or (platform != "CUDA" and gpu_uuid):
        raise ValueError("예약 GPU UUID와 실행 플랫폼이 일치하지 않습니다.")
    environment = os.environ.copy()
    environment.update(CUDA_VISIBLE_DEVICES=gpu_uuid or "", KAVAD_JOB_PLATFORM=platform,
                       KAVAD_JOB_GPU_UUID=gpu_uuid or "")
    return environment


def _spawn_runner(job_id: str, token: str, hostname: str, parent: dict,
                  timeout: float, allocation: dict | None = None) -> tuple[subprocess.Popen, int]:
    environment = _runner_environment(allocation)
    ready_read, ready_write = os.pipe()
    try:
        process = subprocess.Popen(
            _runner_command(job_id, token, hostname, parent, ready_write, timeout),
            cwd=BACKEND_DIR, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=(ready_write,), env=environment,
        )
    except BaseException:
        os.close(ready_read)
        raise
    finally:
        os.close(ready_write)
    return process, ready_read


def _wait_ready(process: subprocess.Popen, descriptor: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    received = b""
    try:
        while len(received) < 6 and process.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
                return False
            chunk = os.read(descriptor, 6 - len(received))
            if not chunk:
                return False
            received += chunk
        return received == b"READY\n"
    finally:
        os.close(descriptor)


def _live_members(known: list[dict]) -> tuple[list[dict], bool]:
    live = []
    verified = True
    for member in known:
        alive = identity_alive(member)
        if alive is None:
            verified = False
        elif alive:
            live.append(member)
    return live, verified


def stop_tree(root: dict, known: list[dict], limits: dict,
              observe: Callable[[list[dict]], None] | None = None) -> tuple[bool, list[dict]]:
    """TERM 유예 후 KILL을 보내고, 관측된 세션·자손의 부재를 재확인한다."""
    grace = float(limits["stop_grace_seconds"])
    poll = float(limits["poll_interval_seconds"])
    started = time.monotonic()
    deadline = started + grace + max(2.0, grace)
    empty_observations = 0
    while True:
        known, complete = discover_tree(root, known)
        live, identities_verified = _live_members(known)
        if observe:
            observe(known)
        if not live and complete and identities_verified:
            empty_observations += 1
            if empty_observations >= 2:
                return True, known
        else:
            empty_observations = 0
        if time.monotonic() >= deadline:
            return False, known
        signum = signal.SIGTERM if time.monotonic() - started < grace else getattr(signal, "SIGKILL", 9)
        # 자손부터 중단해 부모가 새로운 도구를 계속 생성할 수 있는 시간을 줄인다.
        for member in reversed(live):
            signal_process(member, signum)
        time.sleep(min(poll, max(0.01, deadline - time.monotonic())))


def _safe_finish(job_id: str, token: str, exit_code: int | None, verified: bool,
                 reason: str | None, details: dict) -> None:
    from services.job_execution import finish_execution
    try:
        finish_execution(job_id, token, exit_code, verified, reason, details)
    except Exception:
        # DB 복구 후 guardian이 같은 토큰을 재조정할 수 있도록 확정하지 않는다.
        logger.exception("작업 %s 실행 종료 상태를 기록하지 못했습니다.", job_id)


class _BudgetWatchdog:
    """DB 호출이 멈춰도 로컬 시간·메모리·제어 응답 한도는 계속 감시한다."""

    def __init__(self, root: dict, limits: dict, started: float):
        self.root, self.limits, self.started = root, limits, started
        self.last_control = time.monotonic()
        self.reason: str | None = None
        self.peak_rss = 0
        self.known: list[dict] = [root]
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name="kavad-budget-watchdog", daemon=True)
        self.thread.start()

    def control_observed(self) -> None:
        self.last_control = time.monotonic()

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join(timeout=0.5)

    def _run(self) -> None:
        known = [self.root]
        poll = float(self.limits["poll_interval_seconds"])
        try:
            while not self.stopped.wait(poll):
                known, complete = discover_tree(self.root, known)
                self.known = known
                live, verified = _live_members(known)
                rss = sum(int(member.get("rss_bytes", 0)) for member in live)
                self.peak_rss = max(self.peak_rss, rss)
                now = time.monotonic()
                if not complete or not verified:
                    self.reason = "EXECUTION_CHECK_REQUIRED"
                elif rss > int(self.limits["ram_limit_bytes"]):
                    self.reason = "RESOURCE_LIMIT_RAM"
                elif now - self.started > float(self.limits["wall_timeout_seconds"]):
                    self.reason = "RESOURCE_LIMIT_TIME"
                elif now - self.last_control > float(self.limits["start_timeout_seconds"]):
                    self.reason = "CONTROL_UNAVAILABLE"
                if self.reason:
                    _, self.known = stop_tree(self.root, known, self.limits)
                    return
        except Exception:
            self.reason = "EXECUTION_CHECK_REQUIRED"
            # 관측 실패에서도 이미 확인한 소유 프로세스에는 중단을 시도한다.
            for member in reversed(known):
                signal_process(member, getattr(signal, "SIGKILL", 9))


def supervise_job(job_id: str, worker_hostname: str, redelivered: bool = False) -> None:
    """단일 토큰 획득, 시작 승인, 예산·취소 감시, 종료 증명을 한 경로에서 수행한다."""
    from services.job_execution import (
        claim_execution, execution_snapshot, heartbeat_execution, request_stop, start_execution,
    )
    from services.resources import allocation_for_job
    allocation = allocation_for_job(job_id)
    limits = runtime_limits()
    if allocation is not None:
        reserved_ram = allocation.get("ram_limit_bytes")
        if isinstance(reserved_ram, bool) or not isinstance(reserved_ram, int) or reserved_ram <= 0:
            raise ValueError("예약된 작업 메모리 한도를 확인할 수 없습니다.")
        limits["ram_limit_bytes"] = reserved_ram
        # 예약 불일치는 토큰과 자식 실행기를 만들기 전에 거부한다.
        _runner_environment(allocation)
    supported = runtime_supported()
    identity: dict[str, Any] = {"worker_instance": worker_instance()}
    if supported:
        identity.update(namespace_identity())
        identity["supervisor"] = process_identity()
    token = claim_execution(job_id, worker_hostname, identity, limits)
    if token is None:
        return
    if allocation is not None and any(key in limits and limits[key] != allocation.get(key)
                                      for key in ("gpu_uuid", "resolved_platform")):
        _safe_finish(job_id, token, None, True, "START_FAILED", {"spawned": False, "allocation_mismatch": True})
        return
    if not supported:
        _safe_finish(job_id, token, None, True, "RUNTIME_UNSUPPORTED", {"spawned": False})
        return

    process = None
    root = None
    known: list[dict] = []
    reason = None
    verified = False
    control_ok = True
    peak_rss = 0
    start = time.monotonic()
    ready_descriptor = None
    watchdog = None

    def observe(members: list[dict]) -> None:
        nonlocal control_ok
        try:
            if not heartbeat_execution(job_id, token, tracked_descendants=members):
                control_ok = False
        except Exception:
            control_ok = False

    try:
        process, ready_descriptor = _spawn_runner(
            job_id, token, worker_hostname, identity["supervisor"], float(limits["start_timeout_seconds"]), allocation)
        root = process_identity(process.pid)
        # setsid가 확인되지 않으면 다른 작업과 공유된 세션을 추적하지 않는다.
        if root["sid"] != root["pid"] or root["pgid"] != root["pid"]:
            raise RuntimeError("독립 작업 세션을 확인할 수 없습니다.")
        known = [root]
        identity.update(runner=root, tracked_descendants=known)
        watchdog = _BudgetWatchdog(root, limits, start)
        ready_fd = ready_descriptor
        ready_descriptor = None
        if not _wait_ready(process, ready_fd, float(limits["start_timeout_seconds"])):
            reason = "START_FAILED"
        elif not start_execution(job_id, token, identity):
            reason = "CANCELLED"
        elif watchdog.reason:
            reason = watchdog.reason
        else:
            watchdog.control_observed()
            assert process.stdin is not None
            process.stdin.write(b"GO\n")
            process.stdin.flush()
            process.stdin.close()
            while True:
                if watchdog.reason:
                    reason = watchdog.reason
                    control_ok = reason not in ("CONTROL_UNAVAILABLE", "EXECUTION_CHECK_REQUIRED")
                    break
                exit_code = process.poll()
                known, complete = discover_tree(root, [*known, *watchdog.known])
                live, identities_verified = _live_members(known)
                rss = sum(int(member.get("rss_bytes", 0)) for member in live)
                peak_rss = max(peak_rss, rss)
                snapshot = execution_snapshot(job_id, token)
                if snapshot is None:
                    reason = "CONTROL_UNAVAILABLE"
                    control_ok = False
                elif snapshot.get("job_status") == "CANCEL_REQUESTED":
                    reason = "CANCELLED"
                elif snapshot.get("state") == "STOPPING":
                    reason = snapshot.get("stop_reason") or "CANCELLED"
                elif snapshot.get("state") != "RUNNING":
                    reason = "EXECUTION_CHECK_REQUIRED"
                    control_ok = False
                elif rss > int(limits["ram_limit_bytes"]):
                    reason = "RESOURCE_LIMIT_RAM"
                elif time.monotonic() - start > float(limits["wall_timeout_seconds"]):
                    reason = "RESOURCE_LIMIT_TIME"
                elif not complete or not identities_verified:
                    reason = "EXECUTION_CHECK_REQUIRED"
                    control_ok = False
                if not heartbeat_execution(job_id, token, rss_bytes=rss, peak_rss_bytes=peak_rss,
                                           tracked_descendants=known):
                    reason = "CONTROL_UNAVAILABLE"
                    control_ok = False
                watchdog.control_observed()
                if watchdog.reason:
                    reason = watchdog.reason
                    control_ok = reason not in ("CONTROL_UNAVAILABLE", "EXECUTION_CHECK_REQUIRED")
                if reason:
                    break
                if exit_code is not None:
                    if live:
                        reason = "PROCESS_EXIT"
                    else:
                        # 종료 직후의 fork 경합을 줄이기 위해 별도 정지 확인 경로를 거친다.
                        verified, known = stop_tree(root, known, limits, observe)
                    break
                time.sleep(float(limits["poll_interval_seconds"]))
    except BaseException as exc:
        reason = reason or ("START_FAILED" if process is None else "CONTROL_UNAVAILABLE")
        control_ok = False
        logger.exception("작업 %s 프로세스 감독 오류: %s", job_id, exc)
    finally:
        if ready_descriptor is not None:
            os.close(ready_descriptor)
        if process is not None and process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        if root is not None and watchdog is not None:
            known, _ = discover_tree(root, [*known, *watchdog.known])
        if watchdog is not None and watchdog.reason:
            reason = watchdog.reason
            if reason in ("CONTROL_UNAVAILABLE", "EXECUTION_CHECK_REQUIRED"):
                control_ok = False
        if reason:
            try:
                request_stop(job_id, token, reason)
            except Exception:
                control_ok = False
        if process is not None:
            if root is None:
                # Popen은 소유한 자식 핸들을 유지한다. DB에 GO를 주지 않은 시작 실패다.
                process.kill()
                process.wait(timeout=max(2.0, float(limits["stop_grace_seconds"])))
                verified = process.returncode is not None
            elif not verified:
                verified, known = stop_tree(root, known, limits, observe)
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                verified = False
        else:
            verified = True
        if watchdog is not None:
            peak_rss = max(peak_rss, watchdog.peak_rss)
            watchdog.stop()
            if root is not None:
                known, complete = discover_tree(root, [*known, *watchdog.known])
                live, identities_verified = _live_members(known)
                # 별도 감시자가 마지막에 관측한 세션도 최종 종료 증명에 포함한다.
                if live or not complete or not identities_verified:
                    verified = False
        # DB 제어가 끊기면 실제 트리가 종료되어도 자동 재실행 허용 상태로 바꾸지 않는다.
        _safe_finish(job_id, token, None if process is None else process.returncode,
                     verified and control_ok, reason,
                     {"peak_rss_bytes": peak_rss, "wall_seconds": time.monotonic() - start,
                      "tracked_descendants": known, "control_verified": control_ok})


class WorkerGuardian:
    """Celery 주 프로세스에서 죽은 감독자의 잔여 프로세스를 회수한다."""

    def __init__(self, worker_hostname: str, concurrency: int = 1):
        self.worker_hostname = worker_hostname
        self.concurrency = concurrency
        self.worker_instance = worker_instance()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name="kavad-job-guardian", daemon=True)
        self.telemetry_thread = threading.Thread(target=self._observe_runtime, name="kavad-resource-observer", daemon=True)

    def start(self) -> None:
        self.telemetry_thread.start()
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join(timeout=5)
        self.telemetry_thread.join(timeout=5)

    def _observe_runtime(self) -> None:
        from services.resource_runtime import runtime_snapshot
        from services.resources import record_worker_runtime
        interval = 5.0
        while not self.stopped.is_set():
            try:
                snapshot = runtime_snapshot(self.concurrency)
                snapshot["hostname"] = self.worker_hostname
                record_worker_runtime(snapshot)
            except Exception:
                # 관측·DB 실패가 예약을 반환하거나 종료 증명을 대신하지 않는다.
                logger.exception("워커 자원 관측을 기록하지 못했습니다.")
            self.stopped.wait(interval)

    def _run(self) -> None:
        from config import settings
        from job_engine import job_engine
        # API가 없는 CLI 워커도 영속 outbox를 진행한다. 무거운 핸들러는 가져오지 않는다.
        next_dispatch = 0.0
        # 긴 트리 종료 확인이 5초 자원 heartbeat를 지연시키지 않도록 별도 스레드에서 감독한다.
        while not self.stopped.is_set():
            if time.monotonic() >= next_dispatch:
                try:
                    job_engine.dispatch_pending()
                except Exception:
                    logger.exception("워커의 대기 작업 배정을 완료하지 못했습니다.")
                finally:
                    next_dispatch = time.monotonic() + 5.0
            try:
                self.reconcile()
            except Exception:
                logger.exception("작업 guardian 실행 확인을 완료하지 못했습니다.")
            self.stopped.wait(max(0.05, float(settings.JOB_POLL_INTERVAL_SECONDS)))

    def reconcile(self) -> None:
        from database import SessionLocal
        from models import JobExecution
        from services.job_execution import heartbeat_execution, request_stop
        with SessionLocal() as db:
            rows = db.query(JobExecution).filter(
                JobExecution.worker_hostname == self.worker_hostname,
                JobExecution.state.in_(("STARTING", "RUNNING", "STOPPING", "UNVERIFIED")),
            ).all()
            snapshots = [(row.job_id, row.attempt_token, dict(row.identity_json or {}),
                          dict(row.limits_json or {}), row.worker_instance, getattr(row, "state", "RUNNING"),
                          dict(getattr(row, "result_json", {}) or {})) for row in rows]
        for job_id, token, identity, limits, instance, state, result in snapshots:
            requested = state == "UNVERIFIED" and bool(result.get("reconcile_requested_at"))
            if state == "UNVERIFIED" and not requested:
                continue
            supervisor = identity.get("supervisor") or {}
            if instance != self.worker_instance or not same_namespace(supervisor):
                # 이전 부팅·다른 PID 네임스페이스의 숫자만으로 사망을 판정하지 않는다.
                if requested:
                    continue
                _safe_finish(job_id, token, None, False, "EXECUTION_CHECK_REQUIRED",
                             {"guardian": "identity_unverified"})
                continue
            alive = identity_alive(supervisor)
            if alive is True:
                continue
            root = identity.get("runner")
            if alive is None or not root:
                if requested:
                    continue
                _safe_finish(job_id, token, None, False, "EXECUTION_CHECK_REQUIRED",
                             {"guardian": "supervisor_unverified"})
                continue
            request_stop(job_id, token, "WORKER_LOST")
            known = list(identity.get("tracked_descendants") or [])

            def observe(members: list[dict]) -> None:
                heartbeat_execution(job_id, token, tracked_descendants=members)

            verified, known = stop_tree(root, known, limits or runtime_limits(), observe)
            _safe_finish(job_id, token, None, verified, "WORKER_LOST",
                         {"guardian": "supervisor_exited", "tracked_descendants": known})


def start_guardian(worker_hostname: str, concurrency: int = 1) -> WorkerGuardian:
    guardian = WorkerGuardian(worker_hostname, concurrency)
    guardian.start()
    return guardian


def stop_guardian(guardian: WorkerGuardian | None) -> None:
    if guardian is not None:
        guardian.stop()
