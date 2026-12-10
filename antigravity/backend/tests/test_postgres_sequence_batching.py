"""실제 PostgreSQL에서 공개 복사 행의 배치·메모리·원자성·서버 커서를 검증한다."""
from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session, sessionmaker

from models import AnalysisRun
from tests import test_sequence_batching as cases
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


@pytest.fixture
def pg_batch_db(postgres_sandbox: PostgresSandbox) -> Iterator[tuple[Session, AnalysisRun]]:
    sessions = sessionmaker(bind=postgres_sandbox.engine, autoflush=False, expire_on_commit=False)
    with sessions() as db:
        yield db, cases.make_run(db)


@pytest.mark.parametrize("bounded_memory", [False, True])
def test_postgres_batch_dedup_evidence_and_loaded_restricted(pg_batch_db, monkeypatch, bounded_memory):
    db, run = pg_batch_db
    cases.assert_dedup_contract(db, run, monkeypatch, bounded_memory)


@pytest.mark.parametrize("cancelled", [False, True])
def test_postgres_late_parser_failure_and_cancel_are_atomic(pg_batch_db, monkeypatch, cancelled):
    db, run = pg_batch_db
    cases.assert_late_rollback(db, run, monkeypatch, cancelled)


def test_postgres_sql_round_trips_are_per_batch(pg_batch_db):
    cases.assert_sql_batches(*pg_batch_db)


def test_postgres_heap_stays_bounded_as_run_grows(pg_batch_db):
    cases.assert_flat_heap(*pg_batch_db)


def test_postgres_host_search_and_scalar_server_cursor(pg_batch_db, monkeypatch):
    db, run = pg_batch_db
    cases.assert_host_contract(db, run, monkeypatch)


def test_postgres_batch_boundary_observes_cancellation_on_another_connection(pg_batch_db, monkeypatch):
    from uuid import uuid4
    from sqlalchemy import func, select, update
    import job_engine as engine_module
    from job_engine import JobCancelled, JobContext
    from models import Job, Sequence, SequenceOccurrence
    from services import sequences as service
    db, run = pg_batch_db
    sessions = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(engine_module, "SessionLocal", sessions)
    monkeypatch.setattr(service, "INGEST_BATCH_ROWS", 2)
    job_id = f"J-BATCH-CANCEL-{uuid4().hex[:16]}"
    db.add(Job(id=job_id, run_id=run.id, job_type="UPLOAD_COMMIT", status="RUNNING"))
    db.commit()
    ctx = JobContext(job_id, run.id, "UPLOAD_COMMIT", {})
    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            assert db.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 2
            # 적재 연결의 Run 잠금과 별개로 취소 요청이 Job 행에 반영되어야 한다.
            with sessions() as cancellation:
                cancellation.execute(update(Job).where(Job.id == job_id).values(status="CANCEL_REQUESTED"))
                cancellation.commit()
        ctx.check_cancelled()

    with pytest.raises(JobCancelled):
        service.ingest_records(db, run, (cases.record(i) for i in range(8)), source="GISAID", restricted=True,
                               check_cancelled=check, origin_job_id=ctx.job_id)
    db.rollback()
    assert calls == 3
    assert db.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 0
    assert db.scalar(select(func.count()).select_from(SequenceOccurrence)) == 0
    with sessions() as observer:
        job = observer.get(Job, job_id)
        assert job and job.status == "CANCEL_REQUESTED" and job.result_json == {}
