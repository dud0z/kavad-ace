"""접속 수집·프록시 신뢰·개인정보 제외·관리자 연결 회귀 검증."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from config import settings
from database import SessionLocal
from main import app
from models import AccessEvent, AppUser, AuditEvent, LoginThrottle, utcnow
from services.access_security import client_context

PASSWORD = "security-test-only-password"


@pytest.fixture
def secured_client():
    username = "security-" + uuid4().hex[:8]
    with TestClient(app, client=("192.0.2.10", 50000)) as client:
        with SessionLocal() as db:
            db.query(LoginThrottle).delete()
            db.add(AppUser(username=username, password_hash=hash_password(PASSWORD), role="admin"))
            db.commit()
        yield client, username


def sign_in(client, username):
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD}, headers={"User-Agent": "Security-Test/1"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return response


def test_login_failure_and_read_access_correlate_without_secrets(secured_client):
    client, username = secured_client
    failed = client.post("/api/auth/login?query=PRIVATE_QUERY", json={"username": username, "password": "PRIVATE_PASSWORD"})
    assert failed.status_code == 401
    login = sign_in(client, username)
    read = client.get("/api/projects?query=PRIVATE_QUERY", headers={"X-Forwarded-For": "203.0.113.9", "User-Agent": "Read-Test/2"})
    assert read.status_code == 200
    with SessionLocal() as db:
        failure = db.query(AccessEvent).filter_by(request_id=failed.headers["X-Request-ID"]).one()
        assert failure.username is None and failure.attempted_username == username
        assert failure.event_type == "login_failure"
        event = db.query(AccessEvent).filter_by(request_id=read.headers["X-Request-ID"]).one()
        logged_in = db.query(AccessEvent).filter_by(request_id=login.headers["X-Request-ID"]).one()
        assert event.username == username and event.client_ip == "192.0.2.10" and event.ip_source == "peer"
        assert event.user_agent == "Read-Test/2" and event.route == "/api/projects"
        assert event.session_ref is not None and event.session_ref == logged_in.session_ref and len(event.session_ref) == 32
        serialized = str(event.__dict__) + str(failure.__dict__)
        assert "PRIVATE_QUERY" not in serialized and "PRIVATE_PASSWORD" not in serialized
        assert client.cookies.get("kavad_session") not in serialized
    sessions = client.get("/api/auth/sessions").json()
    own = next(row for row in sessions if row["is_current"])
    assert own["login_ip"] == "192.0.2.10" and own["user_agent"] == "Security-Test/1"
    assert own["session_ref"] == event.session_ref and "token_hash" not in own
    audit = client.get("/api/auth/audit-events", params={"request_id": login.headers["X-Request-ID"]}).json()["items"][0]
    assert audit["access_context"]["session_ref"] == event.session_ref


@pytest.mark.parametrize("forwarded,expected,source", [
    ("203.0.113.8, 10.0.0.3", "203.0.113.8", "forwarded"),
    ("198.51.100.99, 192.0.2.30", "192.0.2.30", "forwarded"),
    ("invalid, 203.0.113.8", "10.0.0.2", "peer"),
])
def test_forwarded_ip_stops_at_first_untrusted_hop(monkeypatch, forwarded, expected, source):
    monkeypatch.setattr(settings, "SECURITY_TRUSTED_PROXY_CIDRS", ["10.0.0.0/24"])
    scope = {"type": "http", "client": ("10.0.0.2", 1000), "headers": [(b"x-forwarded-for", forwarded.encode()), (b"user-agent", b"line\r\ninjection\x00" + b"x" * 500)]}
    context = client_context(scope)
    assert context["client_ip"] == expected and context["ip_source"] == source
    assert len(context["user_agent"]) == 256 and "\n" not in context["user_agent"] and "\x00" not in context["user_agent"]


def test_csrf_denials_and_admin_only_search(secured_client):
    client, username = secured_client
    assert client.get("/api/admin/security/overview").status_code == 401
    docs = client.get("/docs")
    assert docs.status_code == 401
    with SessionLocal() as db:
        denied_docs = db.query(AccessEvent).filter_by(request_id=docs.headers["X-Request-ID"]).one()
        assert denied_docs.route == "/docs" and denied_docs.event_type == "access_denied"
    sign_in(client, username)
    denied = client.post("/api/projects", json={}, headers={"X-CSRF-Token": "bad"})
    assert denied.status_code == 403
    result = client.get("/api/admin/security/access-events", params={"request_id": denied.headers["X-Request-ID"]}).json()
    assert result["total"] == 1 and result["items"][0]["event_type"] == "csrf_rejected"
    assert result["items"][0]["reason"] == "csrf_rejected"
    assert client.get("/api/admin/security/access-events", params={"client_ip": "bad"}).status_code == 422
    assert client.get("/api/admin/security/access-events", params={"since": "2026-10-19T00:00:00"}).status_code == 422
    with SessionLocal() as db:
        user = db.query(AppUser).filter_by(username=username).one()
        user.role = "researcher"
        db.commit()
    assert client.get("/api/admin/security/overview").status_code == 403
    assert client.get("/api/admin/security/access-events").status_code == 403


def test_expired_context_is_hidden_but_audit_evidence_is_preserved(secured_client):
    client, username = secured_client
    sign_in(client, username)
    request_id = uuid4().hex
    with SessionLocal() as db:
        db.add(AccessEvent(request_id=request_id, username=username, client_ip="192.0.2.10", ip_source="peer", method="GET", route="/api/test", status_code=200, duration_ms=1, event_type="request", created_at=utcnow() - timedelta(days=settings.ACCESS_RETENTION_DAYS + 1)))
        db.add(AuditEvent(request_id=request_id, username=username, method="GET", route="/api/test", status_code=200))
        db.commit()
    assert client.get("/api/admin/security/access-events", params={"request_id": request_id}).json()["total"] == 0
    audit = client.get("/api/auth/audit-events", params={"request_id": request_id}).json()["items"]
    assert len(audit) == 1 and audit[0]["access_context"] is None
    overview = client.get("/api/admin/security/overview").json()
    assert overview["expired_pending"] >= 1 and overview["retention_days"] == settings.ACCESS_RETENTION_DAYS
    assert "password" not in json.dumps(overview)


def test_login_problem_group_respects_time_window(secured_client):
    client, username = secured_client
    sign_in(client, username)
    now = utcnow()
    with SessionLocal() as db:
        for kind, created in (("login_failure", now), ("login_throttled", now), ("login_failure", now - timedelta(days=2))):
            db.add(AccessEvent(request_id=uuid4().hex, attempted_username=username, client_ip="192.0.2.99", ip_source="peer", method="POST", route="/api/auth/login", status_code=429 if kind == "login_throttled" else 401, duration_ms=1, event_type=kind, created_at=created))
        db.commit()
    result = client.get("/api/admin/security/access-events", params={"username": username, "client_ip": "192.0.2.99", "event_type": "login_problem", "since": (now - timedelta(days=1)).isoformat() + "Z"}).json()
    assert result["total"] == 2
    assert {row["event_type"] for row in result["items"]} == {"login_failure", "login_throttled"}
