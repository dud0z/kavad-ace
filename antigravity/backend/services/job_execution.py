"""실행 시도 소유권·중단 요청·실제 종료 확인을 DB 결과 상태와 분리한다."""
import uuid
import re
import shutil
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, exists, or_, select
from sqlalchemy.orm import Session

from database import SessionLocal
from config import settings
from models import Job, JobExecution, JobLog, utcnow

if TYPE_CHECKING:
    from job_engine import JobContext

EXECUTION_ACTIVE = ("STARTING", "RUNNING", "STOPPING", "UNVERIFIED")


def blocking_execution_clause():
    return exists(select(JobExecution.job_id).where(
        JobExecution.job_id == Job.id, JobExecution.state != "EXITED")).correlate(Job)


def active_job_clause():
    return or_(Job.status.in_(("QUEUED", "RUNNING", "CANCEL_REQUESTED")), blocking_execution_clause())


def lock_execution(db: Session, job_id: str, token: str | None) -> JobExecution | None:
    from job_engine import JobCancelled
    execution = db.query(JobExecution).filter_by(job_id=job_id).populate_existing().with_for_update().one_or_none()
    if execution is not None and (execution.attempt_token != token or execution.state != "RUNNING"):
        raise JobCancelled()
    if execution is None and token is not None:
        raise JobCancelled()
    return execution


def ensure_active(db: Session, ctx: "JobContext") -> Job:
    """호출자는 도메인 잠금(Run→입력)을 먼저 획득한다. 여기서는 Job→execution만 잠근다."""
    from job_engine import JobCancelled
    # read=False의 key_share=True는 PG FOR NO KEY UPDATE다. 적재의 FK KEY SHARE와 공존한다.
    job = db.query(Job).filter_by(id=ctx.job_id).populate_existing().with_for_update(key_share=True).one_or_none()
    if job is None or job.status != "RUNNING" or job.run_id != ctx.run_id or job.job_type != ctx.job_type:
        raise JobCancelled()
    lock_execution(db, job.id, ctx.attempt_token)
    return job


def claim_execution(job_id: str, worker_hostname: str, identity: dict, limits: dict) -> str | None:
    from services.resources import bind_claim, lock_resources
    from services.worker_recovery import claim_host_identity
    with SessionLocal() as db:
        pool = lock_resources(db)
        # 재배송이 적재 FK와 충돌한 채 전역 자원 잠금을 붙잡지 않도록 키 보존 잠금을 쓴다.
        job = db.query(Job).filter_by(id=job_id).with_for_update(key_share=True).one_or_none()
        if job is None or job.status != "QUEUED" or db.get(JobExecution, job_id) is not None:
            return None
        token, now = uuid.uuid4().hex, utcnow()
        bind_claim(db, pool, job, token, limits, identity)
        job.status, job.worker, job.started_at, job.heartbeat_at = "RUNNING", worker_hostname, now, now
        db.add(JobExecution(job_id=job_id, attempt_token=token, state="STARTING",
            worker_instance=identity["worker_instance"], worker_hostname=worker_hostname,
            identity_json={**identity, **claim_host_identity()}, limits_json=dict(limits), result_json={},
            started_at=now, heartbeat_at=now))
        db.add(JobLog(job_id=job_id, message="작업 실행 시도를 확보했습니다. 자식 실행기를 준비합니다.\n"))
        db.commit()
        return token


def _locked(db: Session, job_id: str, token: str):
    # 상태·heartbeat 갱신은 키를 변경하지 않으며 상태 갱신끼리의 직렬화는 유지한다.
    job = db.query(Job).filter_by(id=job_id).with_for_update(key_share=True).one_or_none()
    execution = db.query(JobExecution).filter_by(job_id=job_id).with_for_update().one_or_none()
    if job is None or execution is None or execution.attempt_token != token:
        return None, None
    return job, execution


def start_execution(job_id: str, token: str, process_identity: dict) -> bool:
    with SessionLocal() as db:
        job, execution = _locked(db, job_id, token)
        if job is None or execution is None or job.status != "RUNNING" or execution.state != "STARTING":
            return False
        execution.identity_json = {**execution.identity_json, **process_identity}
        execution.state, execution.heartbeat_at = "RUNNING", utcnow()
        db.commit()
        return True


def execution_snapshot(job_id: str, token: str) -> dict | None:
    with SessionLocal() as db:
        row = db.query(Job, JobExecution).join(JobExecution, JobExecution.job_id == Job.id).filter(
            Job.id == job_id, JobExecution.attempt_token == token).first()
        if row is None:
            return None
        job, execution = row
        return {"job_status": job.status, "state": execution.state, "stop_reason": execution.stop_reason,
                "identity": execution.identity_json, "limits": execution.limits_json,
                "result": execution.result_json}


