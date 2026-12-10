"""계산 결과가 확정되어도 프로세스 정리가 끝나기 전에는 활성 상태로 전달한다."""
from sqlalchemy import func
from sqlalchemy.orm import Session

from models import Job, JobDispatch, JobExecution
from services.resource_presentation import job_resource_view


def visible_status(status: str, execution_state: str | None) -> str:
    if execution_state is not None and execution_state != "EXITED" and status in ("SUCCEEDED", "FAILED", "CANCELLED"):
        return "RUNNING"
    return status


def job_state_view(db: Session, job: Job) -> dict:
    execution = db.get(JobExecution, job.id)
    delivery = db.get(JobDispatch, job.id)
    state = execution.state if execution else None
    def stamp(value):
        return value.isoformat() + "Z" if value else None
    return {"status": visible_status(job.status, state), "result_committed": job.status == "SUCCEEDED",
        "resources": job_resource_view(db, job, execution),
        "ended_at": job.ended_at if state in (None, "EXITED") else None,
        "execution": {"state": state, "termination_confirmed": state == "EXITED",
            "stop_reason": execution.stop_reason, "started_at": stamp(execution.started_at),
            "heartbeat_at": stamp(execution.heartbeat_at), "ended_at": stamp(execution.ended_at),
            "ram_limit_bytes": execution.limits_json.get("ram_limit_bytes"),
            "observed_peak_rss_bytes": execution.result_json.get("peak_rss_bytes"),
            "memory_enforcement": "observed_rss"} if execution else None,
        "delivery": {"state": "SENT" if delivery.sent_at else "RETRY_WAIT" if delivery.last_error_code else "WAITING",
            "attempts": delivery.attempts, "error_code": delivery.last_error_code,
            "next_attempt_at": stamp(delivery.next_attempt_at)} if delivery else None}


def visible_job_counts(db: Session, run_id: int | None = None) -> dict[str, int]:
    query = db.query(Job.status, JobExecution.state, func.count(Job.id)).outerjoin(JobExecution, JobExecution.job_id == Job.id)
    if run_id is not None:
        query = query.filter(Job.run_id == run_id)
    counts: dict[str, int] = {}
    for status, state, count in query.group_by(Job.status, JobExecution.state).all():
        key = visible_status(status, state)
        counts[key] = counts.get(key, 0) + count
    return counts
