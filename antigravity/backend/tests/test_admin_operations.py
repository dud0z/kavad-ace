"""일반 운영 메타데이터·권한·검색 경계·상태 확인 회귀 검증."""
from concurrent.futures import Future
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from database import SessionLocal
from main import app
from models import AnalysisRun, AppUser, AuditEvent, Job, JobExecution, JobLog, PathogenProfile, Project, utcnow
from services import admin_monitoring as monitor


@pytest.fixture
def records(client):
    prefix = "admin-test-" + uuid4().hex[:8]
    now = utcnow()
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name=prefix + " 100%", owner_name=prefix, pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={})
        db.add(run)
        db.flush()
        jobs = [Job(id=prefix + suffix, run_id=run.id, job_type="DATA_IMPORT", status=status,
                    queued_at=now - timedelta(minutes=40), started_at=now - timedelta(minutes=35),
                    heartbeat_at=heartbeat, ended_at=ended, params_json={"private": "omitted"}, result_json={"private": "omitted"})
                for suffix, status, heartbeat, ended in [
                    ("-queued", "QUEUED", None, None), ("-running", "RUNNING", now, None),
                    ("-stale", "RUNNING", now - timedelta(hours=1), None), ("-failed", "FAILED", None, now),
                    ("-old-failure", "FAILED", None, now - timedelta(days=2))]]
        db.add_all(jobs)
        db.commit()
    return prefix


