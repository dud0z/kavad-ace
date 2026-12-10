"""DB에 Job 상태를 저장하고 Redis/Celery의 별도 워커로 실행을 위임한다."""
import asyncio
import datetime
import functools
import logging
import traceback
import uuid
from typing import Any, Awaitable, Callable, Optional, cast

from sqlalchemy import or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal
from models import AnalysisRun, Job, JobDispatch, JobExecution, JobLog, utcnow
from services.execution_context import current_attempt
from services.tool_versions import capture_versions

logger = logging.getLogger("kavad.jobs")
ACTIVE_STATUSES = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")
TERMINAL_STATUSES = ("SUCCEEDED", "FAILED", "CANCELLED")
STALE_WARNING_CODE = "EXECUTION_CHECK_REQUIRED"


class JobError(Exception):
    """분류된 작업 실패. code는 Job.error_class로 기록된다."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class JobCancelled(Exception):
    """워커가 DB에 기록된 취소 요청을 확인했을 때 발생한다."""


class JobConflictError(Exception):
    """같은 분석 회차·종류의 기존 작업이 실제 종료되기 전 제출을 차단한다."""

    def __init__(self, active_job_id: str):
        self.active_job_id = active_job_id
        self.message = "같은 분석 회차의 동일한 작업이 진행 중입니다. 취소 요청 중인 작업도 종료될 때까지 기다려 주세요."
        super().__init__(self.message)


def _ts() -> str:
    return datetime.datetime.now().astimezone().strftime("%H:%M:%S")


class JobContext:
    """기존 핸들러의 로그·진행률·결과 인터페이스를 유지한다."""

    def __init__(self, job_id: str, run_id: int, job_type: str, params: dict, attempt_token: str | None = None):
        self.job_id = job_id
        self.run_id = run_id
        self.job_type = job_type
        self.params = params or {}
        self.attempt_token = attempt_token

    def check_cancelled(self) -> None:
        with SessionLocal() as db:
            self.lock_active(db)

    def lock_active(self, db: Session) -> Job:
        from services.job_execution import ensure_active
        return ensure_active(db, self)

    def complete(self, db: Session, result: dict, message: str) -> None:
        # 도메인 쓰기도 같은 트랜잭션에 속한다. fence 실패 시 모두 rollback된다.
        db.flush()
        job = self.lock_active(db)
        job.result_json = {**(job.result_json or {}), **result}
        job.status, job.progress, job.ended_at = "SUCCEEDED", 100, utcnow()
        db.add(JobLog(job_id=job.id, message=message + "\n"))
        db.commit()

    def log(self, message: str) -> None:
        self.check_cancelled()
        job_engine.append_log(self.job_id, message, self.attempt_token)

    def progress(self, value: int, message: Optional[str] = None) -> None:
        self.check_cancelled()
        job_engine.update_progress(self.job_id, value, self.attempt_token)
        if message:
            self.log(message)

    def set_result(self, **values: Any) -> None:
        self.check_cancelled()
        with SessionLocal() as db:
            job = self.lock_active(db)
            job.result_json = {**(job.result_json or {}), **values}
            db.commit()

    async def run_blocking(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        self.check_cancelled()
        result = await asyncio.to_thread(functools.partial(func, *args, **kwargs))
        # 스레드는 강제 종료할 수 없으므로 처리 종료 후 취소를 확인한다.
        self.check_cancelled()
        return result


JobHandler = Callable[[JobContext], Awaitable[None]]


class JobEngine:
    """API는 영속화와 배송을 담당하고 실행은 Celery 워커가 담당한다."""

    def __init__(self):
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str) -> Callable[[JobHandler], JobHandler]:
        def decorator(func: JobHandler) -> JobHandler:
            self._handlers[job_type] = func
            return func
        return decorator

    def append_log(self, job_id: str, message: str, attempt_token: str | None = None) -> None:
        with SessionLocal() as db:
            self._lock_writable(db, job_id, attempt_token)
            db.add(JobLog(job_id=job_id, message=f"[{_ts()}] {message}\n"))
            db.commit()

    def _lock_writable(self, db: Session, job_id: str, attempt_token: str | None) -> Job:
        from services.job_execution import lock_execution
        # FOR NO KEY UPDATE로 진행률·로그 갱신을 직렬화하고 적재 FK 잠금과는 공존한다.
        job = db.query(Job).filter_by(id=job_id).with_for_update(key_share=True).one_or_none()
        if job is None or job.status != "RUNNING":
            raise JobCancelled()
        lock_execution(db, job_id, attempt_token)
        return job

    def update_progress(self, job_id: str, progress: int, attempt_token: str | None = None) -> None:
        with SessionLocal() as db:
            job = self._lock_writable(db, job_id, attempt_token)
            job.progress = max(0, min(100, int(progress)))
            db.commit()

    def _transition(self, job_id: str, status: str, log: str, **fields: Any) -> None:
        with SessionLocal() as db:
            # 완료·취소된 상태를 다른 프로세스에서 덮어쓰지 않는다.
            expected = ("RUNNING",) if status == "SUCCEEDED" else ACTIVE_STATUSES
            changed = cast(CursorResult[Any], db.execute(update(Job).where(Job.id == job_id, Job.status.in_(expected)).values(
                status=status, **fields))).rowcount
            if changed:
                db.add(JobLog(job_id=job_id, message=f"[{_ts()}] {log}\n"))
            db.commit()

    def status(self, job_id: str) -> Optional[str]:
        with SessionLocal() as db:
            return db.query(Job.status).filter(Job.id == job_id).scalar()

    def enqueue(self, db: Session, run_id: int, job_type: str, params: Optional[dict] = None,
                retry_of: Optional[str] = None, ram_grade: str | None = None) -> Job:
        if job_type not in self._handlers:
            raise ValueError(f"등록되지 않은 작업 유형입니다: {job_type}")
        try:
            from services.resources import add_request, request_lock_timeout
            request_lock_timeout(db)
            # PostgreSQL에서 빈 작업 목록도 직렬화하도록 항상 존재하는 회차 행을 잠근다.
            # SQLite 격리 테스트는 FOR UPDATE를 지원하지 않아 동시성 증거를 대신하지 않는다.
            db.execute(select(AnalysisRun.id).where(AnalysisRun.id == run_id).with_for_update()).scalar_one()
            from services.job_execution import active_job_clause
            active = db.query(Job.id).filter(
                Job.run_id == run_id, Job.job_type == job_type, active_job_clause()
            ).order_by(Job.queued_at, Job.id).first()
            if active:
                raise JobConflictError(active.id)
            now = utcnow()
            job_id = f"J-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
            job = Job(id=job_id, run_id=run_id, job_type=job_type, status="QUEUED", progress=0,
                      worker="celery", params_json=params or {}, result_json={}, retry_of=retry_of,
                      queued_at=now, logs=f"[{_ts()}] 작업 {job_id} ({job_type}) 대기 중.\n")
            db.add(job)
            # ORM 관계가 없는 JobDispatch보다 Job 본체를 먼저 INSERT하여 FK 순서를 보장한다.
            db.flush()
            db.add(JobDispatch(job_id=job_id, next_attempt_at=now))
            add_request(db, job, ram_grade)
            if job_type in ("UPLOAD_VALIDATE", "UPLOAD_COMMIT"):
                from services.upload_sessions import prepare_job
                # 입력 봉인과 Job을 같은 트랜잭션에서 보이게 한 뒤 다시 잠가 검사한다.
                db.flush()
                prepare_job(db, job)
            db.commit()
        except Exception:
            # 거부된 요청의 미확정 설정과 회차 잠금을 함께 반환한다.
            db.rollback()
            raise
        # 접수 응답은 배정·브로커 잠금을 기다리지 않는다. 주기 실행기가 outbox를 처리한다.
        db.refresh(job)
        return job

    def retry(self, db: Session, job_id: str, ram_grade: str | None = None) -> Job:
        original = db.get(Job, job_id)
        if not original:
            raise LookupError("작업을 찾을 수 없습니다.")
        if original.status not in ("FAILED", "CANCELLED"):
            raise ValueError("실패하거나 취소된 작업만 재시도할 수 있습니다.")
        execution = db.get(JobExecution, job_id)
        if execution is not None and execution.state != "EXITED":
            raise JobConflictError(job_id)
        from models import ResourceReservation
        previous = db.get(ResourceReservation, job_id)
        grade = ram_grade or (previous.ram_grade if previous else None)
        return self.enqueue(db, original.run_id, original.job_type, dict(original.params_json or {}), original.id, grade)

    def cancel(self, db: Session, job_id: str) -> bool:
        from services.resources import lock_resources, release_locked, request_lock_timeout
        request_lock_timeout(db)
        pool = lock_resources(db)
        # 조건부 UPDATE로 워커의 시작·완료와 경합해도 상태를 보존한다.
        queued = cast(CursorResult[Any], db.execute(update(Job).where(Job.id == job_id, Job.status == "QUEUED").values(
            status="CANCELLED", ended_at=utcnow()))).rowcount
        running = cast(CursorResult[Any], db.execute(update(Job).where(Job.id == job_id, Job.status == "RUNNING").values(
            status="CANCEL_REQUESTED"))).rowcount
        if queued or running:
            db.add(JobLog(job_id=job_id, message=f"[{_ts()}] " + ("대기 중 작업 취소.\n" if queued else "취소 요청. 현재 처리 종료 후 취소됩니다.\n")))
        if running:
            execution = db.query(JobExecution).filter_by(job_id=job_id).with_for_update().one_or_none()
            if execution is not None and execution.state != "EXITED":
                execution.state, execution.stop_reason = "STOPPING", execution.stop_reason or "CANCELLED"
        if queued:
            release_locked(db, pool, job_id)
        db.commit()
        return bool(queued or running or self.status(job_id) == "CANCEL_REQUESTED")

    def dispatch_pending(self, job_id: str | None = None, limit: int = 16,
                         session_factory: Callable[[], Session] | None = None) -> int:
        """영속 배송 행을 전달한다. 불확실한 publish는 재배송하고 실행 중 상태를 보존한다."""
        from services.resources import admit_pending
        from models import ResourceReservation
        admit_pending(session_factory)
        delivered = 0
        for _ in range(1 if job_id else limit):
            with (session_factory or SessionLocal)() as db:
                query = db.query(JobDispatch).join(ResourceReservation, ResourceReservation.job_id == JobDispatch.job_id).filter(
                    ResourceReservation.state == "HELD", JobDispatch.sent_at.is_(None),
                    JobDispatch.next_attempt_at <= utcnow())
                if job_id:
                    query = query.filter(JobDispatch.job_id == job_id)
                entry = query.order_by(JobDispatch.next_attempt_at).with_for_update(of=JobDispatch, skip_locked=True).first()
                if entry is None:
                    break
                job = db.get(Job, entry.job_id)
                if job is None or job.status != "QUEUED":
                    entry.sent_at = utcnow()
                    db.commit()
                    continue
                entry.attempts += 1
                try:
                    from tasks import execute_job
                    execute_job.apply_async(args=[entry.job_id], task_id=entry.job_id)
                except Exception:
                    logger.warning("Job %s 큐 전달 미확정. 대기 상태를 유지하고 재배송합니다.", entry.job_id)
                    entry.last_error_code = "QUEUE_UNAVAILABLE"
                    entry.next_attempt_at = utcnow() + datetime.timedelta(seconds=settings.JOB_DELIVERY_RETRY_SECONDS)
                else:
                    entry.sent_at, entry.last_error_code = utcnow(), None
                    delivered += 1
                db.commit()
                if entry.last_error_code:
                    # 큐 장애 중에는 한 번의 확인만 하고 다음 주기에 다시 시도한다.
                    break
        return delivered

    def recover_stale_jobs(self) -> int:
        """생존 신호 지연을 한 번 기록한다. 실제 종료 증거 없이 상태를 확정하지 않는다."""
        cutoff = utcnow() - datetime.timedelta(seconds=settings.JOB_STALE_SECONDS)
        stale_condition = or_(Job.heartbeat_at < cutoff,
                              Job.heartbeat_at.is_(None) & or_(Job.started_at < cutoff, Job.started_at.is_(None)))
        with SessionLocal() as db:
            stale = db.query(Job.id).filter(
                Job.status.in_(("RUNNING", "CANCEL_REQUESTED")), stale_condition
            ).with_for_update(skip_locked=True).all()
            warned = 0
            for job in stale:
                previous = db.query(JobLog.id).filter(
                    JobLog.job_id == job.id, JobLog.message.contains(f"[{STALE_WARNING_CODE}]")
                ).first()
                if previous is None:
                    db.add(JobLog(job_id=job.id, message=(
                        f"[{_ts()}] [{STALE_WARNING_CODE}] 워커 생존 신호가 늦어 실행 확인이 필요합니다. "
                        "실제 종료가 확인될 때까지 작업 상태와 중복 실행 차단을 유지합니다.\n"
                    )))
                    warned += 1
            db.commit()
            return warned

    async def _heartbeat(self, job_id: str, attempt_token: str | None = None) -> None:
        while True:
            await asyncio.sleep(settings.JOB_HEARTBEAT_SECONDS)
            with SessionLocal() as db:
                try:
                    job = self._lock_writable(db, job_id, attempt_token)
                except JobCancelled:
                    return
                job.heartbeat_at = utcnow()
                db.commit()

    async def execute(self, job_id: str, worker: str = "celery", redelivered: bool = False,
                      attempt_token: str | None = None) -> None:
        """감독자가 확보한 시도만 실행한다. 직접 호출은 격리 단위 검증용으로 보존한다."""
        with SessionLocal() as db:
            if attempt_token is None:
                from services.job_execution import blocking_execution_clause
                claimed = cast(CursorResult[Any], db.execute(update(Job).where(
                    Job.id == job_id, Job.status == "QUEUED", ~blocking_execution_clause()).values(
                    status="RUNNING", started_at=utcnow(), heartbeat_at=utcnow(), worker=worker))).rowcount
                if claimed:
                    db.add(JobLog(job_id=job_id, message=f"[{_ts()}] 인라인 검증 실행 시작.\n"))
                db.commit()
                if not claimed:
                    if redelivered:
                        self.recover_stale_jobs()
                    return
            job = db.get(Job, job_id)
            if job is None:
                return
            ctx = JobContext(job.id, job.run_id, job.job_type, dict(job.params_json or {}), attempt_token)
            try:
                ctx.lock_active(db)
            except JobCancelled:
                return
        context_token = current_attempt.set(attempt_token)
        heartbeat = asyncio.create_task(self._heartbeat(job_id, attempt_token))
        def fail(status: str, message: str, **fields: Any) -> None:
            if attempt_token is not None:
                from services.job_execution import record_child_error
                record_child_error(job_id, attempt_token, status, message, **fields)
            else:
                self._transition(job_id, status, message, **fields)
        try:
            with SessionLocal() as db:
                ctx.lock_active(db)
                capture_versions(db, "job_start", job_id)
                db.commit()
            await self._handlers[ctx.job_type](ctx)
            # 산출물·최신 포인터·성공 상태를 한 트랜잭션에서 확정한 핸들러를 지원한다.
            if self.status(job_id) == "SUCCEEDED":
                return
            ctx.check_cancelled()
            with SessionLocal() as db:
                ctx.complete(db, {}, "작업 완료.")
        except (JobCancelled, asyncio.CancelledError):
            fail("CANCELLED", "작업 취소를 확인했습니다. 실행기 종료를 기다립니다.", ended_at=utcnow())
        except JobError as exc:
            fail("FAILED", f"오류 [{exc.code}]: {exc.message}",
                             error_class=exc.code, error_message=exc.message, ended_at=utcnow())
        except Exception as exc:
            logger.exception("Job %s 오류", job_id)
            fail("FAILED", f"오류: {exc}\n{traceback.format_exc()}",
                             error_class=exc.__class__.__name__, error_message=str(exc), ended_at=utcnow())
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            current_attempt.reset(context_token)


job_engine = JobEngine()