def heartbeat_execution(job_id: str, token: str, **observations: Any) -> bool:
    with SessionLocal() as db:
        job, execution = _locked(db, job_id, token)
        if job is None or execution is None or execution.state == "EXITED":
            return False
        now = utcnow()
        execution.heartbeat_at, job.heartbeat_at = now, now
        # PID 신원과 자손 목록은 일반 관측 값과 분리해 guardian도 읽을 수 있게 한다.
        identity = observations.pop("identity", None)
        if identity:
            execution.identity_json = {**execution.identity_json, **identity}
        if "tracked_descendants" in observations:
            execution.identity_json = {**execution.identity_json,
                                       "tracked_descendants": observations.pop("tracked_descendants")}
        if "rss_bytes" in observations:
            observations["observed_at"] = now.isoformat() + "Z"
        execution.result_json = {**execution.result_json, **observations}
        db.commit()
        return True


def request_stop(job_id: str, token: str, reason: str) -> bool:
    with SessionLocal() as db:
        job, execution = _locked(db, job_id, token)
        if job is None or execution is None or execution.state == "EXITED":
            return False
        execution.state = "STOPPING"
        execution.stop_reason = execution.stop_reason or reason
        if reason == "CANCELLED" and job.status == "RUNNING":
            job.status = "CANCEL_REQUESTED"
        db.commit()
        return True


def record_child_error(job_id: str, token: str, status: str, message: str, **fields: Any) -> None:
    with SessionLocal() as db:
        job, execution = _locked(db, job_id, token)
        if job is None or execution is None or execution.state == "EXITED" or job.status == "SUCCEEDED":
            return
        execution.result_json = {**execution.result_json, "pending_error": {
            "status": status, "error_class": fields.get("error_class"),
            "error_message": str(fields.get("error_message") or message)[:4000]}}
        db.add(JobLog(job_id=job_id, message=message[:8000] + "\n"))
        db.commit()


def finish_execution(job_id: str, token: str, exit_code: int | None, verified: bool,
                     reason: str | None = None, details: dict | None = None, *, host_proof: dict | None = None) -> None:
    from services.resources import lock_resources, release_locked
    with SessionLocal() as db:
        pool = lock_resources(db)
        job, execution = _locked(db, job_id, token)
        if host_proof is not None:
            from services.worker_recovery import RecoveryRefused, append_recovery_audit, validate_host_proof
            if job is None or execution is None or not verified:
                raise RecoveryRefused("현재 실행 토큰과 확인된 종료 근거가 필요합니다.")
            proof = validate_host_proof(db, pool, job, execution, host_proof)
            if execution.state == "EXITED":
                return
            append_recovery_audit(db, job, proof)
            exit_code = execution.exit_code
            details = {**(details or {}), "host_recovery": proof}
        if job is None or execution is None or execution.state == "EXITED":
            return
        execution.exit_code = exit_code
        execution.result_json = {**execution.result_json, **(details or {})}
        execution.stop_reason = execution.stop_reason or reason
        if not verified:
            execution.state = "UNVERIFIED"
            execution.ended_at = None
            execution.stop_reason = execution.stop_reason or "EXECUTION_CHECK_REQUIRED"
            db.add(JobLog(job_id=job_id, message="실행 프로세스의 종료를 확인할 수 없습니다. 재실행과 자원 반환을 보류합니다.\n"))
        else:
            execution.state, execution.ended_at = "EXITED", utcnow()
            release_locked(db, pool, job_id, token)
            if job.status not in ("SUCCEEDED", "FAILED", "CANCELLED"):
                pending = execution.result_json.get("pending_error") or {}
                final_reason = execution.stop_reason
                cancelled = final_reason == "CANCELLED" or (not final_reason and (
                    job.status == "CANCEL_REQUESTED" or pending.get("status") == "CANCELLED"))
                job.status = "CANCELLED" if cancelled else "FAILED"
                job.ended_at = utcnow()
                if not cancelled:
                    if final_reason in (None, "PROCESS_EXIT") and pending.get("error_class"):
                        job.error_class, job.error_message = pending["error_class"], pending["error_message"]
                    else:
                        job.error_class = final_reason or "PROCESS_EXIT"
                        job.error_message = {
                            "RESOURCE_LIMIT_RAM": "관측된 작업 메모리가 설정 예산을 초과하여 종료했습니다.",
                            "RESOURCE_LIMIT_TIME": "작업 실행 시간이 설정 한도를 초과하여 종료했습니다.",
                            "WORKER_LOST": "작업 감독자가 종료되어 남은 실행을 정리했습니다.",
                            "CONTROL_UNAVAILABLE": "작업 제어 연결을 확인할 수 없어 실행을 중단했습니다.",
                            "START_FAILED": "작업 실행기를 시작하지 못했습니다.",
                            "RUNTIME_UNSUPPORTED": "이 환경에서 프로세스 격리 실행을 지원하지 않습니다.",
                        }.get(final_reason or "", "작업 실행기가 정상 결과 확정 전에 종료되었습니다.")
                db.add(JobLog(job_id=job_id, message="실행 프로세스의 종료와 자원 회수 가능 상태를 확인했습니다.\n"))
        db.commit()
        run_id = job.run_id
    if verified:
        cleanup_scratch(job_id, run_id, token)
        release_upload_reservation(job_id, token)


