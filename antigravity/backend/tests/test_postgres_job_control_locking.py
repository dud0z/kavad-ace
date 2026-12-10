"""적재 FK가 Job KEY SHARE를 보유할 때 실제 PG 제어 경로와 잠금 호환표를 검사한다."""
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

import job_engine as engine_module
from job_engine import JobCancelled, JobContext
from models import Job, JobExecution, Sequence, SequenceOccurrence
from services import job_execution, resources, sequences
from tests import test_sequence_batching as cases
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


@pytest.fixture
def fk_job(postgres_sandbox: PostgresSandbox, monkeypatch):
    sessions = sessionmaker(bind=postgres_sandbox.engine, autoflush=False, expire_on_commit=False)

    @contextmanager
    def control_session() -> Iterator[Session]:
        with sessions() as control:
            # 잘못된 잠금으로 회귀해도 프로세스끼리 무기한 기다리지 않게 한다.
            control.execute(text("SET LOCAL lock_timeout = '750ms'"))
            yield control

    monkeypatch.setattr(engine_module, "SessionLocal", control_session)
    monkeypatch.setattr(job_execution, "SessionLocal", control_session)
    monkeypatch.setattr(sequences, "INGEST_BATCH_ROWS", 2)
    with sessions() as ingestion:
        run = cases.make_run(ingestion)
        job_id, token = f"J-FK-{uuid4().hex}", uuid4().hex
        ingestion.add(Job(id=job_id, run_id=run.id, job_type="UPLOAD_COMMIT", status="RUNNING"))
        ingestion.flush()
        ingestion.add(JobExecution(job_id=job_id, attempt_token=token, state="RUNNING", worker_instance="fk-worker",
            worker_hostname="fk-worker@local", identity_json={}, limits_json={"ram_limit_bytes": 224 * 1024**2}, result_json={}))
        ingestion.commit()
        yield ingestion, run, JobContext(job_id, run.id, "UPLOAD_COMMIT", {}, attempt_token=token), control_session
        ingestion.rollback()


def assert_fk_key_share_is_held(control_session, job_id: str) -> None:
    with pytest.raises(DBAPIError) as error:
        with control_session() as contender:
            contender.execute(select(Job.id).where(Job.id == job_id).with_for_update(nowait=True)).one()
    assert getattr(error.value.orig, "sqlstate", None) == "55P03"


@pytest.mark.parametrize("operation", ["check", "progress", "heartbeat", "observe", "cancel", "stop", "duplicate_claim"])
def test_ingest_fk_does_not_block_independent_control_sessions(fk_job, operation):
    ingestion, run, ctx, controls = fk_job
    calls = 0
    exercised = False

    def check() -> None:
        nonlocal calls, exercised
        calls += 1
        if calls == 3:
            assert ingestion.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 2
            # 실제 origin_job_id FK가 보유한 KEY SHARE를 더 강한 잠금의 NOWAIT 거부로 입증한다.
            assert_fk_key_share_is_held(controls, ctx.job_id)
            if operation == "progress":
                ctx.progress(37)
            elif operation == "heartbeat":
                assert job_execution.heartbeat_execution(ctx.job_id, ctx.attempt_token,
                    rss_bytes=123, tracked_descendants=[{"pid": 1234}])
            elif operation == "observe":
                observed = job_execution.execution_snapshot(ctx.job_id, ctx.attempt_token)
                assert observed and observed["state"] == "RUNNING" and observed["job_status"] == "RUNNING"
            elif operation == "cancel":
                with controls() as cancellation:
                    assert engine_module.job_engine.cancel(cancellation, ctx.job_id)
            elif operation == "stop":
                assert job_execution.request_stop(ctx.job_id, ctx.attempt_token, "CANCELLED")
            elif operation == "duplicate_claim":
                assert job_execution.claim_execution(ctx.job_id, "duplicate-worker", {}, {}) is None
            exercised = True
        ctx.check_cancelled()

    def ingest() -> None:
        sequences.ingest_records(ingestion, run, (cases.record(index) for index in range(4)), source="GISAID",
            restricted=True, origin_job_id=ctx.job_id, check_cancelled=check)

    if operation in ("cancel", "stop"):
        with pytest.raises(JobCancelled):
            ingest()
    else:
        ingest()
    assert exercised
    with controls() as observer:
        # 제어 연결의 커밋이 적재 연결의 행을 함께 커밋하지 않는다.
        assert observer.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 0
    ingestion.rollback()
    assert ingestion.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 0
    assert ingestion.scalar(select(func.count()).select_from(SequenceOccurrence)) == 0
    with controls() as observer:
        job, execution = observer.get(Job, ctx.job_id), observer.get(JobExecution, ctx.job_id)
        assert job is not None and execution is not None and execution.attempt_token == ctx.attempt_token
        assert job.status == ("CANCEL_REQUESTED" if operation in ("cancel", "stop") else "RUNNING")
        assert execution.state == ("STOPPING" if operation in ("cancel", "stop") else "RUNNING")
        if operation == "progress":
            assert job.progress == 37
        elif operation == "duplicate_claim":
            # 재배송 조회가 끝난 뒤 전역 예약 잠금을 다시 획득할 수 있어야 한다.
            observer.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": resources.RESOURCE_LOCK})
        elif operation == "heartbeat":
            assert execution.result_json["rss_bytes"] == 123
            assert execution.identity_json["tracked_descendants"] == [{"pid": 1234}]


def test_job_no_key_update_remains_exclusive_between_status_writers(fk_job):
    _ingestion, _run, ctx, controls = fk_job
    with controls() as writer:
        job_execution.ensure_active(writer, ctx)
        with pytest.raises(DBAPIError) as error:
            with controls() as contender:
                job_execution.ensure_active(contender, ctx)
        assert getattr(error.value.orig, "sqlstate", None) == "55P03"
        assert "FOR NO KEY UPDATE" in str(error.value.statement)
    with controls() as next_writer:
        assert job_execution.ensure_active(next_writer, ctx).id == ctx.job_id


def test_actual_ingest_fk_still_blocks_parent_delete_and_key_update(fk_job):
    ingestion, run, ctx, controls = fk_job
    sequences.ingest_records(ingestion, run, [cases.record(0)], source="GISAID", restricted=True,
                             origin_job_id=ctx.job_id)
    for statement in ("DELETE FROM job WHERE id = :id", "UPDATE job SET id = id || '-new' WHERE id = :id"):
        with pytest.raises(DBAPIError) as error:
            with controls() as contender:
                contender.execute(text(statement), {"id": ctx.job_id})
        assert getattr(error.value.orig, "sqlstate", None) == "55P03"
    assert_fk_key_share_is_held(controls, ctx.job_id)
