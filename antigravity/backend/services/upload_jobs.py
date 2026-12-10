"""봉인된 업로드의 검증·적재를 워커에서 실행하고 결과를 원자적으로 확정한다."""
import asyncio
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from adapters import gisaid_parser
from adapters.host_normalizer import normalize_host
from config import settings
from database import SessionLocal
from job_engine import JobCancelled, JobContext, JobError, job_engine
from models import AnalysisRun, Job, UploadFile, utcnow
from schemas import UploadRowPreview, UploadValidationReport
from services.job_execution import active_job_clause
from services.sequences import CanonicalMetadataError, host_overrides, ingest_records, profile_host_rules
from services.upload_sessions import ensure_active_job, expiry, lock_upload, set_transfer, stage_path, transfer
from storage import job_artifact_dir, sha256_file

UPLOAD_JOB_TYPES = ("UPLOAD_VALIDATE", "UPLOAD_COMMIT")


@dataclass(frozen=True)
class _Source:
    upload_id: int
    path: Path
    original_name: str
    expected_bytes: int
    sha256: str
    rules: dict[str, str]
    overrides: dict[str, str]


def _upload_id(ctx: JobContext) -> int:
    value = ctx.params.get("upload_id")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise JobError("UPLOAD_NOT_FOUND", "작업에 연결된 업로드를 찾을 수 없습니다.")
    return value


def _assert_attempt(db: Session, upload: UploadFile, ctx: JobContext) -> None:
    """이전 실행이 후속 검증·적재 작업의 상태를 덮어쓰지 못하게 한다."""
    current = transfer(upload)
    if current.get("job_id") and current["job_id"] != ctx.job_id:
        raise JobError("UPLOAD_ATTEMPT_SUPERSEDED", "이 업로드에 더 최근 작업이 연결되어 있습니다.")
    candidates = db.query(Job.id, Job.params_json).filter(
        Job.run_id == ctx.run_id, Job.job_type.in_(UPLOAD_JOB_TYPES),
        active_job_clause(), Job.id != ctx.job_id,
    ).all()
    if any((params or {}).get("upload_id") == upload.id for _, params in candidates):
        raise JobError("UPLOAD_JOB_CONFLICT", "이 업로드의 다른 작업이 아직 종료되지 않았습니다.")


def _lock_source(db: Session, ctx: JobContext, expected_state: str,
                 *, allow_committed: bool = False) -> tuple[UploadFile, AnalysisRun]:
    try:
        upload = lock_upload(db, ctx.run_id, _upload_id(ctx))
        path = stage_path(upload)
    except HTTPException as exc:
        raise JobError("UPLOAD_NOT_FOUND", "작업에 연결된 업로드 원본을 찾을 수 없습니다.") from exc
    current = transfer(upload)
    state = current.get("state")
    if state != expected_state and not (allow_committed and state == "COMMITTED"):
        raise JobError("UPLOAD_STATE_INVALID", "현재 업로드 상태에서는 이 작업을 실행할 수 없습니다.")
    expected = current.get("expected_bytes")
    received = current.get("received_bytes")
    if (not isinstance(expected, int) or isinstance(expected, bool) or expected < 1
            or expected != received):
        raise JobError("UPLOAD_NOT_SEALED", "파일 전송이 완료되지 않았습니다. 전송 상태를 확인하세요.")
    if upload.type != "GISAID" or upload.run_id != ctx.run_id:
        raise JobError("UPLOAD_NOT_FOUND", "작업에 연결된 업로드를 찾을 수 없습니다.")
    if expected_state == "VALIDATED" and state != "COMMITTED" and upload.validation_status != "VALIDATED":
        raise JobError("UPLOAD_STATE_INVALID", "검증을 통과한 업로드만 적재할 수 있습니다.")
    _assert_attempt(db, upload, ctx)
    run = db.get(AnalysisRun, ctx.run_id)
    if run is None:
        raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
    # 경로 검사는 잠금 안에서 수행하지만 파일 읽기는 워커 스레드에서만 실행한다.
    if path != Path(upload.saved_path).resolve():
        raise JobError("UPLOAD_SOURCE_UNAVAILABLE", "업로드 원본 경로를 확인할 수 없습니다.")
    return upload, run


