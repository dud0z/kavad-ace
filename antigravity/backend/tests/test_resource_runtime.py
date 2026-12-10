"""가짜 운영 관측값으로 CPU·메모리·GPU 스냅샷의 실패 경계를 검사한다."""
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from adapters import md_simulator as md
from services import process_runtime as processes

from services import resource_runtime as runtime


@pytest.fixture(autouse=True)
def clear_inherited_cuda_visibility(monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)


class FakeNvml:
    """실제 GPU 없이 NVML 호출 순서와 개별 장치 오류를 재현한다."""

    def __init__(self, uuids: list[str | bytes], broken_indices: set[int] | None = None,
                 failure: str | None = None) -> None:
        self.uuids = uuids
        self.broken_indices = broken_indices or set()
        self.failure = failure
        self.calls: list[tuple[str, int | None]] = []

    def _record(self, operation: str, index: int | None = None) -> None:
        self.calls.append((operation, index))
        if self.failure == operation or index in self.broken_indices:
            raise RuntimeError("검증용 NVML 관측 실패")

    def nvmlInit(self) -> None:
        self._record("init")

    def nvmlDeviceGetCount(self) -> int:
        self._record("count")
        return len(self.uuids)

    def nvmlDeviceGetHandleByIndex(self, index: int) -> int:
        self._record("handle", index)
        return index

    def nvmlDeviceGetUUID(self, handle: int) -> str | bytes:
        self._record("uuid", handle)
        return self.uuids[handle]

    def nvmlDeviceGetName(self, handle: int) -> bytes:
        self._record("name", handle)
        return f"검증 GPU {handle}".encode()

    def nvmlDeviceGetMemoryInfo(self, handle: int) -> SimpleNamespace:
        self._record("memory", handle)
        return SimpleNamespace(total=16_000, used=4_000, free=12_000)

    def nvmlShutdown(self) -> None:
        self._record("shutdown")


GPU_A = "GPU-00000000-0000-0000-0000-000000000001"
GPU_B = "GPU-00000000-0000-0000-0000-000000000002"
OBSERVED = "2026-11-09T00:00:00Z"


def test_nvml_inventory_records_bytes_uuid_and_observation(monkeypatch):
    nvml = FakeNvml([GPU_A.encode(), GPU_B])
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    state, gpus = runtime._gpu_snapshot(OBSERVED)
    assert state == "KNOWN"
    assert [row["uuid"] for row in gpus] == [GPU_A, GPU_B]
    assert all(row["vram_total_bytes"] == 16_000 and row["vram_used_bytes"] == 4_000
               and row["telemetry_state"] == "KNOWN" and row["observed_at"] == OBSERVED for row in gpus)
    assert nvml.calls[0] == ("init", None) and nvml.calls[-1] == ("shutdown", None)


def test_nvml_partial_failure_preserves_healthy_device(monkeypatch):
    nvml = FakeNvml([GPU_A, GPU_B], broken_indices={1})
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    state, gpus = runtime._gpu_snapshot(OBSERVED)
    assert state == "UNKNOWN" and len(gpus) == 1
    assert gpus[0]["uuid"] == GPU_A and gpus[0]["vram_used_bytes"] == 4_000


def test_nvml_memory_failure_retains_uuid_with_null_values(monkeypatch):
    nvml = FakeNvml([GPU_A], failure="memory")
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    state, gpus = runtime._gpu_snapshot(OBSERVED)
    assert state == "UNKNOWN" and gpus[0]["uuid"] == GPU_A
    assert gpus[0]["telemetry_state"] == "UNKNOWN"
    assert gpus[0]["vram_total_bytes"] is None and gpus[0]["vram_used_bytes"] is None


def test_mig_is_not_a_physical_gpu_reservation(monkeypatch):
    nvml = FakeNvml(["MIG-00000000-0000-0000-0000-000000000001", GPU_A])
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    state, gpus = runtime._gpu_snapshot(OBSERVED)
    assert state == "KNOWN" and [row["uuid"] for row in gpus] == [GPU_A]


@pytest.mark.parametrize("failure", ["init", "count"])
def test_nvml_failure_is_unknown_never_zero_capacity(monkeypatch, failure):
    nvml = FakeNvml([GPU_A], failure=failure)
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    assert runtime._gpu_snapshot(OBSERVED) == ("UNKNOWN", [])
    assert (("shutdown", None) in nvml.calls) is (failure != "init")