def test_admin_authorization_before_probe(client, records, monkeypatch):
    def forbidden_probe():
        pytest.fail("권한이 없는 요청에서 상태를 확인하면 안 됩니다.")
    monkeypatch.setattr("routers.admin.system_status", forbidden_probe)
    password = "admin-operations-test-only-password"
    username = uuid4().hex
    with SessionLocal() as db:
        db.add(AppUser(username=username, password_hash=hash_password(password), role="researcher"))
        db.commit()
    with TestClient(app) as visitor:
        assert visitor.get("/api/admin/system").status_code == 401
        login = visitor.post("/api/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200
        visitor.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        for path in ["overview", "system", "jobs", "jobs/" + records + "-queued"]:
            assert visitor.get("/api/admin/" + path).status_code == 403
        for action in ["cancel", "retry"]:
            assert visitor.post(f"/api/admin/jobs/{records}-queued/{action}").status_code == 403
        assert visitor.get("/api/auth/audit-events?username=test").status_code == 403


def test_job_search_literal_pagination_and_metadata(client, records):
    result = client.get("/api/admin/jobs", params={"q": records, "owner": records, "limit": 2}).json()
    assert result["total"] == 5 and len(result["items"]) == 2
    second = client.get("/api/admin/jobs", params={"q": records, "offset": 2, "limit": 2}).json()
    assert not {row["id"] for row in result["items"]} & {row["id"] for row in second["items"]}
    for row in result["items"]:
        assert row["owner_name"] == records and row["queued_at"].endswith("Z")
        assert "params_json" not in row and "result_json" not in row
    literal = client.get("/api/admin/jobs", params={"q": "%", "owner": records}).json()
    assert literal["total"] == 5
    assert client.get("/api/admin/jobs", params={"q": records + "%"}).json()["total"] == 0


@pytest.mark.parametrize("attention,suffixes", [
    ("active", {"-running", "-stale"}), ("long_queued", {"-queued"}),
    ("stale_running", {"-stale"}), ("failed_24h", {"-failed"}),
])
def test_attention_matches_overview_semantics(client, records, attention, suffixes):
    result = client.get("/api/admin/jobs", params={"q": records, "attention": attention}).json()
    assert {row["id"] for row in result["items"]} == {records + suffix for suffix in suffixes}
    overview = client.get("/api/admin/overview").json()
    assert overview["long_queued"] >= 1 and overview["stale_running"] >= 1 and overview["failed_24h"] >= 1


def test_unverified_executions_are_counted_and_filterable(client, records):
    before = client.get("/api/admin/overview").json()["unverified_executions"]
    assert client.get("/api/admin/jobs", params={"q": records, "attention": "unverified"}).json()["total"] == 0
    with SessionLocal() as db:
        db.add(JobExecution(job_id=records + "-failed", attempt_token=uuid4().hex, state="UNVERIFIED",
                            worker_instance="ui-test", stop_reason="PROCESS_EXIT_UNVERIFIED"))
        db.add(JobExecution(job_id=records + "-running", attempt_token=uuid4().hex, state="RUNNING", worker_instance="ui-test"))
        db.commit()
    assert client.get("/api/admin/overview").json()["unverified_executions"] == before + 1
    result = client.get("/api/admin/jobs", params={"q": records, "attention": "unverified"}).json()
    assert [row["id"] for row in result["items"]] == [records + "-failed"]


def test_detail_log_bound_and_cancel_audit(client, records):
    job_id = records + "-queued"
    with SessionLocal() as db:
        db.add_all([JobLog(job_id=job_id, message=f"{n:03}:" + "x" * 500) for n in range(205)])
        db.commit()
    detail = client.get(f"/api/admin/jobs/{job_id}").json()
    assert 0 < len(detail["logs"]) <= 50000 and "204:" in detail["logs"] and "000:" not in detail["logs"]
    assert "params_json" not in detail
    csrf = client.headers.pop("X-CSRF-Token")
    try:
        assert client.post(f"/api/admin/jobs/{job_id}/cancel").status_code == 403
    finally:
        client.headers["X-CSRF-Token"] = csrf
    assert client.post(f"/api/admin/jobs/{job_id}/cancel").status_code == 200
    with SessionLocal() as db:
        saved = db.get(Job, job_id)
        assert saved is not None and saved.status == "CANCELLED"
        event = db.query(AuditEvent).filter_by(route="/api/admin/jobs/{job_id}/cancel", status_code=200).order_by(AuditEvent.id.desc()).first()
        assert event is not None and event.target_json["job_id"] == job_id
    assert client.post(f"/api/admin/jobs/{records}-running/retry").status_code == 400


def test_audit_search_korean_day_inclusive_exclusive_and_literals(client):
    username = "audit-" + uuid4().hex[:8]
    begin = datetime(2026, 10, 18, 15)
    with SessionLocal() as db:
        for index, moment in enumerate([begin - timedelta(microseconds=1), begin, begin + timedelta(hours=23), begin + timedelta(days=1)]):
            db.add(AuditEvent(username=username, method="POST", route="/api/test/100%", request_id=f"{username}-{index}", status_code=403 if index == 2 else 200, created_at=moment))
        db.commit()
    filters = {"username": username, "since": "2026-10-19T00:00:00+09:00", "until": "2026-10-20T00:00:00+09:00", "route": "%", "method": "POST"}
    result = client.get("/api/auth/audit-events", params=filters).json()
    assert result["total"] == 2
    assert client.get("/api/auth/audit-events", params={**filters, "outcome": "error"}).json()["total"] == 1
    assert client.get("/api/auth/audit-events", params={**filters, "request_id": f"{username}-1"}).json()["total"] == 1
    for endpoint in ["/api/auth/audit-events", "/api/admin/jobs"]:
        assert client.get(endpoint, params={"since": "2026-10-19T00:00:00"}).status_code == 422
        assert client.get(endpoint, params={"since": filters["until"], "until": filters["since"]}).status_code == 422
        assert client.get(endpoint, params={"limit": 101 if endpoint.endswith("jobs") else 201}).status_code == 422


def test_system_component_failures_cache_and_bounded_pending(monkeypatch):
    pending: Future[dict[str, str]] = Future()
    calls = []
    class Executor:
        def submit(self, probe):
            calls.append(probe.__name__)
            if probe is monitor.probe_database:
                return pending
            future: Future[dict[str, str]] = Future()
            if probe is monitor.probe_broker:
                future.set_exception(RuntimeError("redis://secret@private-host"))
            else:
                future.set_result({"state": "unknown", "message": "응답한 워커 없음"})
            return future
    monkeypatch.setattr(monitor, "_executor", Executor())
    monkeypatch.setattr(monitor, "_pending", {})
    monkeypatch.setattr(monitor, "_cached", None)
    monkeypatch.setattr(monitor, "_expires", 0)
    monkeypatch.setattr(monitor, "wait", lambda *args, **kwargs: None)
    first = monitor.system_status()
    assert [row["state"] for row in first["components"]] == ["healthy", "unknown", "unavailable", "unknown"]
    assert "secret" not in str(first)
    assert monitor.system_status() is first and len(calls) == 3
    monkeypatch.setattr(monitor, "_expires", 0)
    monitor.system_status()
    assert calls.count("probe_database") == 1
    pending.cancel()


def test_admin_retry_preserves_source_and_records_new_job(client, records, monkeypatch):
    from job_engine import ACTIVE_STATUSES, job_engine
    from tasks import execute_job
    async def no_operation(_context):
        pass
    monkeypatch.setitem(job_engine._handlers, "DATA_IMPORT", no_operation)
    calls = []
    monkeypatch.setattr(execute_job, "apply_async", lambda **kwargs: calls.append(kwargs))
    blocked = client.post(f"/api/admin/jobs/{records}-failed/retry")
    assert blocked.status_code == 409 and calls == []
    # 이 시험이 만든 합성 활성 작업이 종료된 뒤에만 원본의 재시도를 허용한다.
    with SessionLocal() as db:
        original = db.get(Job, records + "-failed")
        assert original is not None
        for pending in db.query(Job).filter(Job.run_id == original.run_id, Job.job_type == original.job_type,
                                            Job.status.in_(ACTIVE_STATUSES)):
            pending.status = "CANCELLED"
            pending.ended_at = utcnow()
        db.commit()
    response = client.post(f"/api/admin/jobs/{records}-failed/retry")
    assert response.status_code == 200
    new_id = response.json()["job_id"]
    assert new_id != records + "-failed" and calls == [{"args": [new_id], "task_id": new_id}]
    with SessionLocal() as db:
        source, created = db.get(Job, records + "-failed"), db.get(Job, new_id)
        assert source is not None and created is not None
        assert source.status == "FAILED" and created.retry_of == source.id
        assert created.params_json == source.params_json and created.run_id == source.run_id
        event = db.query(AuditEvent).filter_by(route="/api/admin/jobs/{job_id}/retry", status_code=200).order_by(AuditEvent.id.desc()).first()
        assert event is not None and event.target_json["job_id"] == source.id
        assert {"type": "job", "id": new_id} in event.target_json["created"]


def test_system_probes_database_and_summarizes_workers_without_hostnames(client, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(monitor, "_cached", None)
    monkeypatch.setattr(monitor, "_expires", 0)
    monkeypatch.setattr(monitor, "_pending", {})
    monkeypatch.setattr(monitor.celery_app.control, "inspect", lambda **kwargs: SimpleNamespace(
        ping=lambda: {"private-worker-host": {"ok": "pong"}, "other": {"error": "busy"}}))
    response = client.get("/api/admin/system")
    assert response.status_code == 200
    result = response.json()
    components = {row["key"]: row for row in result["components"]}
    assert components["database"]["state"] == "healthy"
    assert components["broker"]["state"] == "unknown"
    assert components["workers"]["state"] == "healthy" and components["workers"]["worker_count"] == 1
    assert "private-worker-host" not in str(result)
