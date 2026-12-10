"""DB·큐에 접속하지 않고 GPU 워커 이미지의 설치와 기계적 실행을 검사한다."""
from __future__ import annotations

import argparse
from importlib import import_module, metadata
import json
import math
import os
import platform
from pathlib import Path
import shutil
from typing import Any


PACKAGES = (
    "OpenMM", "OpenMM-CUDA-12", "pdbfixer", "mdtraj", "nvidia-ml-py",
    "nvidia-cuda-runtime-cu12", "nvidia-cuda-nvcc-cu12", "nvidia-cuda-nvrtc-cu12",
    "nvidia-cuda-cupti-cu12", "nvidia-cufft-cu12", "nvidia-nvjitlink-cu12",
)


def installed_packages() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def cuda_plugin_files() -> list[str]:
    try:
        distribution = metadata.distribution("OpenMM-CUDA-12")
    except metadata.PackageNotFoundError:
        return []
    return sorted(str(distribution.locate_file(path)) for path in distribution.files or ()
                  if "cuda" in path.name.lower() and ".so" in path.name.lower()
                  and Path(str(distribution.locate_file(path))).is_file())


def mechanical_smoke(openmm: Any, platform_name: str) -> dict[str, Any]:
    """생물학적 입력 없이 입자 하나의 Context를 만들고 한 단계만 실행한다."""
    system = openmm.System()
    system.addParticle(1.0)
    integrator = openmm.VerletIntegrator(0.001)
    selected = openmm.Platform.getPlatformByName(platform_name)
    properties = {"DeviceIndex": "0"} if platform_name == "CUDA" else {"Threads": "1"} if platform_name == "CPU" else {}
    context = openmm.Context(system, integrator, selected, properties)
    context.setPositions([(0.0, 0.0, 0.0)])
    integrator.step(1)
    actual = context.getPlatform().getName()
    energy = context.getState(energy=True).getPotentialEnergy().value_in_unit(openmm.unit.kilojoule_per_mole)
    if actual != platform_name or not math.isfinite(energy):
        raise RuntimeError("요청한 실행 플랫폼이나 유한 에너지 확인에 실패했습니다.")
    return {"status": "PASS", "platform": actual, "particles": 1, "steps": 1, "energy_is_finite": True}


def failure(exc: Exception) -> dict[str, str]:
    return {"status": "FAIL", "error_type": type(exc).__name__, "detail": str(exc)[:1000]}


def nvml_snapshot() -> dict[str, Any]:
    nvml: Any = None
    initialized = False
    try:
        nvml = import_module("pynvml")
        nvml.nvmlInit()
        initialized = True
        devices = []
        for index in range(min(nvml.nvmlDeviceGetCount(), 64)):
            handle = nvml.nvmlDeviceGetHandleByIndex(index)
            devices.append({"uuid": str(nvml.nvmlDeviceGetUUID(handle)), "name": str(nvml.nvmlDeviceGetName(handle))})
        return {"status": "KNOWN", "driver_version": str(nvml.nvmlSystemGetDriverVersion()), "devices": devices}
    except Exception as exc:
        return {"status": "UNKNOWN", "error_type": type(exc).__name__}
    finally:
        if initialized:
            try:
                nvml.nvmlShutdown()
            except Exception:
                pass


def check_runtime(*, require_cuda: bool = False, require_colabfold: bool = False) -> tuple[dict[str, Any], int]:
    versions = installed_packages()
    plugin_files = cuda_plugin_files()
    colabfold = shutil.which(os.environ.get("COLABFOLD_PATH", "colabfold_batch"))
    result: dict[str, Any] = {
        "schema_version": 1, "mode": "CUDA_CONTEXT" if require_cuda else "CPU_AND_INSTALLATION",
        "python_version": platform.python_version(), "system": platform.system(),
        "packages": versions,
        "cpu": {"status": "NOT_TESTED"},
        "cuda": {"status": "NOT_TESTED", "required": require_cuda, "plugin_files": plugin_files,
                 "context_verified": False, "platform_registered": False},
        "nvml": {"status": "NOT_TESTED"},
        "colabfold": {"status": "COMMAND_PRESENT_UNVERIFIED" if colabfold else "NOT_INSTALLED",
                      "required": require_colabfold,
                      "detail": "명령 존재만 확인합니다. 모델·DB 가용성과 작업 실행은 검사하지 않습니다."},
        "scope": "생물학적 입력 없는 입자 1개·1단계 기계적 검사이며 H100 운영 인수를 대신하지 않습니다.",
    }
    openmm: Any = None
    try:
        openmm = import_module("openmm")
        import_module("pdbfixer")
        import_module("mdtraj")
        result["cpu"] = mechanical_smoke(openmm, "CPU")
        names = [openmm.Platform.getPlatform(index).getName() for index in range(openmm.Platform.getNumPlatforms())]
        result["cuda"].update(platform_registered="CUDA" in names,
                              plugin_load_failures=list(openmm.Platform.getPluginLoadFailures()))
    except Exception as exc:
        result["cpu"] = failure(exc)
    if require_cuda:
        try:
            if openmm is None:
                raise RuntimeError("OpenMM을 가져올 수 없어 CUDA 실행을 확인하지 못했습니다.")
            result["cuda"].update(mechanical_smoke(openmm, "CUDA"), context_verified=True)
        except Exception as exc:
            result["cuda"].update(failure(exc))
        result["nvml"] = nvml_snapshot()
    if not plugin_files:
        result["cuda"].update(status="FAIL", detail="설치된 CUDA 플랫폼 공유 라이브러리를 찾을 수 없습니다.")
    success = (all(value is not None for value in versions.values()) and result["cpu"]["status"] == "PASS"
               and bool(plugin_files) and (not require_cuda or result["cuda"]["context_verified"])
               and (not require_colabfold or colabfold is not None))
    result["status"] = "PASS" if success else "FAIL"
    return result, 0 if success else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GPU 워커 이미지의 설치·CPU 검사와 명시적 CUDA 실행 확인")
    parser.add_argument("--require-cuda", action="store_true", help="실제 CUDA Context 생성·한 단계 실행 성공을 필수로 검사")
    parser.add_argument("--require-colabfold", action="store_true", help="ColabFold 명령 미설치를 오류로 처리")
    args = parser.parse_args(argv)
    result, code = check_runtime(require_cuda=args.require_cuda, require_colabfold=args.require_colabfold)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
