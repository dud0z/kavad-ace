"""GPU 없이 진단기의 명시적 실행 요구와 실패 판정 경계를 검증한다."""
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import check_gpu_runtime as diagnostic


@pytest.fixture
def fake_runtime(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    state = SimpleNamespace(contexts=[], cuda_error=None, actual_cuda="CUDA", energy=0.0)

    class FakePlatform:
        def __init__(self, name: str) -> None:
            self.name = name

        def getName(self) -> str:
            return self.name

    class FakeIntegrator:
        def step(self, count: int) -> None:
            assert count == 1

    class FakeContext:
        def __init__(self, _system: Any, _integrator: Any, selected: FakePlatform, properties: dict[str, str]) -> None:
            state.contexts.append(selected.name)
            if selected.name == "CUDA":
                assert properties == {"DeviceIndex": "0"}
                if state.cuda_error:
                    raise RuntimeError(state.cuda_error)
            self.actual = state.actual_cuda if selected.name == "CUDA" else selected.name

        def setPositions(self, positions: list[tuple[float, float, float]]) -> None:
            assert positions == [(0.0, 0.0, 0.0)]

        def getPlatform(self) -> FakePlatform:
            return FakePlatform(self.actual)

        def getState(self, *, energy: bool) -> SimpleNamespace:
            assert energy is True
            return SimpleNamespace(getPotentialEnergy=lambda: SimpleNamespace(value_in_unit=lambda _unit: state.energy))

    fake_openmm = SimpleNamespace(
        System=lambda: SimpleNamespace(addParticle=lambda _mass: None),
        VerletIntegrator=lambda _step: FakeIntegrator(), Context=FakeContext,
        Platform=SimpleNamespace(getPlatformByName=FakePlatform, getPlatform=lambda index: FakePlatform(("CPU", "CUDA")[index]),
            getNumPlatforms=lambda: 2, getPluginLoadFailures=lambda: []),
        unit=SimpleNamespace(kilojoule_per_mole="test-unit"),
    )
    monkeypatch.setattr(diagnostic, "installed_packages", lambda: {name: "test-version" for name in diagnostic.PACKAGES})
    monkeypatch.setattr(diagnostic, "cuda_plugin_files", lambda: ["/test/libOpenMMCUDA.so"])
    monkeypatch.setattr(diagnostic, "import_module", lambda _name: fake_openmm)
    monkeypatch.setattr(diagnostic, "shutil", SimpleNamespace(which=lambda _command: None))
    monkeypatch.setattr(diagnostic, "nvml_snapshot", lambda: {"status": "KNOWN", "devices": [{"uuid": "test-device"}]})
    return state


def test_default_cpu_smoke_does_not_claim_cuda_or_colabfold_readiness(fake_runtime: SimpleNamespace) -> None:
    result, code = diagnostic.check_runtime()
    assert code == 0 and result["status"] == "PASS"
    assert fake_runtime.contexts == ["CPU"]
    assert result["cpu"]["status"] == "PASS"
    assert result["cuda"]["platform_registered"] is True
    assert result["cuda"]["status"] == "NOT_TESTED" and result["cuda"]["context_verified"] is False
    assert result["colabfold"]["status"] == "NOT_INSTALLED"


def test_registered_cuda_platform_is_insufficient_when_context_creation_fails(fake_runtime: SimpleNamespace) -> None:
    fake_runtime.cuda_error = "검증용 드라이버 부재"
    result, code = diagnostic.check_runtime(require_cuda=True)
    assert code == 1 and result["status"] == "FAIL"
    assert result["cpu"]["status"] == "PASS" and result["cuda"]["platform_registered"] is True
    assert result["cuda"]["context_verified"] is False and result["cuda"]["status"] == "FAIL"


def test_explicit_cuda_check_rejects_platform_fallback(fake_runtime: SimpleNamespace) -> None:
    fake_runtime.actual_cuda = "CPU"
    result, code = diagnostic.check_runtime(require_cuda=True)
    assert code == 1 and result["cuda"]["context_verified"] is False


def test_explicit_cuda_check_requires_context_and_one_step(fake_runtime: SimpleNamespace) -> None:
    result, code = diagnostic.check_runtime(require_cuda=True)
    assert code == 0 and fake_runtime.contexts == ["CPU", "CUDA"]
    assert result["cuda"]["context_verified"] is True
    assert result["cuda"]["platform"] == "CUDA" and result["cuda"]["steps"] == 1


def test_cpu_smoke_rejects_nonfinite_result(fake_runtime: SimpleNamespace) -> None:
    fake_runtime.energy = float("nan")
    result, code = diagnostic.check_runtime()
    assert code == 1 and result["cpu"]["status"] == "FAIL"


def test_optional_tool_becomes_required_only_when_explicitly_requested(fake_runtime: SimpleNamespace) -> None:
    result, code = diagnostic.check_runtime(require_colabfold=True)
    assert code == 1 and result["colabfold"]["required"] is True
    assert fake_runtime.contexts == ["CPU"]


def test_missing_cuda_plugin_files_fail_image_check(fake_runtime: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(diagnostic, "cuda_plugin_files", lambda: [])
    result, code = diagnostic.check_runtime()
    assert code == 1 and result["cuda"]["status"] == "FAIL"
    assert result["cuda"]["context_verified"] is False and fake_runtime.contexts == ["CPU"]
