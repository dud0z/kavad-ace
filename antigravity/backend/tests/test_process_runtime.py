"""프로세스 감독은 무해한 native 시험 프로세스로 검증한다."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from services import process_identity as identity
from services import process_runtime as runtime


linux_runtime = pytest.mark.skipif(not identity.runtime_supported(), reason="Linux pidfd 실행 검증 전용")


@pytest.fixture
def controls(monkeypatch, tmp_path):
    from services import job_execution, resources
    monkeypatch.setattr(resources, "allocation_for_job", lambda *_args: None)
    state = SimpleNamespace(finished=None, started=False, stop_reason=None, observations=[],
                            snapshot={"job_status": "RUNNING", "state": "RUNNING"})
    monkeypatch.setattr(job_execution, "claim_execution", lambda *_args: "test-token")
    def start(*_args):
        state.started = True
        return True

    def stop(_job, _token, reason):
        state.stop_reason = reason
        return True

    monkeypatch.setattr(job_execution, "start_execution", start)
    monkeypatch.setattr(job_execution, "execution_snapshot", lambda *_args: state.snapshot)
    monkeypatch.setattr(job_execution, "heartbeat_execution",
                        lambda *_args, **kwargs: state.observations.append(kwargs) or True)
    monkeypatch.setattr(job_execution, "request_stop", stop)

    def finish(_job, _token, exit_code, verified, reason, details):
        state.finished = {"exit_code": exit_code, "verified": verified, "reason": reason, **details}

    monkeypatch.setattr(job_execution, "finish_execution", finish)
    original = runtime._runner_command

    def command(*args):
        values = original(*args)
        values[2] = "tests.native_job_probe"
        return values

    monkeypatch.setattr(runtime, "_runner_command", command)
    monkeypatch.setattr(runtime, "runtime_limits", lambda: {
        "ram_limit_bytes": 512 * 1024 * 1024, "wall_timeout_seconds": 0.7,
        "poll_interval_seconds": 0.03, "stop_grace_seconds": 0.12, "start_timeout_seconds": 2.0,
    })
    marker = tmp_path / "probe-pids.txt"
    monkeypatch.setenv("KAVAD_PROBE_PID_FILE", str(marker))
    state.marker = marker
    return state


def assert_probes_stopped(controls):
    assert controls.marker.exists()
    for value in controls.marker.read_text().splitlines():
        process = identity.read_process(int(value))
        assert process is None or process["state"] in ("Z", "X")


@linux_runtime
def test_normal_child_exit_is_verified(controls):
    runtime.supervise_job("short", "시험 워커")
    assert controls.started
    assert controls.finished["verified"] is True
    assert controls.finished["exit_code"] == 0
    assert_probes_stopped(controls)


@linux_runtime
def test_unknown_sigkill_is_not_reported_as_memory_limit(controls):
    runtime.supervise_job("sigkill", "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["exit_code"] == -getattr(signal, "SIGKILL", 9)
    assert controls.finished["reason"] in (None, "PROCESS_EXIT")
    assert_probes_stopped(controls)


def test_duplicate_delivery_does_not_spawn_another_runner(controls, monkeypatch):
    from services import job_execution
    monkeypatch.setattr(job_execution, "claim_execution", lambda *_args: None)
    monkeypatch.setattr(runtime, "_spawn_runner", lambda *_args: pytest.fail("중복 배송으로 실행기 생성"))
    runtime.supervise_job("unused", "시험 워커", redelivered=True)
    assert controls.finished is None


@linux_runtime
@pytest.mark.parametrize("mode", ["wait", "cpu", "tree"])
def test_wall_limit_stops_native_work_and_detached_descendants(controls, mode, monkeypatch):
    tree_ready = False
    if mode == "tree":
        from services import job_execution
        limits = runtime.runtime_limits()
        limits["wall_timeout_seconds"] = 10.0
        monkeypatch.setattr(runtime, "runtime_limits", lambda: limits)

        def snapshot_after_tree_ready(*_args):
            nonlocal tree_ready
            if controls.marker.exists() and len(controls.marker.read_text().splitlines()) == 3:
                tree_ready = True
                # 시험 준비를 먼저 확인한 뒤 시간 예산 초과를 주입한다. 운영 한도 변경 API가 아니다.
                limits["wall_timeout_seconds"] = 0.7
            return controls.snapshot

        monkeypatch.setattr(job_execution, "execution_snapshot", snapshot_after_tree_ready)
    runtime.supervise_job(mode, "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["reason"] == "RESOURCE_LIMIT_TIME"
    assert_probes_stopped(controls)
    if mode == "tree":
        assert tree_ready, "손자까지 생성한 준비 상태를 관측하지 못했습니다."
        assert len(controls.marker.read_text().splitlines()) == 3


@linux_runtime
def test_memory_limit_is_observed_before_signal_classification(controls, monkeypatch):
    limits = runtime.runtime_limits()
    limits["ram_limit_bytes"] = 48 * 1024 * 1024
    monkeypatch.setattr(runtime, "runtime_limits", lambda: limits)
    runtime.supervise_job("memory", "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["reason"] == "RESOURCE_LIMIT_RAM"
    assert controls.finished["peak_rss_bytes"] > limits["ram_limit_bytes"]
    assert_probes_stopped(controls)


@linux_runtime
def test_cancel_and_database_failure_stop_native_process(controls, monkeypatch):
    from services import job_execution
    calls = 0

    def snapshot(*_args):
        nonlocal calls
        calls += 1
        if calls > 3:
            return {"job_status": "CANCEL_REQUESTED", "state": "RUNNING"}
        return controls.snapshot

    monkeypatch.setattr(job_execution, "execution_snapshot", snapshot)
    runtime.supervise_job("wait", "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["reason"] == "CANCELLED"
    assert_probes_stopped(controls)

    def disconnected(*_args):
        raise ConnectionError("시험 제어 연결 끊김")

    monkeypatch.setattr(job_execution, "execution_snapshot", disconnected)
    runtime.supervise_job("wait", "시험 워커")
    assert controls.finished["verified"] is False
    assert controls.finished["reason"] == "CONTROL_UNAVAILABLE"
    assert_probes_stopped(controls)


@linux_runtime
def test_blocked_database_call_does_not_block_local_budget_watchdog(controls, monkeypatch):
    from services import job_execution
    limits = runtime.runtime_limits()
    limits.update(start_timeout_seconds=0.3, wall_timeout_seconds=3)
    monkeypatch.setattr(runtime, "runtime_limits", lambda: limits)

    def blocked_snapshot(*_args):
        time.sleep(0.9)
        # 제어 호출이 아직 반환되지 않은 동안에도 native 처리가 중단되어야 한다.
        assert_probes_stopped(controls)
        return controls.snapshot

    monkeypatch.setattr(job_execution, "execution_snapshot", blocked_snapshot)
    runtime.supervise_job("wait", "시험 워커")
    assert controls.finished["verified"] is False
    assert controls.finished["reason"] == "CONTROL_UNAVAILABLE"


@linux_runtime
def test_runner_without_go_exits_before_handler_import(controls):
    parent = identity.process_identity()
    process, descriptor = runtime._spawn_runner("wait", "unused", "시험 워커", parent, 0.15)
    try:
        assert runtime._wait_ready(process, descriptor, 2)
        assert process.wait(timeout=2) == 75
        assert not controls.marker.exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        assert process.stdin is not None
        process.stdin.close()


@linux_runtime
def test_cancel_before_start_never_runs_handler(controls, monkeypatch):
    from services import job_execution
    monkeypatch.setattr(job_execution, "start_execution", lambda *_args: False)
    runtime.supervise_job("wait", "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["reason"] == "CANCELLED"
    assert not controls.marker.exists()


@linux_runtime
def test_guardian_cleans_tree_after_supervisor_sigkill(controls, monkeypatch, tmp_path):
    import database
    identity_file = tmp_path / "supervisor.json"
    monkeypatch.setenv("KAVAD_PROBE_IDENTITY_FILE", str(identity_file))
    supervisor = subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "supervisor"],
                                  cwd=runtime.BACKEND_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    members = []
    try:
        deadline = time.monotonic() + 4
        while not identity_file.exists() and time.monotonic() < deadline:
            assert supervisor.poll() is None
            time.sleep(0.02)
        identities = json.loads(identity_file.read_text())
        members = identities["tracked_descendants"]
        supervisor.kill()
        supervisor.wait(timeout=2)
        row = SimpleNamespace(job_id="tree", attempt_token="test-token", identity_json=identities,
                              limits_json=runtime.runtime_limits(), worker_instance=identity.worker_instance())

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def query(self, *_args):
                return self

            def filter(self, *_args):
                return self

            def all(self):
                return [row]

        monkeypatch.setattr(database, "SessionLocal", Session)
        runtime.WorkerGuardian("시험 워커").reconcile()
        assert controls.finished["verified"] is True
        assert controls.finished["reason"] == "WORKER_LOST"
        assert_probes_stopped(controls)
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
        supervisor.wait()
        for member in members:
            identity.signal_process(member, getattr(signal, "SIGKILL", 9))


@linux_runtime
def test_pid_reuse_guard_does_not_signal_current_owner(monkeypatch):
    expected = identity.process_identity()
    expected["start_ticks"] += 1
    monkeypatch.setattr(signal, "pidfd_send_signal", lambda *_args: pytest.fail("다른 PID 소유자에게 신호 전송"))
    assert identity.signal_process(expected, signal.SIGTERM) is False


@linux_runtime
def test_late_orphan_in_observed_detached_session_remains_unverified(controls, monkeypatch, tmp_path):
    gate = tmp_path / "fork-now"
    monkeypatch.setenv("KAVAD_PROBE_FORK_GATE", str(gate))
    process, descriptor = runtime._spawn_runner("late-tree", "unused", "시험 워커", identity.process_identity(), 2)
    known: list[dict] = []
    orphan = None
    try:
        assert runtime._wait_ready(process, descriptor, 2)
        root = identity.process_identity(process.pid)
        assert process.stdin is not None
        process.stdin.write(b"GO\n")
        process.stdin.flush()
        process.stdin.close()
        detached = []
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            known, complete = identity.discover_tree(root, known)
            detached = [item for item in known if item["pid"] != root["pid"] and item["sid"] == item["pid"]]
            if complete and detached:
                break
            time.sleep(0.01)
        assert detached
        leader = detached[0]
        gate.touch()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            pids = controls.marker.read_text().splitlines()
            if len(pids) >= 3 and identity.read_process(leader["pid"]) is None:
                orphan = identity.process_identity(int(pids[-1]))
                break
            time.sleep(0.01)
        assert orphan is not None and orphan["sid"] == leader["pid"] and orphan["ppid"] != leader["pid"]
        # 리더 관측 뒤에는 처음으로 스캔한다. 늦게 남은 손자의 소유권을 추정하지 않는다.
        known, complete = identity.discover_tree(root, known)
        assert complete is False and orphan["pid"] not in {item["pid"] for item in known}
        verified, known = runtime.stop_tree(root, known, runtime.runtime_limits())
        assert verified is False
        process.wait(timeout=2)
        assert identity.identity_alive(orphan) is True
        _stored = next(item for item in known if item["pid"] == root["pid"])
        session = next(item for item in _stored["observed_sessions"] if item["sid"] == leader["pid"])
        assert session["leader_start_ticks"] == leader["start_ticks"] and session["tombstoned"] is True
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        if process.stdin is not None:
            process.stdin.close()
        # 시험 중 저장한 시작 시각을 유지하여 PID가 재사용되어도 다른 소유자에게 신호를 보내지 않는다.
        for expected in [*known, *([orphan] if orphan is not None else [])]:
            identity.signal_process(expected, getattr(signal, "SIGKILL", 9))


def test_unsupported_runtime_never_spawns(controls, monkeypatch):
    monkeypatch.setattr(runtime, "runtime_supported", lambda: False)
    monkeypatch.setattr(runtime, "_spawn_runner", lambda *_args: pytest.fail("미지원 환경에서 실행기 생성"))
    runtime.supervise_job("unused", "시험 워커")
    assert controls.finished["verified"] is True
    assert controls.finished["reason"] == "RUNTIME_UNSUPPORTED"


def test_foreign_namespace_never_proves_exit_or_sends_signal(monkeypatch):
    foreign = {"host_boot_id": "다른 부팅", "pid_namespace": "다른 네임스페이스", "pid": os.getpid(),
               "start_ticks": 1}
    monkeypatch.setattr(identity, "namespace_identity", lambda: {"host_boot_id": "현재", "pid_namespace": "현재"})
    assert identity.identity_alive(foreign) is None
    assert identity.signal_process(foreign, signal.SIGTERM) is False
    assert identity.discover_tree(foreign, [foreign]) == ([foreign], False)


@linux_runtime
def test_bootstrap_wait_is_bounded_without_go():
    # 실제 진입점을 사용하되 GO를 주지 않아 라우터 가져오기 전 종료를 확인한다.
    read_fd, write_fd = os.pipe()
    process = subprocess.Popen(
        [sys.executable, "-m", "job_runner", "unused", "unused", "시험 워커",
         json.dumps(identity.process_identity()), str(write_fd), "0.12"],
        cwd=runtime.BACKEND_DIR, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=(write_fd,))
    os.close(write_fd)
    started = time.monotonic()
    try:
        assert runtime._wait_ready(process, read_fd, 2)
        assert process.wait(timeout=2) == 75
        assert time.monotonic() - started < 2
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        assert process.stdin is not None
        process.stdin.close()
