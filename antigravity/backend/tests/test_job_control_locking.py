"""실제 제어 쿼리를 PG 방언으로 컴파일해 Job/실행 잠금과 토큰 fence를 확인한다."""
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

import job_engine as engine_module
from job_engine import JobCancelled, JobContext
from models import Job
from services import job_execution, resources


@pytest.mark.parametrize("operation", ["active", "writable", "locked", "duplicate_claim"])
def test_actual_job_queries_compile_to_no_key_update_and_execution_stays_for_update(monkeypatch, operation):
    statements = []
    job = SimpleNamespace(id="J-COMPILE", status="RUNNING", run_id=1, job_type="UPLOAD_COMMIT")
    execution = SimpleNamespace(attempt_token="same-token", state="RUNNING")

    def fetch(query):
        statements.append(str(query.statement.compile(dialect=postgresql.dialect())))
        return job if query.column_descriptions[0]["entity"] is Job else execution

    monkeypatch.setattr(Query, "one_or_none", fetch)
    ctx = JobContext(job.id, 1, "UPLOAD_COMMIT", {}, attempt_token="same-token")
    with Session() as db:
        if operation == "active":
            assert job_execution.ensure_active(db, ctx) is job
        elif operation == "writable":
            assert engine_module.job_engine._lock_writable(db, job.id, "same-token") is job
        elif operation == "locked":
            assert job_execution._locked(db, job.id, "same-token") == (job, execution)
        else:
            monkeypatch.setattr(job_execution, "SessionLocal", Session)
            monkeypatch.setattr(resources, "lock_resources", lambda _db: SimpleNamespace())
            assert job_execution.claim_execution(job.id, "worker", {}, {}) is None
    assert statements[0].endswith("FOR NO KEY UPDATE")
    assert "FOR KEY SHARE" not in statements[0]
    if operation != "duplicate_claim":
        assert len(statements) == 2 and statements[1].endswith("FOR UPDATE")


@pytest.mark.parametrize("operation", ["active", "writable", "locked"])
def test_no_key_update_keeps_stale_attempt_fenced(monkeypatch, operation):
    job = SimpleNamespace(id="J-FENCE", status="RUNNING", run_id=1, job_type="UPLOAD_COMMIT")
    execution = SimpleNamespace(attempt_token="current", state="RUNNING")
    monkeypatch.setattr(Query, "one_or_none", lambda query:
        job if query.column_descriptions[0]["entity"] is Job else execution)
    ctx = JobContext(job.id, 1, "UPLOAD_COMMIT", {}, attempt_token="stale")
    with Session() as db:
        if operation == "locked":
            assert job_execution._locked(db, job.id, "stale") == (None, None)
        else:
            with pytest.raises(JobCancelled):
                if operation == "active":
                    job_execution.ensure_active(db, ctx)
                else:
                    engine_module.job_engine._lock_writable(db, job.id, "stale")


def test_postgres_key_share_argument_retains_exclusive_state_lock_semantics():
    assert str(select(Job.id).with_for_update(key_share=True).compile(dialect=postgresql.dialect())).endswith("FOR NO KEY UPDATE")
    assert str(select(Job.id).with_for_update(read=True, key_share=True).compile(dialect=postgresql.dialect())).endswith("FOR KEY SHARE")
