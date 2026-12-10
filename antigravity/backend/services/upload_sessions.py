"""작은 전송 청크와 영속 오프셋, 설치별 임시 디스크 예약을 관리한다."""
import datetime
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal
from job_engine import JobContext, JobError
from services.job_execution import active_job_clause
from models import AnalysisRun, Job, UploadFile, utcnow
from schemas import UploadSessionCreate, UploadSessionJob, UploadSessionResponse, UploadValidationReport
from storage import sanitize_filename

UPLOAD_JOB_TYPES = ("UPLOAD_VALIDATE", "UPLOAD_COMMIT")
_POOL_LOCK = 724118291


def transfer(upload: UploadFile) -> dict[str, Any]:
    return dict((upload.validation_report_json or {}).get("transfer") or {})


def set_transfer(upload: UploadFile, **changes: Any) -> None:
    upload.validation_report_json = {**(upload.validation_report_json or {}),
                                     "transfer": {**transfer(upload), **changes}}


def expiry() -> str:
    return (utcnow() + datetime.timedelta(seconds=settings.UPLOAD_SESSION_TTL_SECONDS)).isoformat() + "Z"


def lock_upload(db: Session, run_id: int, upload_id: int) -> UploadFile:
    run = db.execute(select(AnalysisRun.id).where(AnalysisRun.id == run_id).with_for_update()).scalar_one_or_none()
    upload = db.query(UploadFile).filter_by(id=upload_id, run_id=run_id, type="GISAID").populate_existing().with_for_update().first() if run else None
    if upload is None:
        raise HTTPException(404, "해당 분석 회차의 업로드를 찾을 수 없습니다.")
    return upload


def stage_path(upload: UploadFile) -> Path:
    path = Path(upload.saved_path)
    if path.parent.resolve() != settings.UPLOAD_STAGING_DIR.resolve() or not re.fullmatch(r"[0-9a-f]{32}\.[a-z]+", path.name) or path.is_symlink():
        raise HTTPException(409, "업로드 저장 경로를 확인할 수 없습니다.")
    return path


def upload_jobs(db: Session, upload: UploadFile, active_only: bool = False) -> list[Job]:
    query = db.query(Job).filter(Job.run_id == upload.run_id, Job.job_type.in_(UPLOAD_JOB_TYPES))
    if active_only:
        query = query.filter(active_job_clause())
    query = query.filter(Job.params_json["upload_id"].as_integer() == upload.id).order_by(Job.queued_at.desc(), Job.id.desc())
    return query.all() if active_only else query.limit(1).all()


def ensure_active_job(db: Session, ctx: JobContext) -> Job:
    job = ctx.lock_active(db)
    if job.run_id != ctx.run_id or job.job_type != ctx.job_type or (job.params_json or {}).get("upload_id") != ctx.params.get("upload_id"):
        raise JobError("UPLOAD_JOB_MISMATCH", "작업과 업로드 정보가 일치하지 않습니다.")
    return job


def _pool_lock(db: Session) -> None:
    # 운영 PG에서 빈 풀도 잠근다. SQLite 검사는 경합 증명을 대신하지 않는다.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:pool)"), {"pool": _POOL_LOCK})


def sum_upload_reservations(db: Session) -> tuple[int, int, int]:
    """작은 숫자 필드만 순회해 예약·미수신 바이트와 양수 예약 행 수를 반환한다."""
    reserved, outstanding, count = 0, 0, 0
    query = db.query(UploadFile.validation_report_json["transfer"]["reserved_bytes"].as_string(),
        UploadFile.validation_report_json["transfer"]["received_bytes"].as_string()).filter(
            UploadFile.validation_status != "DISCARDED")
    # PG의 32비트 JSON 정수 캐스트를 피하고 Python 정수로 2GiB 이상도 합산한다.
    for amount_value, received_value in query.yield_per(256):
        amount, received = int(amount_value or 0), int(received_value or 0)
        reserved += amount
        outstanding += max(0, amount - received)
        count += int(amount > 0)
    return reserved, outstanding, count


def reserve(db: Session, expected: int, *, already_written: int = 0) -> int:
    _pool_lock(db)
    reserved, outstanding, _ = sum_upload_reservations(db)
    requested = expected + settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2
    available = settings.UPLOAD_STAGING_BUDGET_MB * 1024 ** 2 - reserved
    physical = shutil.disk_usage(settings.UPLOAD_STAGING_DIR).free - settings.UPLOAD_MIN_FREE_MB * 1024 ** 2 - outstanding
    if requested > available or max(0, requested - already_written) > physical:
        raise HTTPException(507, "임시 저장 공간이 부족합니다. 진행 중인 전송을 완료·폐기하거나 관리자에게 저장 용량을 문의하세요.")
    return requested


def create_session(db: Session, run_id: int, payload: UploadSessionCreate) -> UploadFile:
    name = sanitize_filename(payload.original_name)
    ext = Path(name).suffix.lower()
    if ext not in settings.ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(415, "허용되지 않는 파일 형식입니다.")
    amount = reserve(db, payload.size_bytes)
    if db.execute(select(AnalysisRun.id).where(AnalysisRun.id == run_id).with_for_update()).scalar_one_or_none() is None:
        raise HTTPException(404, "분석 회차를 찾을 수 없습니다.")
    # 표시 이름은 보존한다. 저장 경로는 이름과 무관한 서버 UUID만 사용한다.
    display_name = payload.original_name.replace("\\", "/").split("/")[-1]
    upload = UploadFile(run_id=run_id, type="GISAID", original_name=display_name,
                        saved_path=str(settings.UPLOAD_STAGING_DIR / f"{uuid.uuid4().hex}{ext}"), sha256="",
                        size_bytes=payload.size_bytes if payload.size_bytes <= 2 ** 31 - 1 else None,
                        restricted=True, validation_status="PENDING", total_rows=0, valid_rows=0, warning_rows=0,
                        validation_report_json={"size_bytes": payload.size_bytes})
    set_transfer(upload, version=1, state="RECEIVING", expected_bytes=payload.size_bytes, received_bytes=0,
                 chunk_bytes=settings.UPLOAD_CHUNK_BYTES, reserved_bytes=amount, expires_at=expiry())
    db.add(upload)
    db.commit()
    return upload


