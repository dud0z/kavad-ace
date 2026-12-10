"""가짜 Docker 응답과 임시 cgroup 파일로 호스트 CLI의 거부 경계를 검증한다."""
from copy import deepcopy
import datetime
import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest


@pytest.fixture
def host_cli() -> ModuleType:
    path = Path(__file__).resolve().parents[3] / "scripts" / "reconcile_stopped_worker.py"
    spec = importlib.util.spec_from_file_location("kavad_recovery_host_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONTAINER = "a" * 64
BOOT = "11111111-1111-1111-1111-111111111111"
MACHINE = "c" * 32


def worker() -> dict[str, Any]:
    now = datetime.datetime.now(datetime.timezone.utc)
    return {"id": CONTAINER, "hostname": CONTAINER[:12], "project": "recovery-project", "service": "worker",
        "status": "exited", "pid": 0, "running": False, "paused": False, "restarting": False,
        "created_at": (now - datetime.timedelta(minutes=3)).isoformat(),
        "finished_at": (now - datetime.timedelta(minutes=1)).isoformat(),
        "pid_mode": "", "privileged": False, "cap_add": [], "cgroup_parent": "", "cgroupns_mode": "private",
        "uts_mode": "", "ipc_mode": "private", "network_mode": "recovery-project_default", "security_opt": [],
        "devices": [], "mounts": [{"Type": "volume", "Destination": "/app/storage"}]}


def description() -> dict[str, Any]:
    return {"job_id": "recovery-job", "state": "UNVERIFIED", "reservation_state": "HELD", "attempt_token": "b" * 32,
        "reservation_token": "b" * 32, "pool_paused": True, "gpu_uuid": None, "gpu_enabled": None,
        "worker_instance": "recovery-instance", "started_at": (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=2)).isoformat(),
        "identity": {"host_boot_id": BOOT, "container_hostname": CONTAINER[:12], "host_machine_id": MACHINE}, "recovered": False}


