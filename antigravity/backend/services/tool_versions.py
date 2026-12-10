"""설치·소스 메타데이터만 기록한다. 외부 분석 도구나 입력 데이터는 실행·조회하지 않는다."""
import hashlib
import json
import os
import platform
import shutil
from importlib import metadata
from pathlib import Path
from typing import Any, Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from adapters.gisaid_parser import PARSER_VERSION
from config import settings
from models import JobToolVersion, RunToolVersion, ToolVersion, utcnow


class ToolEvidence(TypedDict):
    name: str
    category: str
    version: str | None
    status: str
    source: str
    details: dict[str, Any]


def evidence(name: str, category: str, version: str | None, source: str,
             status: str | None = None, **details: Any) -> ToolEvidence:
    return {"name": name, "category": category, "version": version,
            "status": status or ("KNOWN" if version else "UNKNOWN"), "source": source, "details": details}


def source_digest() -> str | None:
    root = Path(__file__).resolve().parents[1]
    entries = []
    paths = list(root.glob("*.py"))
    for directory in ("adapters", "routers", "services", "scripts"):
        paths.extend((root / directory).glob("*.py"))
    for path in sorted(paths):
        relative = path.relative_to(root)
        if path.is_symlink() or any(part.startswith(".") or part in ("tests", "fixtures", "storage", "__pycache__") for part in relative.parts):
            continue
        entries.append([relative.as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()])
    if not entries:
        return None
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def collect_tools(db: Session, *, include_source: bool = True) -> list[ToolEvidence]:
    entries = [evidence("Python", "runtime", platform.python_version(), "python-runtime"),
               evidence("GISAID 파일 파서", "parser", PARSER_VERSION, "parser-constant")]
    if include_source:
        digest = source_digest()
        entries.append(evidence(f"{settings.PROJECT_NAME} 백엔드 소스", "source", f"sha256:{digest}" if digest else None, "source-sha256"))
    for name in ("fastapi", "uvicorn", "sqlalchemy", "pydantic", "celery", "psycopg", "biopython", "redis", "mhcflurry", "colabfold",
                 "openmm", "pdbfixer", "mdtraj"):
        try:
            version = metadata.version(name)
            entries.append(evidence(name, "package", version, "installed-package"))
        except metadata.PackageNotFoundError:
            entries.append(evidence(name, "package", None, "installed-package", "NOT_INSTALLED"))
    dialect = db.get_bind().dialect
    server = dialect.server_version_info
    entries.append(evidence(dialect.name, "database", ".".join(map(str, server)) if server else None, "database-dialect"))
    for name, executable in (("MAFFT 명령", settings.MAFFT_PATH or "mafft"),
                             ("ColabFold 명령", os.getenv("COLABFOLD_PATH", "colabfold_batch")),
                             ("DiscoTope-3.0 명령", os.getenv("DISCOTOPE_PYTHON", "/opt/discotope3-venv/bin/python"))):
        available = shutil.which(executable) is not None
        entries.append(evidence(name, "external", None, "command-presence", "UNKNOWN" if available else "NOT_INSTALLED", available=available))
    entries.append(evidence("외부 출력 파일 생성 도구", "external", None, "outside-platform", "NOT_CAPTURED"))
    return sorted(entries, key=lambda entry: (entry["category"], entry["name"]))


def fingerprint(entry: ToolEvidence) -> str:
    return hashlib.sha256(json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def register_tool(db: Session, entry: ToolEvidence) -> ToolVersion:
    key = fingerprint(entry)
    if db.get_bind().dialect.name not in ("postgresql", "sqlite"):
        raise RuntimeError("도구 버전 기록은 PostgreSQL·SQLite에서 지원합니다.")
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(ToolVersion).values(fingerprint=key, name=entry["name"], category=entry["category"],
        version=entry["version"], status=entry["status"], source=entry["source"], details_json=entry["details"], recorded_at=utcnow())
    db.execute(statement.on_conflict_do_nothing(index_elements=[ToolVersion.fingerprint]))
    row = db.scalar(select(ToolVersion).where(ToolVersion.fingerprint == key))
    if row is None:
        raise RuntimeError("도구 버전 기록을 확인할 수 없습니다.")
    return row


def capture_versions(db: Session, scope: Literal["run_creation", "job_start"], target: int | str,
                     entries: list[ToolEvidence] | None = None) -> bool:
    """같은 대상의 기존 기록은 유지한다. 호출 측이 작업과 함께 commit한다."""
    if (scope == "run_creation" and not isinstance(target, int)) or (scope == "job_start" and not isinstance(target, str)):
        raise ValueError("버전 기록 대상의 식별자 형식이 잘못됐습니다.")
    link = RunToolVersion if scope == "run_creation" else JobToolVersion
    condition = RunToolVersion.run_id == target if scope == "run_creation" else JobToolVersion.job_id == target
    if db.scalar(select(link).where(condition).limit(1)) is not None:
        return False
    captured_at = utcnow()
    for entry in entries if entries is not None else collect_tools(db):
        tool = register_tool(db, entry)
        if scope == "run_creation":
            db.add(RunToolVersion(run_id=target, tool_version_id=tool.id, captured_at=captured_at, adapter_mode=settings.ADAPTER_MODE))
        else:
            db.add(JobToolVersion(job_id=target, tool_version_id=tool.id, captured_at=captured_at, adapter_mode=settings.ADAPTER_MODE))
    db.flush()
    return True


def read_versions(db: Session, scope: Literal["run_creation", "job_start"], target: int | str) -> dict[str, Any]:
    link = RunToolVersion if scope == "run_creation" else JobToolVersion
    condition = RunToolVersion.run_id == target if scope == "run_creation" else JobToolVersion.job_id == target
    rows = db.execute(select(ToolVersion, link.captured_at, link.adapter_mode).join(link, link.tool_version_id == ToolVersion.id)
                      .where(condition).order_by(ToolVersion.category, ToolVersion.name)).all()
    return {"scope": scope, "captured_at": rows[0][1] if rows else None, "adapter_mode": rows[0][2] if rows else None,
            "tools": [{"id": tool.id, "name": tool.name, "category": tool.category, "version": tool.version,
                       "status": tool.status, "source": tool.source, "details": tool.details_json,
                       "fingerprint": tool.fingerprint} for tool, _, _ in rows]}