def test_missing_nvml_preserves_cpu_capacity(monkeypatch):
    monkeypatch.setattr(runtime.sys, "platform", "linux")
    monkeypatch.setattr(runtime, "runtime_supported", lambda: True)
    monkeypatch.setattr(runtime, "namespace_identity", lambda: {"host_boot_id": "boot", "pid_namespace": "pid:[1]"})
    monkeypatch.setattr(runtime, "_memory_snapshot", lambda: (8_000, None))
    monkeypatch.setattr(runtime, "worker_instance", lambda: "worker-instance")
    monkeypatch.setattr(runtime.importlib, "import_module", Mock(side_effect=ImportError("NVML 없음")))
    snapshot = runtime.runtime_snapshot(3)
    assert snapshot["runtime_supported"] is True and snapshot["state"] == "KNOWN"
    assert snapshot["concurrency"] == 3 and snapshot["instance"] == "worker-instance"
    assert snapshot["memory_limit_bytes"] == 8_000 and snapshot["memory_current_bytes"] is None
    assert snapshot["gpu_state"] == "UNKNOWN" and snapshot["gpus"] == []
    assert snapshot["observed_at"].endswith("Z")


def test_unsupported_runtime_exposes_null_capacity(monkeypatch):
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setattr(runtime, "runtime_supported", lambda: False)
    monkeypatch.setattr(runtime, "_memory_snapshot", Mock(side_effect=AssertionError("Linux 관측 금지")))
    snapshot = runtime.runtime_snapshot(1)
    assert snapshot["state"] == "UNSUPPORTED" and snapshot["gpu_state"] == "UNSUPPORTED"
    assert snapshot["memory_limit_bytes"] is None and snapshot["memory_current_bytes"] is None


@pytest.mark.parametrize("concurrency", [0, -1, True, 1.5])
def test_invalid_concurrency_is_rejected(concurrency):
    with pytest.raises(ValueError):
        runtime.runtime_snapshot(concurrency)


def fake_memory(monkeypatch, tmp_path, *, kind="cgroup2", child_limit="5000", parent_limit="4000"):
    mount = tmp_path / "cgroup"
    leaf = mount / "worker"
    limit_name = "memory.max" if kind == "cgroup2" else "memory.limit_in_bytes"
    current_name = "memory.current" if kind == "cgroup2" else "memory.usage_in_bytes"
    content = {
        runtime.PROC / "self/cgroup": "0::/worker" if kind == "cgroup2" else "2:cpu,memory:/worker",
        runtime.PROC / "self/mountinfo": f"1 0 0:1 / {mount.as_posix()} rw - {kind} cgroup rw,memory",
        leaf / limit_name: child_limit, mount / limit_name: parent_limit,
        leaf / current_name: "1000", mount / current_name: "2000",
    }

    def read(path):
        if path not in content:
            raise FileNotFoundError(str(path))
        value = content[path]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(runtime, "_read_text", read)
    monkeypatch.setattr(runtime, "_host_memory", lambda: (8000, 3000))
    return content, leaf, mount, limit_name, current_name


@pytest.mark.parametrize("kind", ["cgroup2", "cgroup"])
def test_ancestor_hard_cap_uses_matching_boundary_usage(monkeypatch, tmp_path, kind):
    fake_memory(monkeypatch, tmp_path, kind=kind)
    assert runtime._memory_snapshot() == (4000, 2000)


def test_physical_ram_caps_unlimited_cgroup(monkeypatch, tmp_path):
    fake_memory(monkeypatch, tmp_path, child_limit="max", parent_limit="max")
    assert runtime._memory_snapshot() == (8000, 3000)


def test_v1_unlimited_sentinel_is_not_reported_as_huge_ram(monkeypatch, tmp_path):
    fake_memory(monkeypatch, tmp_path, kind="cgroup", child_limit=str(2**63 - 4096), parent_limit=str(2**63 - 4096))
    assert runtime._memory_snapshot() == (8000, 3000)


def test_current_read_failure_does_not_erase_known_cap(monkeypatch, tmp_path):
    content, _, mount, _, current_name = fake_memory(monkeypatch, tmp_path)
    content[mount / current_name] = PermissionError("사용량 접근 거부")
    assert runtime._memory_snapshot() == (4000, None)


@pytest.mark.parametrize("invalid", ["invalid", "-1", PermissionError("한도 접근 거부"), FileNotFoundError("한도 파일 없음")])
def test_hard_cap_failure_does_not_fall_back_to_host_capacity(monkeypatch, tmp_path, invalid):
    content, leaf, _, limit_name, _ = fake_memory(monkeypatch, tmp_path)
    content[leaf / limit_name] = invalid
    assert runtime._memory_snapshot() == (None, None)


def test_mount_root_is_resolved_before_reading_cgroup(monkeypatch, tmp_path):
    content, leaf, mount, _, _ = fake_memory(monkeypatch, tmp_path)
    content[runtime.PROC / "self/cgroup"] = "0::/container/worker"
    content[runtime.PROC / "self/mountinfo"] = f"1 0 0:1 /container {mount.as_posix()} rw - cgroup2 cgroup rw"
    assert runtime._memory_cgroup() == (leaf, mount, "cgroup2")


