"""인증 우회·권한·CSRF·세션 폐기·감사 주체의 회귀 검증."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from auth import COOKIE_NAME, hash_password, token_hash, verify_password
from database import SessionLocal
from main import app
from models import AppUser, AuditEvent, AuthSession, LoginThrottle, utcnow

PASSWORD = "test-only-password-12345"


@pytest.fixture
def auth_client():
    with TestClient(app) as client:
        with SessionLocal() as db:
            db.query(LoginThrottle).delete()
            admin = AppUser(username="admin-" + uuid4().hex[:8], password_hash=hash_password(PASSWORD), role="admin")
            researcher = AppUser(username="researcher-" + uuid4().hex[:8], password_hash=hash_password(PASSWORD), role="researcher")
            db.add_all([admin, researcher])
            db.commit()
            names = {"admin": admin.username, "researcher": researcher.username}
        yield client, names
        with SessionLocal() as db:
            db.query(LoginThrottle).delete()
            db.commit()


def sign_in(client, name):
    result = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert result.status_code == 200, result.text
    client.headers["X-CSRF-Token"] = result.json()["csrf_token"]
    return result


def test_password_hash_is_salted_and_not_reversible():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert verify_password(PASSWORD, first)
    assert not verify_password("incorrect", first)
    assert not verify_password(PASSWORD, "invalid-format")
    with pytest.raises(ValueError):
        hash_password("short")


def test_protected_routes_and_session_cookie(auth_client):
    client, names = auth_client
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/projects").status_code == 401
    assert client.get("/docs").status_code == 401
    result = sign_in(client, names["admin"])
    assert "HttpOnly" in result.headers["set-cookie"]
    assert "SameSite=lax" in result.headers["set-cookie"]
    assert result.headers["Cache-Control"] == "no-store"
    assert client.get("/api/auth/me").json()["user"]["username"] == names["admin"]
    assert client.get("/api/projects").status_code == 200
    with SessionLocal() as db:
        assert db.get(AuthSession, token_hash(client.cookies[COOKIE_NAME])) is not None
        assert db.get(AuthSession, client.cookies[COOKIE_NAME]) is None


def test_csrf_origin_and_logout_revocation(auth_client):
    client, names = auth_client
    sign_in(client, names["admin"])
    raw_token = client.cookies[COOKIE_NAME]
    assert client.post("/api/auth/logout", headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.post("/api/auth/logout", headers={"Origin": "https://untrusted.invalid"}).status_code == 403
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    with TestClient(app) as replay:
        replay.cookies.set(COOKIE_NAME, raw_token)
        assert replay.get("/api/projects").status_code == 401


def test_researcher_cannot_manage_accounts_profiles_or_audit(auth_client):
    client, names = auth_client
    sign_in(client, names["researcher"])
    assert client.get("/api/auth/users").status_code == 403
    assert client.get("/api/auth/audit-events").status_code == 403
    assert client.post("/api/auth/users", json={"username": "forbidden", "password": PASSWORD}).status_code == 403
    assert client.post("/api/antigen-profiles", json={}).status_code == 403
    assert client.post("/api/pathogen-profiles", json={}).status_code == 403
    assert client.get("/api/pathogen-profiles").status_code == 200


def test_admin_account_lifecycle_and_existing_session_revocation(auth_client):
    client, names = auth_client
    sign_in(client, names["admin"])
    create = client.post("/api/auth/users", json={"username": "created-" + uuid4().hex[:8], "password": PASSWORD})
    assert create.status_code == 201
    user = create.json()
    assert "password_hash" not in json.dumps(client.get("/api/auth/users").json())
    with TestClient(app) as researcher:
        sign_in(researcher, user["username"])
        assert researcher.get("/api/projects").status_code == 200
        assert client.patch(f"/api/auth/users/{user['id']}", json={"active": False}).status_code == 200
        assert researcher.get("/api/projects").status_code == 401
        assert researcher.post("/api/auth/login", json={"username": user["username"], "password": PASSWORD}).status_code == 401
    own_id = client.get("/api/auth/me").json()["user"]["id"]
    assert client.patch(f"/api/auth/users/{own_id}", json={"role": "researcher"}).status_code == 409


def test_expired_session_and_login_rotation(auth_client):
    client, names = auth_client
    sign_in(client, names["admin"])
    first = client.cookies[COOKIE_NAME]
    sign_in(client, names["admin"])
    second = client.cookies[COOKIE_NAME]
    assert first != second
    with SessionLocal() as db:
        assert db.get(AuthSession, token_hash(first)) is None
        session = db.get(AuthSession, token_hash(second))
        assert session is not None
        session.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert client.get("/api/projects").status_code == 401


def test_authenticated_actor_overrides_body_and_audit_is_private(auth_client):
    client, names = auth_client
    sign_in(client, names["admin"])
    profile = client.get("/api/pathogen-profiles").json()[0]
    create = client.post("/api/projects", json={"name": "PRIVATE_PROJECT", "pathogen_profile_id": profile["id"], "owner_name": "spoofed"})
    assert create.status_code in (200, 201)
    assert create.json()["owner_name"] == names["admin"]
    events = client.get("/api/auth/audit-events?limit=200").json()["items"]
    event = next(row for row in events if row["request_id"] == create.headers["X-Request-ID"])
    assert event["username"] == names["admin"] and event["route"] == "/api/projects"
    assert event["status_code"] in (200, 201)
    assert {"type": "project", "id": create.json()["id"]} in event["target_json"]["created"]
    serialized = json.dumps(events)
    assert PASSWORD not in serialized and "PRIVATE_PROJECT" not in serialized and "spoofed" not in serialized
    with SessionLocal() as db:
        assert db.query(AuditEvent).count() > 0


def test_failed_login_rate_limit_is_generic(auth_client):
    client, names = auth_client
    for _ in range(10):
        result = client.post("/api/auth/login", json={"username": names["admin"], "password": "wrong"})
        assert result.status_code == 401
    assert client.post("/api/auth/login", json={"username": names["admin"], "password": PASSWORD}).status_code == 429


def test_admin_cli_bootstrap_preserves_existing_users_and_omits_secrets(monkeypatch, capsys):
    from scripts.manage_users import main

    username = "cli-" + uuid4().hex[:8]
    monkeypatch.setattr("sys.argv", ["manage_users", "create-admin", username])
    monkeypatch.setenv("KAVAD_ADMIN_PASSWORD", PASSWORD)
    main()
    captured = capsys.readouterr()
    assert username in captured.out and PASSWORD not in captured.out + captured.err
    with SessionLocal() as db:
        user = db.query(AppUser).filter_by(username=username).one()
        assert user.role == "admin" and verify_password(PASSWORD, user.password_hash)
        previous = user.password_hash
    monkeypatch.setenv("KAVAD_ADMIN_PASSWORD", "a-different-password")
    with pytest.raises(SystemExit):
        main()
    with SessionLocal() as db:
        assert db.query(AppUser).filter_by(username=username).one().password_hash == previous


def test_status_polling_is_not_persisted_but_exports_and_denials_are(auth_client):
    client, names = auth_client
    sign_in(client, names["admin"])
    profile = client.get("/api/pathogen-profiles").json()[0]
    project = client.post("/api/projects", json={"name": "감사 범위 검증", "pathogen_profile_id": profile["id"]}).json()
    run_response = client.post(f"/api/projects/{project['id']}/runs", json={})
    assert run_response.status_code == 200, run_response.text
    run_id = run_response.json()["id"]
    with SessionLocal() as db:
        before = db.query(AuditEvent).count()
    for _ in range(3):
        assert client.get("/api/projects").status_code == 200
        assert client.get("/api/auth/me").status_code == 200
        assert client.get(f"/api/runs/{run_id}/jobs").status_code == 200
    with SessionLocal() as db:
        assert db.query(AuditEvent).count() == before
    # 빈 자료 내보내기로 파일 응답 감사를 확인한다. 외부 조회·분석을 실행하지 않는다.
    exported = client.get(f"/api/runs/{run_id}/sequences/export?format=csv")
    assert exported.status_code == 200
    with SessionLocal() as db:
        export_event = db.query(AuditEvent).filter_by(request_id=exported.headers["X-Request-ID"]).one()
        assert export_event.route == "/api/runs/{run_id}/sequences/export"
        assert str(export_event.target_json["run_id"]) == str(run_id)
    client.cookies.clear()
    denied = client.get(f"/api/projects/{project['id']}")
    assert denied.status_code == 401
    with SessionLocal() as db:
        denial = db.query(AuditEvent).filter_by(request_id=denied.headers["X-Request-ID"]).one()
        assert denial.route == "/api/projects/{project_id}" and denial.user_id is None
        assert str(denial.target_json["project_id"]) == str(project["id"])
