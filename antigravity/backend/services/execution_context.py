"""비동기 작업과 전달된 계산 스레드의 실행 시도 경로를 공유한다."""
from contextvars import ContextVar
import os
from pathlib import Path
import re
import tempfile

current_attempt: ContextVar[str | None] = ContextVar("current_job_attempt", default=None)


def configure_attempt_temp(run_id: int, job_id: str, token: str) -> Path:
    """단일 작업 실행기의 Python·외부 도구 임시 파일을 같은 소유 경로로 모은다."""
    from config import settings
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", job_id) or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("작업 임시 경로의 실행 식별자가 올바르지 않습니다.")
    root = settings.ARTIFACT_DIR.resolve()
    scratch = root / f"run_{run_id}" / job_id / f"attempt_{token}" / "scratch"
    if not scratch.resolve().is_relative_to(root):
        raise ValueError("작업 임시 경로가 저장소 범위를 벗어났습니다.")
    scratch.mkdir(parents=True, exist_ok=True)
    for name in ("TMPDIR", "TEMP", "TMP"):
        os.environ[name] = str(scratch)
    tempfile.tempdir = str(scratch)
    return scratch
