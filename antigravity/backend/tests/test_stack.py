"""기술 스택 교체의 상태 경계와 이관 경로를 검증한다. 분석 도구는 실행하지 않는다."""
import asyncio
import datetime

import pytest

from database import SessionLocal
from job_engine import job_engine
from models import AnalysisRun, Job, Project, utcnow
from sqlalchemy.exc import OperationalError
from scripts.migrate_sqlite import rebase_storage
from tasks import execute_job


@pytest.fixture
def stack_run(client):
    with SessionLocal() as db:
        project = Project(name="스택 검증", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
        db.add(run)
        db.commit()
        return run.id


def test_broker_failure_is_persisted(stack_run, monkeypatch):
    async def handler(ctx):
        ctx.set_result(checked=True)
    job_engine.register("STACK_TEST")(handler)

    def unavailable(*args, **kwargs):
        raise ConnectionError("검증용 연결 실패")
    monkeypatch.setattr(execute_job, "apply_async", unavailable)
    with SessionLocal() as db:
        job = job_engine.enqueue(db, stack_run, "STACK_TEST")
        from models import JobDispatch
        entry = db.get(JobDispatch, job.id)
        assert job.status == "QUEUED" and job.ended_at is None
        assert entry is not None and entry.last_error_code == "QUEUE_UNAVAILABLE" and entry.sent_at is None


def test_database_failure_before_claim_retries_same_celery_delivery(stack_run, client, wait, monkeypatch):
    calls = []
    async def probe(ctx):
        ctx.set_result(recovered=True)
    job_engine.register("CLAIM_DB_RETRY")(probe)
    def claim_after_recovery(job_id, worker, redelivered=False):
        calls.append(job_id)
        if len(calls) == 1:
            raise OperationalError("검증용 claim", {}, ConnectionError("일시 DB 연결 실패"))
        asyncio.run(job_engine.execute(job_id, worker, redelivered))
    monkeypatch.setattr("tasks.supervise_job", claim_after_recovery)
    with SessionLocal() as db:
        job_id = job_engine.enqueue(db, stack_run, "CLAIM_DB_RETRY").id
    done = wait(client, job_id)
    assert done["status"] == "SUCCEEDED" and done["result_json"]["recovered"] is True
    assert len(calls) >= 2 and set(calls) == {job_id}


def test_duplicate_delivery_and_queued_cancellation(stack_run):
    calls = []
    async def handler(ctx):
        calls.append(ctx.job_id)
    job_engine.register("STACK_ONCE")(handler)
    with SessionLocal() as db:
        db.add_all([Job(id="STACK-ONCE", run_id=stack_run, job_type="STACK_ONCE", status="QUEUED"),
                    Job(id="STACK-CANCEL", run_id=stack_run, job_type="STACK_ONCE", status="QUEUED")])
        db.commit()
        assert job_engine.cancel(db, "STACK-CANCEL")
    asyncio.run(job_engine.execute("STACK-ONCE"))
    asyncio.run(job_engine.execute("STACK-ONCE"))
    asyncio.run(job_engine.execute("STACK-CANCEL"))
    assert calls == ["STACK-ONCE"]
    assert job_engine.status("STACK-CANCEL") == "CANCELLED"


def test_api_restart_preserves_live_worker_and_queue(stack_run):
    now = utcnow()
    with SessionLocal() as db:
        db.add_all([Job(id="STACK-LIVE", run_id=stack_run, job_type="STACK_TEST", status="RUNNING",
                        heartbeat_at=now, started_at=now),
                    Job(id="STACK-QUEUED", run_id=stack_run, job_type="STACK_TEST", status="QUEUED"),
                    Job(id="STACK-LOST", run_id=stack_run, job_type="STACK_TEST", status="RUNNING",
                        heartbeat_at=now - datetime.timedelta(hours=1), started_at=now - datetime.timedelta(hours=1))])
        db.commit()
    job_engine.recover_stale_jobs()
    assert job_engine.status("STACK-LIVE") == "RUNNING"
    assert job_engine.status("STACK-QUEUED") == "QUEUED"
    assert job_engine.status("STACK-LOST") == "RUNNING"


def test_running_cancellation_reaches_terminal_state(stack_run, client, wait):
    async def handler(ctx):
        # 테스트에서도 실제 Celery 워커로 실행한다. 실행 중 취소를 확인할 시간을 준다.
        await asyncio.sleep(0.5)
        ctx.check_cancelled()
    job_engine.register("STACK_CANCEL_RUNNING")(handler)
    with SessionLocal() as db:
        job = job_engine.enqueue(db, stack_run, "STACK_CANCEL_RUNNING")
        job_id = job.id
    import time
    deadline = time.monotonic() + 5
    while job_engine.status(job_id) == "QUEUED" and time.monotonic() < deadline:
        time.sleep(0.02)
    with SessionLocal() as db:
        assert job_engine.cancel(db, job_id)
    assert wait(client, job_id)["status"] == "CANCELLED"


def test_storage_paths_are_portable_and_do_not_escape():
    assert rebase_storage(r"D:\KAVAD\storage\artifacts\one.pdb", r"D:\KAVAD\storage", "/app/storage") == "/app/storage/artifacts/one.pdb"
    with pytest.raises(ValueError):
        rebase_storage(r"D:\elsewhere\one.pdb", r"D:\KAVAD\storage", "/app/storage")
    with pytest.raises(ValueError):
        rebase_storage("/storage/../secret", "/storage", "/app/storage")