def _snapshot(ctx: JobContext, state: str, *, allow_committed: bool = False) -> _Source:
    with SessionLocal() as db:
        upload, run = _lock_source(db, ctx, state, allow_committed=allow_committed)
        ensure_active_job(db, ctx)
        current = transfer(upload)
        return _Source(upload.id, stage_path(upload), upload.original_name,
                       current["expected_bytes"], upload.sha256,
                       profile_host_rules(run), host_overrides(run))


def _same_source(upload: UploadFile, source: _Source) -> None:
    current = transfer(upload)
    if (stage_path(upload) != source.path or upload.original_name != source.original_name
            or upload.sha256 != source.sha256 or current.get("expected_bytes") != source.expected_bytes
            or current.get("received_bytes") != source.expected_bytes):
        raise JobError("UPLOAD_SOURCE_CHANGED", "작업 중 업로드 원본 정보가 변경되었습니다. 다시 확인하세요.")


def _digest(source: _Source) -> str:
    if source.path.stat().st_size != source.expected_bytes:
        raise JobError("UPLOAD_INTEGRITY_MISMATCH", "업로드 원본 크기가 전송 기록과 다릅니다. 다시 업로드하세요.")
    digest = sha256_file(source.path)
    if source.sha256 and digest != source.sha256:
        raise JobError("UPLOAD_INTEGRITY_MISMATCH", "검증 이후 업로드 원본이 변경되었습니다. 다시 업로드하세요.")
    return digest


def _validate(ctx: JobContext) -> None:
    source = _snapshot(ctx, "SEALED")
    digest = _digest(source)
    report: dict[str, Any] = {}
    warnings: list[str] = []
    preview: list[UploadRowPreview] = []
    invalid_preview = 0
    with closing(gisaid_parser.iter_validated_file(
        source.path, source.original_name, report, warnings,
        max_index_bytes=settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2,
        scratch_dir=job_artifact_dir(ctx.run_id, ctx.job_id) / "scratch",
    )) as records:
        for rec in records:
            if rec["row"] <= 30 or not rec["valid"] and invalid_preview < 30:
                preview.append(UploadRowPreview(
                    row=rec["row"], accession=rec["accession"], host_raw=rec["host_raw"],
                    host_normalized=normalize_host(rec["host_raw"], source.rules, source.overrides).category,
                    length=len(rec["sequence"]), valid=rec["valid"], issues=rec["issues"],
                ))
                if rec["row"] > 30:
                    invalid_preview += 1
            if rec["row"] % 1000 == 0:
                ctx.check_cancelled()
    if _digest(source) != digest:
        raise JobError("UPLOAD_INTEGRITY_MISMATCH", "검증 중 업로드 원본이 변경되었습니다. 다시 업로드하세요.")
    validated = UploadValidationReport(
        upload_id=source.upload_id, original_name=source.original_name, sha256=digest,
        size_bytes=source.expected_bytes, total_rows=report["total_rows"], valid_rows=report["valid_rows"],
        warning_rows=report["warning_rows"], validation_status="VALIDATED" if report["valid_rows"] else "FAILED",
        preview_items=preview, warnings=warnings[:100],
    ).model_dump(mode="json")
    with SessionLocal() as db:
        upload, _ = _lock_source(db, ctx, "SEALED")
        _same_source(upload, source)
        ensure_active_job(db, ctx)
        current = transfer(upload)
        upload.sha256 = digest
        upload.validation_status = validated["validation_status"]
        upload.total_rows, upload.valid_rows = report["total_rows"], report["valid_rows"]
        upload.warning_rows = report["warning_rows"]
        upload.validation_report_json = {**(upload.validation_report_json or {}), **report, **validated,
                                         "transfer": current}
        set_transfer(upload, state="VALIDATED", expires_at=expiry())
        ctx.complete(db, {"upload_id": upload.id, "validation_report": validated},
                     "업로드 파일 검증을 완료했습니다.")


