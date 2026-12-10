"""관리자 전용 전체 작업 조회·운영 개요·구성 요소 상태 API."""
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import or_
from sqlalchemy.orm import Session

from auth import require_admin
from config import settings
from database import get_db
from models import AccountRequest, AnalysisRun, AppUser, Job, JobExecution, JobLog, Project, utcnow
from routers.jobs import cancel_job, retry_job
from schemas import JobAccepted, JobRetryRequest
from routers.admin_resources import router as resources_router
from services.admin_filters import utc_range
from services.admin_monitoring import system_status
from services.job_execution import active_job_clause, blocking_execution_clause
from services.job_presentation import job_state_view, visible_job_counts

router = APIRouter(prefix="/admin", tags=["관리자 운영"], dependencies=[Depends(require_admin)])
router.include_router(resources_router)
JobState = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCEL_REQUESTED", "CANCELLED"]


def stamp(value):
    return value.isoformat() + "Z" if value else None


def stale_condition(now):
    cutoff = now - timedelta(seconds=settings.JOB_STALE_SECONDS)
    return (Job.status.in_(["RUNNING", "CANCEL_REQUESTED"]) | blocking_execution_clause()) & or_(
        Job.heartbeat_at < cutoff, Job.heartbeat_at.is_(None) & or_(Job.started_at < cutoff, Job.started_at.is_(None)))


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    now = utcnow()
    counts = visible_job_counts(db)
    return {"checked_at": stamp(now), "jobs": counts,
            "pending_requests": db.query(AccountRequest).filter_by(status="pending").count(),
            "active_users": db.query(AppUser).filter_by(active=True).count(),
            "long_queued": db.query(Job).filter(Job.status == "QUEUED", Job.queued_at < now - timedelta(minutes=30)).count(),
            "stale_running": db.query(Job).filter(stale_condition(now)).count(),
            "failed_24h": db.query(Job).filter(Job.status == "FAILED", Job.ended_at >= now - timedelta(hours=24)).count(),
            # 종료를 확인하지 못한 실행은 자원 예약을 계속 잡고 있으므로 관리자가 먼저 알아야 한다.
            "unverified_executions": db.query(JobExecution).filter(JobExecution.state == "UNVERIFIED").count()}


@router.get("/jobs")
def jobs(q: str = Query("", max_length=150), owner: str = Query("", max_length=100),
         status: JobState | None = None, job_type: str = Query("", max_length=50),
         attention: Literal["long_queued", "stale_running", "active", "failed_24h", "unverified"] | None = None,
         since: datetime | None = None, until: datetime | None = None,
         offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)):
    start, end = utc_range(since, until)
    now = utcnow()
    query = db.query(Job, Project).join(AnalysisRun, Job.run_id == AnalysisRun.id).join(Project, AnalysisRun.project_id == Project.id)
    if q.strip():
        query = query.filter(or_(Job.id.contains(q.strip(), autoescape=True), Project.name.contains(q.strip(), autoescape=True)))
    if owner.strip():
        query = query.filter(Project.owner_name.contains(owner.strip(), autoescape=True))
    if status:
        if status == "RUNNING":
            query = query.filter(or_(Job.status == "RUNNING", blocking_execution_clause() & Job.status.in_(("SUCCEEDED", "FAILED", "CANCELLED"))))
        elif status in ("SUCCEEDED", "FAILED", "CANCELLED"):
            query = query.filter(Job.status == status, ~blocking_execution_clause())
        else:
            query = query.filter(Job.status == status)
    if job_type:
        query = query.filter(Job.job_type == job_type)
    if start:
        query = query.filter(Job.queued_at >= start)
    if end:
        query = query.filter(Job.queued_at < end)
    if attention == "long_queued":
        query = query.filter(Job.status == "QUEUED", Job.queued_at < now - timedelta(minutes=30))
    elif attention == "stale_running":
        query = query.filter(stale_condition(now))
    elif attention == "active":
        query = query.filter(active_job_clause(), Job.status != "QUEUED")
    elif attention == "failed_24h":
        query = query.filter(Job.status == "FAILED", Job.ended_at >= now - timedelta(hours=24))
    elif attention == "unverified":
        query = query.filter(Job.id.in_(db.query(JobExecution.job_id).filter(JobExecution.state == "UNVERIFIED")))
    rows = query.order_by(Job.queued_at.desc().nullslast(), Job.id.desc()).offset(offset).limit(limit).all()
    return {"total": query.count(), "offset": offset, "limit": limit, "checked_at": stamp(now), "items": [
        {"id": job.id, "run_id": job.run_id, "project_id": project.id, "project_name": project.name,
         "owner_name": project.owner_name, "job_type": job.job_type, "status": job.status, "progress": job.progress,
         "queued_at": stamp(job.queued_at), "started_at": stamp(job.started_at),
         "heartbeat_at": stamp(job.heartbeat_at), "error_class": job.error_class, "retry_of": job.retry_of,
         **job_state_view(db, job), "ended_at": stamp(job_state_view(db, job)["ended_at"])}
        for job, project in rows]}


@router.get("/system")
def system():
    return system_status()


@router.get("/jobs/{job_id}")
def job_detail(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    entries = db.query(JobLog).filter_by(job_id=job_id).order_by(JobLog.id.desc()).limit(200).all()
    return {"id": job.id, "status": job.status, "error_class": job.error_class,
            "error_message": (job.error_message or "")[:2000],
            "queued_at": stamp(job.queued_at), "started_at": stamp(job.started_at),
            "heartbeat_at": stamp(job.heartbeat_at),
            "logs": "".join(row.message for row in reversed(entries))[-50000:],
            "log_limit": "최근 로그 최대 200건 · 50,000자", **job_state_view(db, job),
            "ended_at": stamp(job_state_view(db, job)["ended_at"])}


@router.post("/jobs/{job_id}/cancel")
def admin_cancel(job_id: str, db: Session = Depends(get_db)):
    if db.get(Job, job_id) is None:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    try:
        result = cancel_job(job_id, db)
    except HTTPException as exc:
        if exc.status_code == 400:
            raise HTTPException(400, "이미 종료되었거나 취소할 수 없는 작업입니다. 최신 상태를 확인해 주세요.") from exc
        raise
    return {**result, "message": "취소 요청을 접수했습니다."}


@router.post("/jobs/{job_id}/retry", response_model=JobAccepted)
def admin_retry(job_id: str, db: Session = Depends(get_db), payload: JobRetryRequest | None = Body(default=None)):
    return retry_job(job_id, db, payload)


@router.post("/jobs/{job_id}/reconcile-execution")
def reconcile_execution(job_id: str, request: Request, db: Session = Depends(get_db)):
    from services.resources import request_lock_timeout
    request_lock_timeout(db)
    job = db.query(Job).filter_by(id=job_id).with_for_update().one_or_none()
    execution = db.query(JobExecution).filter_by(job_id=job_id).with_for_update().one_or_none()
    if job is None or execution is None:
        raise HTTPException(404, "격리 실행 기록을 찾을 수 없습니다.")
    if execution.state != "UNVERIFIED":
        raise HTTPException(409, "종료 미확인 실행만 재확인할 수 있습니다.")
    execution.result_json = {**execution.result_json, "reconcile_requested_at": stamp(utcnow())}
    db.commit()
    request.state.audit_target = {"job_id": job_id, "attempt_token": execution.attempt_token, "action": "reconcile_execution"}
    return job_detail(job_id, db)