@pytest.mark.parametrize("platform,gpu_uuid", [("CUDA", GPU_A), ("CPU", None), ("Reference", None)])
def test_popen_pins_only_the_child_environment(monkeypatch, platform, gpu_uuid):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "부모 설정")
    monkeypatch.setenv("KAVAD_JOB_PLATFORM", "부모 플랫폼")
    parent = dict(os.environ)
    popen = Mock(return_value=SimpleNamespace())
    monkeypatch.setattr(processes.subprocess, "Popen", popen)
    _, descriptor = processes._spawn_runner("job", "token", "worker", {}, 1,
        {"resolved_platform": platform, "gpu_uuid": gpu_uuid})
    os.close(descriptor)
    environment = popen.call_args.kwargs["env"]
    assert environment["CUDA_VISIBLE_DEVICES"] == (gpu_uuid or "")
    assert environment["KAVAD_JOB_GPU_UUID"] == (gpu_uuid or "")
    assert environment["KAVAD_JOB_PLATFORM"] == platform
    assert dict(os.environ) == parent


@pytest.mark.parametrize("platform,gpu_uuid", [("CUDA", None), ("CUDA", "0"), ("CUDA", "MIG-abc"),
                                               ("CPU", GPU_A), ("OpenCL", GPU_A)])
def test_inconsistent_allocation_is_rejected_before_spawn(monkeypatch, platform, gpu_uuid):
    popen = Mock()
    monkeypatch.setattr(processes.subprocess, "Popen", popen)
    with pytest.raises(ValueError):
        processes._spawn_runner("job", "token", "worker", {}, 1,
            {"resolved_platform": platform, "gpu_uuid": gpu_uuid})
    popen.assert_not_called()


def openmm_fakes(name):
    platform = SimpleNamespace(getName=lambda: name, getPropertyNames=lambda: ["DeviceIndex"],
                               getPropertyValue=lambda _context, _key: "0")
    simulation = SimpleNamespace(context=SimpleNamespace(getPlatform=lambda: platform))
    app = SimpleNamespace(Simulation=Mock(return_value=simulation))
    openmm = SimpleNamespace(Platform=SimpleNamespace(getPlatformByName=Mock(return_value=platform)))
    return app, openmm, platform


@pytest.mark.parametrize("platform", ["CPU", "Reference", "CUDA"])
def test_reserved_openmm_auto_uses_explicit_platform_and_local_cuda_zero(monkeypatch, platform):
    uuid = GPU_A if platform == "CUDA" else ""
    monkeypatch.setenv("KAVAD_JOB_PLATFORM", platform)
    monkeypatch.setenv("KAVAD_JOB_GPU_UUID", uuid)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", uuid)
    app, openmm, selected = openmm_fakes(platform)
    _, info = md._create_md_simulation(app, openmm, "topology", "system", "integrator", "auto")
    args = ("topology", "system", "integrator", selected)
    if platform == "CUDA":
        app.Simulation.assert_called_once_with(*args, {"DeviceIndex": "0"})
        assert info["gpu_uuid"] == GPU_A and info["cuda_visible_devices"] == GPU_A
    else:
        app.Simulation.assert_called_once_with(*args)
        assert info["gpu_uuid"] is None
    assert info["requested_platform"] == "auto" and info["platform"] == platform


def test_openmm_rejects_uuid_or_platform_mismatch(monkeypatch):
    monkeypatch.setenv("KAVAD_JOB_PLATFORM", "CUDA")
    monkeypatch.setenv("KAVAD_JOB_GPU_UUID", GPU_A)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", GPU_B)
    app, openmm, _ = openmm_fakes("CUDA")
    with pytest.raises(RuntimeError, match="UUID"):
        md._create_md_simulation(app, openmm, None, None, None, "auto")
    app.Simulation.assert_not_called()
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", GPU_A)
    with pytest.raises(RuntimeError, match="플랫폼"):
        md._create_md_simulation(app, openmm, None, None, None, "CPU")
    app.Simulation.assert_not_called()


def test_independent_openmm_auto_preserves_previous_selection(monkeypatch):
    monkeypatch.delenv("KAVAD_JOB_PLATFORM", raising=False)
    app, openmm, _ = openmm_fakes("OpenCL")
    _, info = md._create_md_simulation(app, openmm, "topology", "system", "integrator", "auto")
    app.Simulation.assert_called_once_with("topology", "system", "integrator")
    assert info["platform"] == "OpenCL" and "gpu_uuid" not in info


