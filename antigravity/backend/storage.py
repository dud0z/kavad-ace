"""Artifact 저장소 헬퍼: Job 단위 디렉터리, SHA-256 기록, 파일명 정규화 (Rule 2, SEC-04)."""
import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from config import settings
from models import Artifact
from services.execution_context import current_attempt


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def job_artifact_dir(run_id: int, job_id: str) -> Path:
    """Job마다 별도 디렉터리 → 재실행해도 이전 산출물이 덮어써지지 않는다."""
    path = settings.ARTIFACT_DIR / f"run_{run_id}" / job_id
    token = current_attempt.get()
    if token:
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise ValueError("실행 시도 식별자가 올바르지 않습니다.")
        path = path / f"attempt_{token}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def register_artifact(db: Session, job_id: str, type_: str, path: Path, name: Optional[str] = None,
                      mime_type: str = "text/plain", restricted: bool = False) -> Artifact:
    art = Artifact(
        job_id=job_id,
        type=type_,
        name=name or path.name,
        path=str(path),
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        mime_type=mime_type,
        restricted=restricted is not False,
    )
    db.add(art)
    db.flush()
    return art


_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """경로 구분자/상위 경로/제어문자를 제거한 안전한 파일명 (SEC-04)."""
    name = unicodedata.normalize("NFKC", name or "")
    name = name.replace("\\", "/").split("/")[-1]  # 디렉터리 성분 제거
    name = _SAFE_CHARS.sub("_", name).strip("._")
    if not name:
        name = "upload"
    stem, dot, ext = name.rpartition(".")
    if dot and len(ext) <= 10:
        stem = stem[: max_length - len(ext) - 1]
        return f"{stem}.{ext}"
    return name[:max_length]


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False