def check_receiving(upload: UploadFile) -> dict:
    info = transfer(upload)
    if info.get("state") != "RECEIVING":
        raise HTTPException(409, "전송이 종료된 업로드에는 청크를 추가할 수 없습니다.")
    if datetime.datetime.fromisoformat(info["expires_at"].removesuffix("Z")) <= utcnow():
        raise HTTPException(410, "전송 세션이 만료되었습니다. 새 전송을 시작하세요.")
    return info


def prepare_job(db: Session, job: Job) -> None:
    """enqueue의 동일 트랜잭션에서 입력 상태와 Job 연결을 확정한다. 재시도도 통과한다."""
    upload = lock_upload(db, job.run_id, int((job.params_json or {}).get("upload_id", 0)))
    info = transfer(upload)
    if any(other.id != job.id for other in upload_jobs(db, upload, active_only=True)):
        raise HTTPException(409, "이 업로드의 검증 또는 적재가 진행 중입니다.")
    expected = "SEALED" if job.job_type == "UPLOAD_VALIDATE" else "VALIDATED"
    if info.get("state") != expected:
        raise HTTPException(409, "현재 업로드 상태에서는 이 작업을 시작할 수 없습니다.")
    stage_path(upload)
    set_transfer(upload, job_id=job.id, error=None, expires_at=expiry())


def session_response(db: Session, upload: UploadFile) -> UploadSessionResponse:
    from services.job_presentation import job_state_view
    info = transfer(upload)
    jobs = upload_jobs(db, upload)
    job = jobs[0] if jobs else None
    state = info["state"]
    error = info.get("error")
    active = bool(job and db.query(Job.id).filter(Job.id == job.id, active_job_clause()).first())
    view = job_state_view(db, job) if job else {}
    if active and job:
        state = "VALIDATING" if job.job_type == "UPLOAD_VALIDATE" else "COMMITTING"
    elif job and job.status in ("FAILED", "CANCELLED"):
        error = job.error_message or "작업이 취소되었습니다. 다시 실행하거나 업로드를 폐기할 수 있습니다."
    if job and (view.get("delivery") or {}).get("error_code"):
        error = "작업 큐 연결을 기다리고 있습니다. 연결이 복구되면 자동으로 전달합니다."
    if upload.validation_status == "FAILED" and not active:
        state = "FAILED"
    report_data = (upload.validation_report_json or {}).get("preview_items")
    report = None
    if report_data is not None and upload.sha256:
        data = upload.validation_report_json or {}
        report = UploadValidationReport(upload_id=upload.id, original_name=upload.original_name,
            sha256=upload.sha256, size_bytes=int(info["expected_bytes"]), total_rows=upload.total_rows or 0,
            valid_rows=upload.valid_rows or 0, warning_rows=upload.warning_rows or 0,
            validation_status=upload.validation_status or "PENDING", preview_items=report_data,
            warnings=data.get("warnings", []))
    return UploadSessionResponse(upload_id=upload.id, run_id=upload.run_id, original_name=upload.original_name,
        size_bytes=info["expected_bytes"], received_bytes=info["received_bytes"], chunk_bytes=info["chunk_bytes"],
        sha256=upload.sha256 or None, status=state, expires_at=info["expires_at"], report=report,
        job=UploadSessionJob(job_id=job.id, status=view["status"], progress=job.progress or 0,
                             error_class=job.error_class, error_message=job.error_message) if job else None, error=error)


def discard(db: Session, upload: UploadFile, expired: bool = False) -> None:
    if upload.validation_status == "COMMITTED":
        raise HTTPException(409, "이미 적재된 업로드는 폐기할 수 없습니다.")
    if upload_jobs(db, upload, active_only=True):
        raise HTTPException(409, "작업이 종료될 때까지 원본을 보존합니다. 먼저 작업을 취소하고 종료를 확인하세요.")
    stage_path(upload).unlink(missing_ok=True)
    upload.validation_status = "DISCARDED"
    set_transfer(upload, state="EXPIRED" if expired else "DISCARDED", reserved_bytes=0)


def cleanup_expired() -> int:
    removed = 0
    with SessionLocal() as db:
        active_input = db.query(Job.id).filter(Job.run_id == UploadFile.run_id,
            Job.job_type.in_(UPLOAD_JOB_TYPES), active_job_clause(),
            Job.params_json["upload_id"].as_integer() == UploadFile.id).exists()
        candidates = db.query(UploadFile.id, UploadFile.run_id).filter(
            UploadFile.validation_status.in_(("PENDING", "VALIDATED", "FAILED")),
            ~active_input,
            UploadFile.validation_report_json["transfer"]["expires_at"].as_string() < utcnow().isoformat() + "Z",
        ).order_by(UploadFile.id).limit(100).all()
        db.rollback()
        for upload_id, run_id in candidates:
            try:
                upload = lock_upload(db, run_id, upload_id)
                info = transfer(upload)
                if info and info.get("state") not in ("COMMITTED", "DISCARDED", "EXPIRED") and info["expires_at"] < utcnow().isoformat() + "Z":
                    discard(db, upload, expired=True)
                    removed += 1
                db.commit()
            except HTTPException:
                db.rollback()
    return removed