def test_gpu_inventory_honors_worker_visibility(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", GPU_B)
    nvml = FakeNvml([GPU_A, GPU_B])
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    state, gpus = runtime._gpu_snapshot(OBSERVED)
    assert state == "KNOWN" and [row["uuid"] for row in gpus] == [GPU_B]


def test_mig_enabled_physical_parent_is_not_reserved_as_full_gpu(monkeypatch):
    nvml = FakeNvml([GPU_A])
    monkeypatch.setattr(nvml, "nvmlDeviceGetMigMode", lambda _handle: (1, 1), raising=False)
    monkeypatch.setattr(runtime.importlib, "import_module", lambda _name: nvml)
    assert runtime._gpu_snapshot(OBSERVED) == ("KNOWN", [])


def test_claim_receives_reserved_ram_before_token_issue(monkeypatch):
    from services import job_execution, resources
    allocation = {"ram_limit_bytes": 73_000, "gpu_uuid": None, "resolved_platform": "CPU"}
    monkeypatch.setattr(resources, "allocation_for_job", lambda _job: allocation)
    claim = Mock(return_value=None)
    monkeypatch.setattr(job_execution, "claim_execution", claim)
    processes.supervise_job("test-job", "worker")
    assert claim.call_args.args[3]["ram_limit_bytes"] == 73_000


def test_claim_changed_gpu_does_not_start_runner(monkeypatch):
    from services import job_execution, resources
    allocation = {"ram_limit_bytes": 73_000, "gpu_uuid": GPU_A, "resolved_platform": "CUDA"}
    monkeypatch.setattr(resources, "allocation_for_job", lambda _job: allocation)
    monkeypatch.setattr(processes, "runtime_supported", lambda: False)

    def claim(_job, _worker, _identity, limits):
        limits.update(gpu_uuid=GPU_B, resolved_platform="CUDA")
        return "token"

    monkeypatch.setattr(job_execution, "claim_execution", claim)
    finish = Mock()
    monkeypatch.setattr(processes, "_safe_finish", finish)
    monkeypatch.setattr(processes, "_spawn_runner", Mock(side_effect=AssertionError("예약 불일치 실행")))
    processes.supervise_job("test-job", "worker")
    assert finish.call_args.args[3] is True
    assert finish.call_args.args[5] == {"spawned": False, "allocation_mismatch": True}


def test_guardian_publishes_actual_concurrency_and_bounds_interval(monkeypatch):
    from config import settings
    from services import resources
    guardian = processes.WorkerGuardian("celery@worker", concurrency=7)
    waits = []

    class Stopped:
        done = False

        def is_set(self):
            return self.done

        def wait(self, interval):
            waits.append(interval)
            self.done = True

    monkeypatch.setattr(guardian, "stopped", Stopped())
    snapshot = Mock(return_value={"concurrency": 7})
    record = Mock(side_effect=ConnectionError("계측 DB 연결 끊김"))
    monkeypatch.setattr(runtime, "runtime_snapshot", snapshot)
    monkeypatch.setattr(resources, "record_worker_runtime", record)
    monkeypatch.setattr(settings, "JOB_POLL_INTERVAL_SECONDS", 30)
    reconcile = Mock()
    monkeypatch.setattr(guardian, "reconcile", reconcile)
    guardian._observe_runtime()
    snapshot.assert_called_once_with(7)
    record.assert_called_once_with({"concurrency": 7, "hostname": "celery@worker"})
    reconcile.assert_not_called()
    assert waits == [5.0]


@pytest.mark.parametrize("requested,matching,supervisor_alive,expected_cleanup", [
    (False, True, False, False), (True, False, False, False),
    (True, True, True, False), (True, True, None, False), (True, True, False, True),
])
def test_unverified_reconciliation_requires_request_and_same_supervisor_evidence(
    monkeypatch, requested, matching, supervisor_alive, expected_cleanup
):
    import database
    from services import job_execution
    guardian = processes.WorkerGuardian("worker")
    row = SimpleNamespace(job_id="test-job", attempt_token="token", state="UNVERIFIED",
        identity_json={"supervisor": {"pid": 10}, "runner": {"pid": 11}},
        limits_json=processes.runtime_limits(), worker_instance=guardian.worker_instance,
        result_json={"reconcile_requested_at": OBSERVED} if requested else {})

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
    monkeypatch.setattr(processes, "same_namespace", lambda _identity: matching)
    monkeypatch.setattr(processes, "identity_alive", lambda _identity: supervisor_alive)
    stop = Mock()
    monkeypatch.setattr(job_execution, "request_stop", stop)
    cleanup = Mock(return_value=(True, []))
    monkeypatch.setattr(processes, "stop_tree", cleanup)
    finish = Mock()
    monkeypatch.setattr(processes, "_safe_finish", finish)
    guardian.reconcile()
    assert cleanup.called is expected_cleanup and finish.called is expected_cleanup
    assert stop.called is expected_cleanup
    if expected_cleanup:
        assert finish.call_args.args[3] is True
