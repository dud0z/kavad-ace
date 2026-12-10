"""제출·재시도·생존 지연의 순차 계약. SQLite 결과는 PG 행 잠금 경합의 증거가 아니다."""
import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from database import SessionLocal, ensure_schema
from job_engine import ACTIVE_STATUSES, JobConflictError, job_engine
from main import _monitor_stale_jobs, app
from models import AnalysisRun, Job, JobLog, PathogenProfile, Project, utcnow
from routers.profiles import seed_profiles
from tasks import execute_job


@pytest.fixture
def submission_runs():
    ensure_schema()
    with SessionLocal() as db:
        seed_profiles(db)
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name="중복 제출 검증-" + uuid4().hex, pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        runs = [AnalysisRun(project_id=project.id, profile_snapshot_json={
            "collection_rules": {"organism": "Gallus gallus"},
        }, parameters_json={}) for _ in range(2)]
        db.add_all(runs)
        db.commit()
        return [run.id for run in runs]


@pytest.fixture
def deliveries(monkeypatch):
    sent = []
    monkeypatch.setattr(execute_job, "apply_async", lambda *args, **kwargs: sent.append((args, kwargs)))
    return sent


def saved_job(run_id, status, *, job_type="NCBI_COLLECT", heartbeat=None):
    job_id = "SUBMISSION-" + uuid4().hex
    now = utcnow()
    with SessionLocal() as db:
        db.add(Job(id=job_id, run_id=run_id, job_type=job_type, status=status, progress=37,
                   queued_at=now, started_at=now, heartbeat_at=heartbeat,
                   ended_at=now if status in ("SUCCEEDED", "FAILED", "CANCELLED") else None,
                   error_class="ORIGINAL_FAILURE" if status == "FAILED" else None,
                   params_json={"original": True}, result_json={"preserved": True}, logs="기존 작업 로그\n"))
        db.commit()
    return job_id


@pytest.mark.parametrize("status", ACTIVE_STATUSES)
def test_active_same_run_type_rejects_without_new_job_or_delivery(submission_runs, deliveries, status):
    run_id = submission_runs[0]
    original_id = saved_job(run_id, status)
    with SessionLocal() as db:
        run = db.get(AnalysisRun, run_id)
        assert run is not None
        run.parameters_json = {"rejected_request": True}
        with pytest.raises(JobConflictError) as error:
            job_engine.enqueue(db, run_id, "NCBI_COLLECT", {"replacement": True})
        assert error.value.active_job_id == original_id
        assert not db.in_transaction()
    with SessionLocal() as db:
        original = db.get(Job, original_id)
        assert original is not None
        assert original.status == status and original.progress == 37 and original.ended_at is None
        assert original.params_json == {"original": True} and original.result_json == {"preserved": True}
        assert original.logs == "기존 작업 로그\n"
        assert db.query(Job).filter_by(run_id=run_id).count() == 1
        saved_run = db.get(AnalysisRun, run_id)
        assert saved_run is not None and saved_run.parameters_json == {}
    assert deliveries == []


def test_different_type_and_run_are_not_blocked(submission_runs, deliveries):
    first, second = submission_runs
    saved_job(first, "CANCEL_REQUESTED")
    with SessionLocal() as db:
        different_type = job_engine.enqueue(db, first, "RCSB_SEARCH")
        assert different_type.status == "QUEUED" and different_type.job_type == "RCSB_SEARCH"
        different_run = job_engine.enqueue(db, second, "NCBI_COLLECT")
        assert different_run.status == "QUEUED" and different_run.run_id == second
    assert len(deliveries) == 2


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "CANCELLED"])
def test_terminal_job_allows_new_submission(submission_runs, deliveries, status):
    run_id = submission_runs[0]
    original_id = saved_job(run_id, status)
    with SessionLocal() as db:
        new = job_engine.enqueue(db, run_id, "NCBI_COLLECT")
        assert new.id != original_id and new.status == "QUEUED"
        original = db.get(Job, original_id)
        assert original is not None and original.status == status
    assert len(deliveries) == 1


def test_trigger_conflict_uses_409_and_only_target_run_job_id(client, submission_runs, deliveries):
    first, second = submission_runs
    hidden_other_run_id = saved_job(second, "RUNNING")
    original_id = saved_job(first, "CANCEL_REQUESTED")
    response = client.post(f"/api/runs/{first}/ncbi-collect", json={"query_override": "public metadata"})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "JOB_ALREADY_ACTIVE"
    assert response.json()["active_job_id"] == original_id
    assert hidden_other_run_id not in response.text
    assert response.headers["Cache-Control"] == "no-store"
    with SessionLocal() as db:
        saved_run = db.get(AnalysisRun, first)
        original = db.get(Job, original_id)
        assert saved_run is not None and saved_run.parameters_json == {}
        assert original is not None and original.status == "CANCEL_REQUESTED"
    assert deliveries == []


