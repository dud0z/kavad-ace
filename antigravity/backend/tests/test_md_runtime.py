"""MD 워커 진단·실측 ETA·플랫폼 선택의 경계를 검증한다."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from adapters import md_simulator as md
from celery_app import celery_app
from services import md_runtime
from tests.test_md_pipeline import seed_run


def test_eta_needs_samples_and_excludes_preparation(monkeypatch):
    clock = [100.0]
    origin = datetime(2026, 11, 6, 12)
    monkeypatch.setattr(md_runtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(md_runtime, "utcnow", lambda: origin + timedelta(seconds=clock[0] - 100))
    timing = md_runtime.MdTiming()
    assert timing.observe(0, 10000)["status"] == "measuring"
    clock[0] = 102
    assert timing.observe(1000, 10000)["status"] == "measuring"
    clock[0] = 106
    estimate = timing.observe(3000, 10000)
    assert estimate["steps_per_second"] == 500
    assert estimate["remaining_seconds"] == 14
    assert estimate["estimated_finish_at"] == "2026-11-06T12:00:20Z"
    clock[0] = 110
    assert timing.observe(10000, 10000)["estimated_finish_at"] is None
    assert timing.observe(0, 10000)["status"] == "measuring"


def test_eta_uses_recent_speed_and_ignores_invalid_counts(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(md_runtime.time, "monotonic", lambda: clock[0])
    timing = md_runtime.MdTiming()
    for second, count in ((0, 0), (10, 100), (20, 200), (80, 1400), (90, 1600), (100, 1800)):
        clock[0] = second
        estimate = timing.observe(count, 2000)
    assert estimate["steps_per_second"] == 20
    assert estimate["remaining_seconds"] == 10
    assert timing.observe(-1, 2000)["status"] == "measuring"
    assert timing.observe(3000, 2000)["status"] == "measuring"


def test_worker_runtime_distinguishes_registered_plugins_from_device_support(monkeypatch):
    monkeypatch.setattr(md_runtime.metadata, "version", lambda name: "test-version")
    platform = SimpleNamespace(getName=lambda: "OpenCL")
    monkeypatch.setattr(md_runtime.importlib, "import_module", lambda name: SimpleNamespace(Platform=SimpleNamespace(
        getNumPlatforms=lambda: 1, getPlatform=lambda index: platform)))
    info = md_runtime.inspect_local_md_runtime()
    assert info["platforms"] == ["OpenCL"]
    assert info["real_dependencies_installed"] is True
    assert "gpu_available" not in info


def test_runtime_endpoint_uses_worker_reply_and_handles_timeout(client, monkeypatch):
    run_id = seed_run()
    broadcast = Mock(return_value=[{"worker-a": {"platforms": ["CPU"], "adapter_mode": "real"}}, {"old-worker": {"error": "unknown command"}}])
    monkeypatch.setattr(celery_app.control, "broadcast", broadcast)
    response = client.get(f"/api/runs/{run_id}/md-runtime")
    assert response.status_code == 200
    assert response.json()["workers"] == [{"worker": "worker-a", "platforms": ["CPU"], "adapter_mode": "real"}]
    broadcast.assert_called_once_with("md_runtime_info", reply=True, timeout=3.0)
    broadcast.return_value = []
    response = client.get(f"/api/runs/{run_id}/md-runtime").json()
    assert response["workers"] == [] and response["error"]


def test_explicit_platform_is_passed_and_actual_context_is_recorded():
    platform = SimpleNamespace(getName=lambda: "OpenCL", getPropertyNames=lambda: ["DeviceName"],
                               getPropertyValue=lambda context, name: "Intel GPU")
    openmm = SimpleNamespace(Platform=SimpleNamespace(getPlatformByName=Mock(return_value=platform)))
    simulation = SimpleNamespace(context=SimpleNamespace(getPlatform=lambda: platform))
    app = SimpleNamespace(Simulation=Mock(return_value=simulation))
    _, info = md._create_md_simulation(app, openmm, "topology", "system", "integrator", "OpenCL")
    app.Simulation.assert_called_once_with("topology", "system", "integrator", platform)
    assert info["platform"] == "OpenCL" and info["requested_platform"] == "OpenCL"
    assert info["properties"]["DeviceName"] == "Intel GPU"
    assert info["device_type"] == "unknown"


def test_unavailable_explicit_gpu_does_not_fall_back_to_cpu():
    openmm = SimpleNamespace(Platform=SimpleNamespace(getPlatformByName=Mock(side_effect=RuntimeError("장치 없음"))))
    app = SimpleNamespace(Simulation=Mock())
    with pytest.raises(RuntimeError, match="CUDA"):
        md._create_md_simulation(app, openmm, None, None, None, "CUDA")
    app.Simulation.assert_not_called()