def cleanup_scratch(job_id: str, run_id: int, token: str) -> bool:
    """실제 종료가 확정된 시도의 알려진 scratch 하위 경로만 정리한다."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", job_id) or not re.fullmatch(r"[0-9a-f]{32}", token):
        return False
    with SessionLocal() as db:
        job, execution = _locked(db, job_id, token)
        if job is None or job.run_id != run_id or execution is None or execution.state != "EXITED":
            return False
    root = settings.ARTIFACT_DIR.resolve()
    owned = root / f"run_{run_id}" / job_id / f"attempt_{token}" / "scratch"
    outcome = "COMPLETE"
    try:
        # 계산된 재귀 삭제 대상은 파일시스템 해석 후에도 설치 저장소 안에 있어야 한다.
        if not owned.resolve().is_relative_to(root) or owned.is_symlink():
            raise ValueError("작업 임시 경로의 소유 범위를 확인할 수 없습니다.")
        if owned.exists():
            shutil.rmtree(owned)
    except (OSError, ValueError):
        outcome = "RETRY_REQUIRED"
    with SessionLocal() as db:
        _, execution = _locked(db, job_id, token)
        if execution is not None and execution.state == "EXITED":
            execution.result_json = {**execution.result_json, "scratch_cleanup": outcome,
                                     "scratch_cleanup_attempted_at": utcnow().isoformat()}
            db.commit()
    return outcome == "COMPLETE"


def reconcile_execution_scratch(limit: int = 100) -> int:
    """종료 확정과 파일 정리 사이의 중단·일시 오류도 다음 주기에 복구한다."""
    cleanup = JobExecution.result_json["scratch_cleanup"].as_string()
    attempted = JobExecution.result_json["scratch_cleanup_attempted_at"].as_string()
    with SessionLocal() as db:
        candidates = db.query(Job.id, Job.run_id, JobExecution.attempt_token).join(JobExecution,
            JobExecution.job_id == Job.id).filter(JobExecution.state == "EXITED",
                or_(cleanup.is_(None), cleanup != "COMPLETE")).order_by(
                    attempted.asc().nullsfirst(), JobExecution.ended_at, Job.id).limit(limit).all()
    return sum(cleanup_scratch(job_id, run_id, token) for job_id, run_id, token in candidates)


def release_upload_reservation(job_id: str, token: str) -> bool:
    """Run→Upload→Job→execution 순서로 종료 확인 후에만 업로드 예약을 반환한다."""
    from services.upload_sessions import lock_upload, set_transfer, transfer
    with SessionLocal() as db:
        snapshot = db.get(Job, job_id)
        if snapshot is None or snapshot.job_type != "UPLOAD_COMMIT":
            return False
        upload_id = (snapshot.params_json or {}).get("upload_id")
        if not isinstance(upload_id, int):
            return False
        upload = lock_upload(db, snapshot.run_id, upload_id)
        job, execution = _locked(db, job_id, token)
        if job is None or execution is None or execution.state != "EXITED" or job.status != "SUCCEEDED":
            return False
        if transfer(upload).get("state") != "COMMITTED" or not transfer(upload).get("reserved_bytes"):
            return False
        set_transfer(upload, reserved_bytes=0)
        db.commit()
        return True


def reconcile_upload_reservations() -> int:
    """종료 확정 후 예약 반환 전에 중단된 경우도 주기적으로 재조정한다."""
    from models import UploadFile
    with SessionLocal() as db:
        candidates = db.query(Job.id, JobExecution.attempt_token).join(JobExecution,
            JobExecution.job_id == Job.id).join(UploadFile, UploadFile.id == Job.params_json["upload_id"].as_integer()).filter(
            Job.job_type == "UPLOAD_COMMIT", Job.status == "SUCCEEDED", JobExecution.state == "EXITED",
            UploadFile.validation_status == "COMMITTED",
            UploadFile.validation_report_json["transfer"]["reserved_bytes"].as_string().cast(BigInteger) > 0).limit(100).all()
    return sum(release_upload_reservation(job_id, token) for job_id, token in candidates)