def mock_host(host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    state = SimpleNamespace(worker=worker(), description=description(), applies=[])
    monkeypatch.setattr(host_cli, "host_environment", lambda: {"boot_id": BOOT, "machine_id": MACHINE, "cgroup_driver": "systemd"})
    monkeypatch.setattr(host_cli, "api_container", lambda _project: "d" * 64)
    monkeypatch.setattr(host_cli, "docker", lambda *_args, **_kwargs: CONTAINER)
    monkeypatch.setattr(host_cli, "inspect_container", lambda _id: deepcopy(state.worker))
    monkeypatch.setattr(host_cli, "cgroup_receipt", lambda *_args: {
        "cgroup_path": f"/sys/fs/cgroup/system.slice/docker-{CONTAINER}.scope", "cgroup_state": "EMPTY"})

    def backend(_api: str, action: str, **kwargs: Any) -> dict[str, Any]:
        if action == "apply":
            state.applies.append(kwargs["proof"])
            return {**state.description, "state": "EXITED", "reservation_state": "RELEASED"}
        return deepcopy(state.description)

    monkeypatch.setattr(host_cli, "backend", backend)
    return state


def test_default_dry_run_never_calls_private_apply(host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    state = mock_host(host_cli, monkeypatch)
    result = host_cli.recover("recovery-project", "recovery-job")
    assert result["status"] == "DRY_RUN" and result["changed"] is False and state.applies == []
    result = host_cli.recover("recovery-project", "recovery-job", apply=True)
    assert result["status"] == "APPLIED" and len(state.applies) == 1
    assert state.applies[0]["kind"] == "CONTAINER_CGROUP_EMPTY"


@pytest.mark.parametrize("change", ["running", "restarting", "paused", "pid", "hostname", "project", "privileged", "parent", "hostpid", "capability", "socket", "created", "finished"])
def test_ambiguous_live_or_nonstandard_worker_is_refused(
    host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    state = mock_host(host_cli, monkeypatch)
    if change in ("running", "restarting", "paused", "privileged"):
        state.worker[change] = True
    elif change == "pid":
        state.worker["pid"] = 123
    elif change == "hostname":
        state.worker["hostname"] = "custom-host"
    elif change == "project":
        state.worker["project"] = "another-project"
    elif change == "parent":
        state.worker["cgroup_parent"] = "custom.slice"
    elif change == "hostpid":
        state.worker["pid_mode"] = "host"
    elif change == "capability":
        state.worker["cap_add"] = ["SYS_ADMIN"]
    elif change == "socket":
        state.worker["mounts"] = [{"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock", "RW": True}]
    elif change == "created":
        state.worker["created_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    else:
        state.worker["finished_at"] = "2020-01-01T00:00:00Z"
    with pytest.raises(host_cli.Refused):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    assert state.applies == []


def test_deleted_container_and_missing_reboot_host_identity_are_not_guessed(
    host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = mock_host(host_cli, monkeypatch)
    monkeypatch.setattr(host_cli, "docker", lambda *_args, **_kwargs: "")
    with pytest.raises(host_cli.Refused, match="삭제된 컨테이너"):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    state.description["identity"]["host_boot_id"] = "22222222-2222-2222-2222-222222222222"
    state.description["identity"]["host_machine_id"] = None
    with pytest.raises(host_cli.Refused, match="machine-id"):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    assert state.applies == []


def test_other_host_and_policy_changes_are_refused(host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    state = mock_host(host_cli, monkeypatch)
    state.description["identity"]["host_machine_id"] = "f" * 32
    with pytest.raises(host_cli.Refused, match="다른 호스트"):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    state.description["identity"]["host_machine_id"] = MACHINE
    state.description["pool_paused"] = False
    with pytest.raises(host_cli.Refused):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    state.description["pool_paused"] = True
    state.description["gpu_uuid"], state.description["gpu_enabled"] = "GPU-test", True
    with pytest.raises(host_cli.Refused):
        host_cli.recover("recovery-project", "recovery-job", apply=True)
    assert state.applies == []


def test_native_host_check_refuses_windows_before_docker(host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(host_cli, "docker", lambda *_args, **_kwargs: pytest.fail("Windows에서 Docker 조회 금지"))
    with pytest.raises(host_cli.Refused, match="native Linux"):
        host_cli.host_environment()


@pytest.mark.parametrize("endpoint", ["ssh://remote-host", "tcp://127.0.0.1:2375"])
def test_remote_context_is_refused_before_any_container_access(
    host_cli: ModuleType, monkeypatch: pytest.MonkeyPatch, endpoint: str,
) -> None:
    monkeypatch.setattr(host_cli, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(host_cli, "os", SimpleNamespace(geteuid=lambda: 0, environ={}))
    monkeypatch.setattr(host_cli, "Path", lambda _path: SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(host_cli, "read_small", lambda *_args: "systemd")
    monkeypatch.setattr(host_cli, "docker", lambda *_args: "remote-context")
    monkeypatch.setattr(host_cli, "docker_json", lambda *_args: endpoint)
    with pytest.raises(host_cli.Refused, match="로컬 Unix"):
        host_cli.host_environment()


@pytest.mark.parametrize("driver", ["systemd", "cgroupfs"])
def test_cgroup_subtree_must_be_absent_or_explicitly_empty(host_cli: ModuleType, tmp_path: Path, driver: str) -> None:
    parent = tmp_path / ("system.slice" if driver == "systemd" else "docker")
    parent.mkdir()
    scope = parent / (f"docker-{CONTAINER}.scope" if driver == "systemd" else CONTAINER)
    assert host_cli.cgroup_receipt(CONTAINER, driver, root=tmp_path)["cgroup_state"] == "ABSENT"
    scope.mkdir()
    events = scope / "cgroup.events"
    events.write_text("populated 0\nfrozen 0\n", encoding="ascii")
    assert host_cli.cgroup_receipt(CONTAINER, driver, root=tmp_path)["cgroup_state"] == "EMPTY"
    for value in ("populated 1\nfrozen 0\n", "frozen 0\n", "populated 0\npopulated 0\n", "populated 0\nfrozen 1\n"):
        events.write_text(value, encoding="ascii")
        with pytest.raises(host_cli.Refused):
            host_cli.cgroup_receipt(CONTAINER, driver, root=tmp_path)
