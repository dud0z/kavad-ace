"""실제 워커의 메모리 경계와 물리 GPU 관측을 읽기 전용으로 수집한다."""
from __future__ import annotations

import importlib
import os
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from services.process_identity import namespace_identity, runtime_supported, worker_instance

PROC = Path("/proc")
_PHYSICAL_UUID = re.compile(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")


def is_physical_gpu_uuid(value: object) -> bool:
    """인덱스·축약 UUID·MIG 식별자를 예약 대상으로 받아들이지 않는다."""
    return isinstance(value, str) and _PHYSICAL_UUID.fullmatch(value) is not None


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def _nonnegative(value: object) -> int | None:
    try:
        if isinstance(value, bool):
            return None
        number = int(str(value))
        return number if number >= 0 else None
    except (TypeError, ValueError):
        return None


def _host_memory() -> tuple[int | None, int | None]:
    try:
        fields = {}
        for line in _read_text(PROC / "meminfo").splitlines():
            key, _, raw = line.partition(":")
            parts = raw.split()
            if parts and key in ("MemTotal", "MemAvailable"):
                amount = _nonnegative(parts[0])
                if amount is not None and len(parts) == 2 and parts[1] == "kB":
                    fields[key] = amount * 1024
        total, available = fields.get("MemTotal"), fields.get("MemAvailable")
        if total is None or total <= 0:
            return None, None
        current = total - available if available is not None and 0 <= available <= total else None
        return total, current
    except OSError:
        return None, None


def _mount_path(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def _memory_cgroup() -> tuple[Path, Path, str] | None:
    """프로세스 소속 경로를 실제 마운트 루트에 대응시킨다."""
    groups: list[tuple[str, str]] = []
    for line in _read_text(PROC / "self/cgroup").splitlines():
        hierarchy, controllers, group_name = line.split(":", 2)
        if hierarchy == "0" and controllers == "":
            groups.append(("cgroup2", group_name))
        elif "memory" in controllers.split(","):
            groups.append(("cgroup", group_name))
    if any(kind == "cgroup" for kind, _ in groups):
        # hybrid 환경에서는 명시된 v1 memory 컨트롤러가 메모리 경계다.
        groups = [(kind, name) for kind, name in groups if kind == "cgroup"]
    for line in _read_text(PROC / "self/mountinfo").splitlines():
        before, separator, after = line.partition(" - ")
        if not separator:
            raise ValueError("cgroup 마운트 정보를 해석할 수 없습니다.")
        left, right = before.split(), after.split()
        if len(left) < 6 or len(right) < 3:
            raise ValueError("cgroup 마운트 정보가 불완전합니다.")
        kind = right[0]
        if kind not in ("cgroup2", "cgroup") or (kind == "cgroup" and "memory" not in right[2].split(",")):
            continue
        mount_root = PurePosixPath(_mount_path(left[3]))
        mount = Path(_mount_path(left[4]))
        for group_kind, raw_group in groups:
            if group_kind != kind:
                continue
            group = PurePosixPath(raw_group)
            if not group.is_absolute() or ".." in group.parts:
                raise ValueError("cgroup 경로의 범위를 확인할 수 없습니다.")
            try:
                relative = group.relative_to(mount_root)
            except ValueError:
                continue
            return mount.joinpath(*relative.parts), mount, kind
    if groups:
        raise ValueError("프로세스의 메모리 cgroup 마운트를 확인할 수 없습니다.")
    return None


def _counter(path: Path) -> int | None:
    try:
        return _nonnegative(_read_text(path))
    except OSError:
        return None


def _memory_snapshot() -> tuple[int | None, int | None]:
    """상위 cgroup의 hard cap과 물리 RAM 중 가장 작은 경계를 사용한다."""
    physical, physical_current = _host_memory()
    try:
        group = _memory_cgroup()
        if group is None:
            return physical, physical_current
        leaf, mount, kind = group
        limit_name = "memory.max" if kind == "cgroup2" else "memory.limit_in_bytes"
        current_name = "memory.current" if kind == "cgroup2" else "memory.usage_in_bytes"
        candidates: list[tuple[int, int | None]] = []
        if physical is not None:
            candidates.append((physical, physical_current))
        current = _counter(leaf / current_name)
        node = leaf
        while True:
            # 관측 가능한 경계에서 파일이 없으면 무제한으로 추정하지 않는다.
            raw_limit = _read_text(node / limit_name)
            cap = None if raw_limit == "max" else _nonnegative(raw_limit)
            if raw_limit != "max" and cap is None:
                raise ValueError("메모리 hard cap을 해석할 수 없습니다.")
            # cgroup v1의 무제한 표식은 물리 RAM 값처럼 취급하지 않는다.
            if cap is not None and not (kind == "cgroup" and cap >= 1 << 60):
                measured = current if node == leaf else _counter(node / current_name)
                candidates.append((cap, measured))
            if node == mount:
                break
            node = node.parent
        if not candidates:
            return None, current
        cap, measured = min(candidates, key=lambda candidate: candidate[0])
        return cap, measured
    except (OSError, ValueError):
        # 경계를 모르는데 호스트 RAM만 사용하면 컨테이너 용량을 과대 평가할 수 있다.
        return None, None


def _decode(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _gpu_snapshot(observed_at: str) -> tuple[str, list[dict[str, Any]]]:
    """NVML 일부 조회가 실패해도 이미 확인한 GPU와 CPU 관측은 보존한다."""
    gpus: list[dict[str, Any]] = []
    initialized = False
    nvml: Any = None
    state = "KNOWN"
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    visibility = None if visible is None else visible.split(",")
    if visibility == [""] or visibility == ["-1"]:
        return "KNOWN", []
    if visibility is not None and any(not (value.isdecimal() or is_physical_gpu_uuid(value)) for value in visibility):
        # 축약 UUID·MIG·잘못된 노출 설정을 전체 GPU 접근 권한으로 확대하지 않는다.
        return "UNKNOWN", []
    try:
        nvml = importlib.import_module("pynvml")
        nvml.nvmlInit()
        initialized = True
        count = int(nvml.nvmlDeviceGetCount())
        if count < 0:
            raise ValueError("GPU 개수 관측이 올바르지 않습니다.")
        for index in range(count):
            try:
                handle = nvml.nvmlDeviceGetHandleByIndex(index)
                uuid = _decode(nvml.nvmlDeviceGetUUID(handle))
                if not is_physical_gpu_uuid(uuid):
                    # MIG는 물리 장치 예약 및 가용량 산정에서 제외한다.
                    if not uuid.startswith("MIG-"):
                        state = "UNKNOWN"
                    continue
                if visibility is not None and str(index) not in visibility and uuid not in visibility:
                    continue
                get_mig_mode = getattr(nvml, "nvmlDeviceGetMigMode", None)
                if get_mig_mode is not None:
                    try:
                        if int(get_mig_mode(handle)[0]) != 0:
                            continue
                    except Exception as exc:
                        ignored = tuple(
                            cls for name in (
                                "NVMLError_NotSupported",
                                "NVMLError_NoPermission",
                                "NVMLError_FunctionNotFound",
                            )
                            if (cls := getattr(nvml, name, None)) is not None
                        )
                        if not ignored or not isinstance(exc, ignored):
                            raise
                row: dict[str, Any] = {"uuid": uuid, "name": "확인 불가", "vram_total_bytes": None,
                                       "vram_used_bytes": None, "telemetry_state": "UNKNOWN",
                                       "observed_at": observed_at}
                gpus.append(row)
                try:
                    row["name"] = _decode(nvml.nvmlDeviceGetName(handle))
                except Exception:
                    state = "UNKNOWN"
                memory = nvml.nvmlDeviceGetMemoryInfo(handle)
                total, used = _nonnegative(memory.total), _nonnegative(memory.used)
                if total is None or total <= 0 or used is None or used > total:
                    raise ValueError("GPU 메모리 관측이 올바르지 않습니다.")
                row.update(vram_total_bytes=total, vram_used_bytes=used, telemetry_state="KNOWN")
            except Exception:
                state = "UNKNOWN"
        return state, gpus
    except Exception:
        return "UNKNOWN", gpus
    finally:
        if initialized:
            try:
                nvml.nvmlShutdown()
            except Exception:
                pass


def runtime_snapshot(concurrency: int) -> dict[str, Any]:
    """주 워커가 실제 pool 크기와 함께 게시할 UTC 관측 스냅샷을 만든다."""
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency <= 0:
        raise ValueError("워커 동시 실행 수는 양의 정수여야 합니다.")
    observed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    supported = runtime_supported()
    snapshot: dict[str, Any] = {"instance": worker_instance(), "hostname": socket.gethostname(),
        "host_boot_id": None, "pid_namespace": None, "runtime_supported": supported,
        "state": "UNKNOWN" if supported else "UNSUPPORTED", "concurrency": concurrency,
        "memory_limit_bytes": None, "memory_current_bytes": None, "observed_at": observed_at,
        "gpu_state": "UNSUPPORTED", "gpus": []}
    if not sys.platform.startswith("linux"):
        return snapshot
    try:
        snapshot.update(namespace_identity())
    except OSError:
        pass
    limit, current = _memory_snapshot()
    snapshot.update(memory_limit_bytes=limit, memory_current_bytes=current)
    if supported and limit is not None and snapshot["host_boot_id"] and snapshot["pid_namespace"]:
        snapshot["state"] = "KNOWN"
    snapshot["gpu_state"], snapshot["gpus"] = _gpu_snapshot(observed_at)
    return snapshot