@pytest.mark.parametrize("prefix", ["/api/jobs", "/api/admin/jobs"])
def test_user_and_admin_retry_cannot_bypass_active_submission(client, submission_runs, deliveries, prefix):
    run_id = submission_runs[0]
    failed_id = saved_job(run_id, "FAILED")
    active_id = saved_job(run_id, "CANCEL_REQUESTED")
    response = client.post(f"{prefix}/{failed_id}/retry")
    assert response.status_code == 409, response.text
    assert response.json()["active_job_id"] == active_id
    with SessionLocal() as db:
        original = db.get(Job, failed_id)
        assert original is not None and original.status == "FAILED" and original.error_class == "ORIGINAL_FAILURE"
        assert db.query(Job).filter_by(run_id=run_id).count() == 2
    assert deliveries == []


def test_repeated_retry_only_creates_one_new_job(client, submission_runs, deliveries):
    failed_id = saved_job(submission_runs[0], "FAILED")
    first = client.post(f"/api/jobs/{failed_id}/retry")
    assert first.status_code == 200, first.text
    second = client.post(f"/api/jobs/{failed_id}/retry")
    assert second.status_code == 409
    assert second.json()["active_job_id"] == first.json()["job_id"]
    assert len(deliveries) == 1


def test_engine_retry_preserves_original_and_obeys_same_guard(submission_runs, deliveries):
    failed_id = saved_job(submission_runs[0], "FAILED")
    with SessionLocal() as db:
        retried = job_engine.retry(db, failed_id)
        new_id = retried.id
        assert retried.retry_of == failed_id and retried.params_json == {"original": True}
        with pytest.raises(JobConflictError) as error:
            job_engine.retry(db, failed_id)
        assert error.value.active_job_id == new_id
    with SessionLocal() as db:
        original = db.get(Job, failed_id)
        current = db.get(Job, new_id)
        assert original is not None and original.status == "FAILED"
        assert current is not None and current.status == "QUEUED"
    assert len(deliveries) == 1


def test_uncertain_queue_delivery_stays_queued_for_automatic_retry(submission_runs, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ConnectionError("검증용 브로커 연결 실패")

    monkeypatch.setattr(execute_job, "apply_async", unavailable)
    with SessionLocal() as db:
        job = job_engine.enqueue(db, submission_runs[0], "NCBI_COLLECT")
        from models import JobDispatch
        entry = db.get(JobDispatch, job.id)
        assert job.status == "QUEUED" and job.ended_at is None
        assert entry is not None and entry.last_error_code == "QUEUE_UNAVAILABLE" and entry.sent_at is None


def test_unauthenticated_retry_does_not_disclose_conflict(client, submission_runs, deliveries):
    failed_id = saved_job(submission_runs[0], "FAILED")
    active_id = saved_job(submission_runs[0], "RUNNING")
    with TestClient(app) as visitor:
        response = visitor.post(f"/api/jobs/{failed_id}/retry")
    assert response.status_code == 401
    assert active_id not in response.text and "active_job_id" not in response.json()
    assert deliveries == []


@pytest.mark.parametrize("status", ["RUNNING", "CANCEL_REQUESTED"])
def test_stale_warning_preserves_active_job_and_is_not_duplicated(submission_runs, deliveries, status):
    old = utcnow() - timedelta(hours=1)
    job_id = saved_job(submission_runs[0], status, heartbeat=old)
    job_engine.recover_stale_jobs()
    job_engine.recover_stale_jobs()
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.status == status and job.ended_at is None and job.error_class is None
        assert job.heartbeat_at == old and job.progress == 37
        assert db.query(JobLog).filter(JobLog.job_id == job_id, JobLog.message.contains("[EXECUTION_CHECK_REQUIRED]")).count() == 1
        with pytest.raises(JobConflictError):
            job_engine.enqueue(db, job.run_id, job.job_type)
    assert deliveries == []


def test_api_restart_only_warns_about_stale_execution(client, submission_runs):
    job_id = saved_job(submission_runs[0], "RUNNING", heartbeat=utcnow() - timedelta(hours=1))
    with TestClient(app) as restarted:
        assert restarted.get("/api/health").status_code == 200
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None and job.status == "RUNNING" and job.ended_at is None
        assert "EXECUTION_CHECK_REQUIRED" in job.logs


def test_periodic_monitor_retries_after_error_and_can_be_cancelled(monkeypatch):
    from config import settings

    async def scenario():
        calls = []
        completed = asyncio.Event()
        loop = asyncio.get_running_loop()

        def inspect():
            calls.append(True)
            if len(calls) == 1:
                raise ConnectionError("검증용 DB 지연")
            loop.call_soon_threadsafe(completed.set)
            return 0

        monkeypatch.setattr(settings, "JOB_RECOVERY_INTERVAL_SECONDS", 0.01)
        monkeypatch.setattr(job_engine, "recover_stale_jobs", inspect)
        monitor = asyncio.create_task(_monitor_stale_jobs())
        try:
            await asyncio.wait_for(completed.wait(), timeout=3)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        assert len(calls) >= 2 and monitor.cancelled()

    asyncio.run(scenario())
