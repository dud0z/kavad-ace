"""실행 토큰과 종료 증거의 DB 경계만 검사한다. 실제 프로세스 검사는 별도다."""
from pathlib import Path
import shutil
import uuid

import pytest

from config import settings
from database import SessionLocal
from job_engine import JobCancelled, JobConflictError, JobContext, job_engine
from models import AnalysisRun, Job, JobExecution, Project
from services import job_execution as execution_service
from services.job_execution import claim_execution, finish_execution, request_stop, start_execution
from models import JobDispatch, utcnow
from tasks import execute_job


@pytest.fixture
def execution_case(client):
    job_id = "B-CONTRACT-" + uuid.uuid4().hex
    async def handler(ctx):
        return None
    job_engine.register("EXECUTION_CONTRACT")(handler)
    with SessionLocal() as db:
        project = Project(name="실행 계약 검증", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
        db.add(run)
        db.flush()
        db.add(Job(id=job_id, run_id=run.id, job_type="EXECUTION_CONTRACT", status="QUEUED", params_json={}))
        db.commit()
        run_id = run.id
    from services import resources
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None
        resources.add_request(db, job)
        db.commit()
    resources.admit_pending()
    allocation = resources.allocation_for_job(job_id)
    assert allocation is not None
    token = claim_execution(job_id, "검증 전용", {"worker_instance": "unit-inline-worker"}, allocation)
    assert token is not None and start_execution(job_id, token, {})
    ctx = JobContext(job_id, run_id, "EXECUTION_CONTRACT", {}, token)
    yield run_id, job_id, token, ctx
    finish_execution(job_id, token, 0, True, "PROCESS_EXIT", {"test_only": True})


def test_attempt_token_is_required_for_all_writes(execution_case):
    run_id, job_id, token, ctx = execution_case
    assert claim_execution(job_id, "중복", {"worker_instance": uuid.uuid4().hex}, {}) is None
    for wrong_token in (None, uuid.uuid4().hex):
        stale = JobContext(job_id, run_id, "EXECUTION_CONTRACT", {}, wrong_token)
        for write in (stale.check_cancelled, lambda: stale.progress(50), lambda: stale.log("잘못된 시도"),
                      lambda: stale.set_result(untrusted=True)):
            with pytest.raises(JobCancelled):
                write()
    ctx.set_result(confirmed=True)
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.result_json == {"confirmed": True} and job.progress == 0


def test_result_commit_does_not_release_execution_before_exit(execution_case):
    run_id, job_id, token, ctx = execution_case
    with SessionLocal() as db:
        ctx.complete(db, {"ok": True}, "검증 완료")
    with SessionLocal() as db:
        job, execution = db.get(Job, job_id), db.get(JobExecution, job_id)
        assert job is not None and execution is not None
        assert job.status == "SUCCEEDED" and execution.state == "RUNNING"
        with pytest.raises(JobConflictError):
            job_engine.enqueue(db, run_id, "EXECUTION_CONTRACT")
    finish_execution(job_id, token, -9, True, "PROCESS_EXIT", {})
    with SessionLocal() as db:
        job, execution = db.get(Job, job_id), db.get(JobExecution, job_id)
        assert job is not None and execution is not None
        assert job.status == "SUCCEEDED" and job.result_json == {"ok": True}
        assert execution.state == "EXITED" and execution.exit_code == -9


def test_stop_wins_before_domain_commit_and_unverified_stays_blocked(execution_case):
    run_id, job_id, token, ctx = execution_case
    assert request_stop(job_id, token, "RESOURCE_LIMIT_RAM")
    with SessionLocal() as db:
        run = db.get(AnalysisRun, run_id)
        assert run is not None
        run.parameters_json = {"unconfirmed_result": True}
        with pytest.raises(JobCancelled):
            ctx.complete(db, {"should_not_exist": True}, "잘못된 완료")
        db.rollback()
    finish_execution(job_id, token, -9, False, "RESOURCE_LIMIT_RAM", {})
    with SessionLocal() as db:
        run, execution = db.get(AnalysisRun, run_id), db.get(JobExecution, job_id)
        assert run is not None and execution is not None
        assert run.parameters_json == {} and execution.state == "UNVERIFIED" and execution.ended_at is None
        with pytest.raises(JobConflictError):
            job_engine.enqueue(db, run_id, "EXECUTION_CONTRACT")
    finish_execution(job_id, token, -9, True, "RESOURCE_LIMIT_RAM", {})
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.status == "FAILED" and job.error_class == "RESOURCE_LIMIT_RAM"


def test_unknown_kill_is_not_classified_as_oom(execution_case):
    _, job_id, token, _ = execution_case
    finish_execution(job_id, token, -9, True, None, {})
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.status == "FAILED" and job.error_class == "PROCESS_EXIT"


def test_scratch_reconcile_recovers_crash_after_exit_commit(execution_case, tmp_path, monkeypatch):
    run_id, job_id, token, _ = execution_case
    monkeypatch.setattr(settings, "ARTIFACT_DIR", tmp_path / "artifacts")
    scratch = settings.ARTIFACT_DIR / f"run_{run_id}" / job_id / f"attempt_{token}" / "scratch"
    scratch.mkdir(parents=True)
    marker = scratch / "temporary.bin"
    marker.write_bytes(b"temporary data")
    output = scratch.parent / "result.json"
    output.write_text("{}", encoding="utf-8")

    # 종료 커밋 직후 정리 호출에 도달하지 못한 중단 구간을 재현한다.
    with monkeypatch.context() as interrupted:
        interrupted.setattr(execution_service, "cleanup_scratch", lambda *_args: None)
        finish_execution(job_id, token, 0, True, "PROCESS_EXIT", {"recovery_marker": "preserved"})
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None and execution.state == "EXITED"
        assert execution.result_json.get("scratch_cleanup") is None
        assert execution.result_json.get("scratch_cleanup_attempted_at") is None
    assert marker.read_bytes() == b"temporary data"

    execution_service.reconcile_execution_scratch()

    assert not scratch.exists()
    assert output.read_text(encoding="utf-8") == "{}"
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None and execution.state == "EXITED"
        assert execution.result_json["scratch_cleanup"] == "COMPLETE"
        assert execution.result_json["scratch_cleanup_attempted_at"]
        assert execution.result_json["recovery_marker"] == "preserved"


def test_scratch_reconcile_retries_first_filesystem_error(execution_case, tmp_path, monkeypatch):
    run_id, job_id, token, _ = execution_case
    monkeypatch.setattr(settings, "ARTIFACT_DIR", tmp_path / "artifacts")
    scratch = settings.ARTIFACT_DIR / f"run_{run_id}" / job_id / f"attempt_{token}" / "scratch"
    scratch.mkdir(parents=True)
    marker = scratch / "temporary.bin"
    marker.write_bytes(b"retry data")
    original_rmtree = shutil.rmtree
    attempts: list[Path] = []

    def fail_first_owned_removal(path, *args, **kwargs):
        if Path(path) == scratch:
            attempts.append(Path(path))
            if len(attempts) == 1:
                raise OSError("첫 번째 임시 경로 정리 실패")
        return original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", fail_first_owned_removal)
    finish_execution(job_id, token, 0, True, "PROCESS_EXIT", {"recovery_marker": "preserved"})

    assert attempts == [scratch]
    assert marker.read_bytes() == b"retry data"
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None and execution.state == "EXITED"
        assert execution.result_json["scratch_cleanup"] == "RETRY_REQUIRED"
        assert execution.result_json["scratch_cleanup_attempted_at"]
        assert execution.result_json["recovery_marker"] == "preserved"

    execution_service.reconcile_execution_scratch()

    assert attempts == [scratch, scratch]
    assert not scratch.exists()
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None and execution.state == "EXITED"
        assert execution.result_json["scratch_cleanup"] == "COMPLETE"
        assert execution.result_json["scratch_cleanup_attempted_at"]
        assert execution.result_json["recovery_marker"] == "preserved"


def test_scratch_reconcile_preserves_unverified_attempt_and_marker(execution_case, tmp_path, monkeypatch):
    run_id, job_id, token, _ = execution_case
    monkeypatch.setattr(settings, "ARTIFACT_DIR", tmp_path / "artifacts")
    scratch = settings.ARTIFACT_DIR / f"run_{run_id}" / job_id / f"attempt_{token}" / "scratch"
    scratch.mkdir(parents=True)
    marker = scratch / "temporary.bin"
    marker.write_bytes(b"unverified data")
    previous_result = {
        "scratch_cleanup": "RETRY_REQUIRED",
        "scratch_cleanup_attempted_at": "2026-11-09T00:00:00+00:00",
        "recovery_marker": "preserved",
    }
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None
        execution.result_json = dict(previous_result)
        db.commit()
    finish_execution(job_id, token, None, False, "EXECUTION_CHECK_REQUIRED", {})

    execution_service.cleanup_scratch(job_id, run_id, token)
    execution_service.reconcile_execution_scratch()

    assert marker.read_bytes() == b"unverified data"
    with SessionLocal() as db:
        execution = db.get(JobExecution, job_id)
        assert execution is not None and execution.state == "UNVERIFIED"
        assert execution.ended_at is None
        assert execution.result_json == previous_result


def test_public_and_admin_status_waits_for_process_cleanup(execution_case, client):
    _, job_id, token, ctx = execution_case
    with SessionLocal() as db:
        ctx.complete(db, {"ok": True}, "결과 확정")
    visible = client.get(f"/api/jobs/{job_id}").json()
    assert visible["status"] == "RUNNING" and visible["result_committed"] is True
    assert visible["ended_at"] is None and visible["execution"]["termination_confirmed"] is False
    listed = client.get("/api/admin/jobs", params={"q": job_id, "status": "RUNNING"}).json()
    assert listed["total"] == 1 and listed["items"][0]["execution"]["state"] == "RUNNING"
    assert client.get("/api/admin/jobs", params={"q": job_id, "status": "SUCCEEDED"}).json()["total"] == 0
    finish_execution(job_id, token, 0, True, None, {})
    visible = client.get(f"/api/jobs/{job_id}").json()
    assert visible["status"] == "SUCCEEDED" and visible["execution"]["termination_confirmed"] is True


def test_committed_job_keeps_outbox_when_initial_dispatch_is_interrupted(execution_case, monkeypatch):
    run_id = execution_case[0]
    async def probe(ctx):
        return None
    job_engine.register("OUTBOX_PROBE")(probe)
    original_dispatch = job_engine.dispatch_pending
    monkeypatch.setattr(job_engine, "dispatch_pending", lambda *_args, **_kwargs: 0)
    with SessionLocal() as db:
        job = job_engine.enqueue(db, run_id, "OUTBOX_PROBE")
        job_id = job.id
        pending = db.get(JobDispatch, job_id)
        assert pending is not None and pending.sent_at is None and pending.attempts == 0
    deliveries = []
    monkeypatch.setattr(execute_job, "apply_async", lambda **kwargs: deliveries.append(kwargs))
    assert original_dispatch(job_id) == 1
    assert original_dispatch(job_id) == 0
    assert [item["task_id"] for item in deliveries] == [job_id]
    with SessionLocal() as db:
        job_engine.cancel(db, job_id)


def test_uncertain_publish_does_not_fail_already_started_job(execution_case, monkeypatch):
    run_id = execution_case[0]
    async def probe(ctx):
        return None
    job_engine.register("OUTBOX_UNCERTAIN")(probe)
    def delivered_then_response_lost(**kwargs):
        with SessionLocal() as other:
            job = other.get(Job, kwargs["task_id"])
            assert job is not None
            job.status = "RUNNING"
            other.commit()
        raise ConnectionError("전달 후 응답 유실")
    monkeypatch.setattr(execute_job, "apply_async", delivered_then_response_lost)
    with SessionLocal() as db:
        job = job_engine.enqueue(db, run_id, "OUTBOX_UNCERTAIN")
        assert job.status == "RUNNING" and job.ended_at is None and job.error_class is None
        entry = db.get(JobDispatch, job.id)
        assert entry is not None and entry.sent_at is None
        entry.next_attempt_at = utcnow()
        job_id = job.id
        db.commit()
    assert job_engine.dispatch_pending(job_id) == 0
    with SessionLocal() as db:
        saved_job, saved_entry = db.get(Job, job_id), db.get(JobDispatch, job_id)
        assert saved_job is not None and saved_entry is not None
        assert saved_job.status == "RUNNING" and saved_entry.sent_at is not None
        saved_job.status = "CANCELLED"
        db.commit()


def test_enqueue_flushes_job_before_dispatch(execution_case, monkeypatch):
    from sqlalchemy import event
    run_id = execution_case[0]
    async def probe(ctx):
        return None
    job_engine.register("ORDER_PROBE")(probe)
    monkeypatch.setattr(job_engine, "dispatch_pending", lambda *_args, **_kwargs: 0)
    statements: list[str] = []

    def capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        normalized = " ".join(statement.strip().upper().split())
        if normalized.startswith("INSERT INTO "):
            statements.append(normalized.split()[2].strip('"'))

    with SessionLocal() as db:
        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", capture_sql)
        try:
            job = job_engine.enqueue(db, run_id, "ORDER_PROBE")
            job_id = job.id
        finally:
            event.remove(bind, "before_cursor_execute", capture_sql)
        assert "JOB" in statements and "JOB_DISPATCH" in statements
        assert statements.index("JOB") < statements.index("JOB_DISPATCH")
        job_engine.cancel(db, job_id)
