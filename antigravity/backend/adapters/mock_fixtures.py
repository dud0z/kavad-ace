"""자유 설정·등록된 프로파일에만 허용하는 명시적인 Mock fixture 대체."""
import re
from pathlib import Path

from config import settings
from job_engine import JobError


def fixture_path(kind: str, profile_code: str, *, allow_fallback: bool = False) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,49}", profile_code):
        raise JobError("MOCK_FIXTURE_MISSING", "유효한 프로파일 코드의 Mock fixture가 필요합니다.")
    root = settings.FIXTURE_DIR / kind
    expected = root / f"{profile_code}.gp" if kind == "ncbi" else root / profile_code / "candidates.json"
    if expected.is_file() or not (profile_code == "CUSTOM" or allow_fallback):
        return expected
    candidates = sorted(path for path in root.glob("*.gp" if kind == "ncbi" else "*/candidates.json") if path.is_file())
    return candidates[0] if candidates else expected