def _commit(ctx: JobContext) -> None:
    source = _snapshot(ctx, "VALIDATED", allow_committed=True)
    with SessionLocal() as db:
        upload, run = _lock_source(db, ctx, "VALIDATED", allow_committed=True)
        _same_source(upload, source)
        if transfer(upload)["state"] == "COMMITTED":
            ensure_active_job(db, ctx)
            result = dict((upload.validation_report_json or {}).get("commit_result") or {})
            ctx.complete(db, {**result, "upload_id": upload.id, "status": "ALREADY_COMMITTED"},
                         "이미 적재된 업로드를 확인했습니다.")
            return
        if not upload.sha256:
            raise JobError("UPLOAD_INTEGRITY_MISMATCH", "원본 해시가 없는 업로드는 적재할 수 없습니다.")
        _digest(source)
        report: dict[str, Any] = {}

        def valid_records(records):
            for rec in records:
                if rec["valid"]:
                    rec["metadata"] = {**(rec.get("metadata") or {}),
                                       "parser_version": gisaid_parser.PARSER_VERSION, "upload_id": upload.id}
                    yield rec

        # Job 행은 적재 종료까지 잠그지 않아 취소 요청이 별도 연결에서 기록될 수 있다.
        with closing(gisaid_parser.iter_validated_file(
            source.path, source.original_name, report, [],
            max_index_bytes=settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2,
            scratch_dir=job_artifact_dir(ctx.run_id, ctx.job_id) / "scratch",
        )) as records:
            stats = ingest_records(db, run, valid_records(records), source="GISAID", restricted=True,
                                   upload_id=upload.id, origin_job_id=ctx.job_id, bounded_memory=True,
                                   check_cancelled=ctx.check_cancelled)
        _digest(source)
        ensure_active_job(db, ctx)
        result = {"upload_id": upload.id, "status": "COMMITTED", "imported_count": stats["ingested"],
                  "deduplicated_count": stats["duplicates"], "skipped_invalid": report["invalid_rows"],
                  "unmapped_hosts": stats["unmapped_hosts"], "conflicts": stats["conflicts"], "restricted": True}
        upload.validation_status, upload.committed_at = "COMMITTED", utcnow()
        upload.validation_report_json = {**(upload.validation_report_json or {}), "commit_result": result}
        # 실제 프로세스 종료 전에는 예약을 보존한다. 인라인 단위 실행에는 실행 행이 없다.
        set_transfer(upload, state="COMMITTED", reserved_bytes=transfer(upload).get("reserved_bytes", 0) if ctx.attempt_token else 0)
        ctx.complete(db, result, "업로드 파일 적재를 완료했습니다.")


async def _execute(ctx: JobContext, operation, action: str) -> None:
    ctx.progress(5, f"업로드 파일 {action} 작업을 시작합니다.")
    try:
        # 최종 상태를 직접 확정하므로 run_blocking의 완료 후 RUNNING 검사 없이 실행한다.
        await asyncio.to_thread(operation, ctx)
    except (JobCancelled, JobError):
        raise
    except CanonicalMetadataError as exc:
        raise JobError("UPLOAD_METADATA_INVALID", str(exc)) from exc
    except ValueError as exc:
        raise JobError("UPLOAD_VALIDATION_FAILED", "파일 형식·인코딩·설치된 처리 예산을 확인해 주세요.") from exc
    except OSError as exc:
        raise JobError("UPLOAD_SOURCE_UNAVAILABLE", "업로드 원본을 읽을 수 없습니다. 저장소 상태를 확인해 주세요.") from exc
    except Exception as exc:
        raise JobError("UPLOAD_PROCESSING_FAILED", "업로드 처리에 실패했습니다. 작업 상태를 확인한 뒤 재시도해 주세요.") from exc


@job_engine.register("UPLOAD_VALIDATE")
async def validate_upload_job(ctx: JobContext) -> None:
    await _execute(ctx, _validate, "검증")


@job_engine.register("UPLOAD_COMMIT")
async def commit_upload_job(ctx: JobContext) -> None:
    await _execute(ctx, _commit, "적재")
