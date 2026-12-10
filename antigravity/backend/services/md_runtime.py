"""실행 워커의 MD 설치 상태와 실측 스텝 속도를 조회한다."""
import importlib
import math
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from importlib import metadata

from config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def inspect_local_md_runtime() -> dict:
    libraries: dict[str, str | None] = {}
    for name in ("openmm", "pdbfixer", "mdtraj"):
        try:
            libraries[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            libraries[name] = None
    platforms = []
    error = None
    if libraries["openmm"]:
        try:
            openmm = importlib.import_module("openmm")
            platforms = [openmm.Platform.getPlatform(index).getName() for index in range(openmm.Platform.getNumPlatforms())]
        except Exception:
            error = "OpenMM 플랫폼 목록을 불러오지 못했습니다. 워커 설치 환경을 확인하세요."
    return {"adapter_mode": settings.ADAPTER_MODE, "libraries": libraries, "platforms": platforms,
            "real_dependencies_installed": all(libraries.values()), "error": error,
            "checked_at": utcnow().isoformat() + "Z"}


def inspect_md_workers() -> dict:
    # API 컨테이너와 계산 워커의 장치 환경은 다를 수 있으므로 워커에 직접 질의한다.
    from celery_app import celery_app
    try:
        replies = celery_app.control.broadcast("md_runtime_info", reply=True, timeout=3.0) or []
    except Exception:
        replies = []
    workers = [{"worker": worker, **info} for reply in replies for worker, info in reply.items()
               if isinstance(info, dict) and "platforms" in info]
    return {"workers": workers, "checked_at": utcnow().isoformat() + "Z",
            "note": "플랫폼 목록은 워커에 등록된 OpenMM 플러그인입니다. 장치·드라이버의 실제 사용 가능 여부는 실행 시 확인합니다.",
            "error": None if workers else "워커 응답을 받지 못했습니다. 실행 환경을 확인한 뒤 다시 조회하세요."}


class MdTiming:
    """준비·후처리를 제외한 최근 60초의 분자동역학(MD) 스텝 속도로 종료 시각을 추정한다."""

    def __init__(self):
        self.samples: deque[tuple[float, int]] = deque(maxlen=120)

    def observe(self, completed: int, total: int) -> dict:
        now = time.monotonic()
        measuring = {"status": "measuring", "estimated_finish_at": None, "remaining_seconds": None, "steps_per_second": None}
        if completed < 0 or total <= 0 or completed > total:
            return measuring
        if self.samples and completed < self.samples[-1][1]:
            self.samples.clear()
        if not self.samples or completed > self.samples[-1][1]:
            self.samples.append((now, completed))
        while len(self.samples) > 2 and self.samples[1][0] < now - 60:
            self.samples.popleft()
        first_time, first_steps = self.samples[0]
        elapsed, processed = now - first_time, completed - first_steps
        if len(self.samples) < 3 or elapsed < 5 or processed <= 0 or completed == total:
            return measuring
        speed = processed / elapsed
        remaining = (total - completed) / speed
        if not math.isfinite(remaining) or remaining > 365 * 86400:
            return measuring
        # 부정확한 초 단위 정밀도를 피하도록 화면에서 반올림해 표시한다.
        return {"status": "estimated", "estimated_finish_at": (utcnow() + timedelta(seconds=remaining)).isoformat() + "Z",
                "remaining_seconds": round(remaining, 1), "steps_per_second": round(speed, 2)}
