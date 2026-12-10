"""가입 승인·계정 수정 요청·접속 세션 관리의 일반 소프트웨어 회귀 검증."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from auth import COOKIE_NAME, hash_password, token_hash, verify_password
from database import SessionLocal
from main import app
from models import AccountRequest, AppUser, AuthSession, LoginThrottle, SessionPresence, utcnow

PASSWORD = "account-request-test-password"
NEW_PASSWORD = "a-new-account-request-password"


@pytest.fixture
def account_clients():
    with TestClient(app) as admin, TestClient(app) as public:
        admin_name, user_name = "admin-" + uuid4().hex[:10], "user-" + uuid4().hex[:10]
        with SessionLocal() as db:
            db.query(LoginThrottle).delete()
            db.add_all([AppUser(username=admin_name, password_hash=hash_password(PASSWORD), role="admin"),
                        AppUser(username=user_name, password_hash=hash_password(PASSWORD), role="researcher")])
            db.commit()
        login = admin.post("/api/auth/login", json={"username": admin_name, "password": PASSWORD})
        assert login.status_code == 200
        admin.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        yield admin, public, user_name
        with SessionLocal() as db:
            db.query(LoginThrottle).delete()
            db.commit()


def login(client, username, password=PASSWORD):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    if response.status_code == 200:
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return response


def latest_request(admin, *, username, kind):
    response = admin.get(f"/api/auth/account-requests?kind={kind}&status=pending&limit=200")
    assert response.status_code == 200
    return next(row for row in response.json()["items"] if row["username"] == username)


def test_signup_pending_approve_and_duplicate_requests(account_clients):
    admin, public, _ = account_clients
    username = "signup-" + uuid4().hex[:10]
    submitted = public.post("/api/auth/register", json={"username": username, "password": PASSWORD})
    assert submitted.status_code == 202
    duplicate = public.post("/api/auth/register", json={"username": username, "password": PASSWORD})
    assert duplicate.json() == submitted.json()
    assert login(public, username).status_code == 401
    row = latest_request(admin, username=username, kind="signup")
    assert row["status"] == "pending" and not row["requires_identity_verification"]
    assert "password" not in json.dumps(row)
    with SessionLocal() as db:
        assert db.query(AppUser).filter_by(username=username).first() is None
        assert db.query(AccountRequest).filter_by(username=username, kind="signup").count() == 1
        saved = db.get(AccountRequest, row["id"])
        assert saved is not None and saved.password_hash is not None
        assert verify_password(PASSWORD, saved.password_hash)
    approved = admin.post(f"/api/auth/account-requests/{row['id']}/approve", json={})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert login(public, username).status_code == 200
    assert public.get("/api/auth/me").json()["user"]["role"] == "researcher"
    with SessionLocal() as db:
        saved = db.get(AccountRequest, row["id"])
        assert saved is not None and saved.password_hash is None
    assert admin.post(f"/api/auth/account-requests/{row['id']}/approve", json={}).status_code == 409


def test_signup_rejection_does_not_create_account(account_clients):
    admin, public, _ = account_clients
    username = "reject-" + uuid4().hex[:10]
    assert public.post("/api/auth/register", json={"username": username, "password": PASSWORD}).status_code == 202
    row = latest_request(admin, username=username, kind="signup")
    rejected = admin.post(f"/api/auth/account-requests/{row['id']}/reject", json={"note": "신청자 확인 필요"})
    assert rejected.status_code == 200
    assert rejected.json()["admin_note"] == "신청자 확인 필요"
    assert rejected.json()["processed_at"] and rejected.json()["processed_by_user_id"]
    with SessionLocal() as db:
        saved = db.get(AccountRequest, row["id"])
        assert saved is not None and saved.password_hash is None
        assert db.query(AppUser).filter_by(username=username).first() is None


def test_public_password_reset_hides_existence_and_requires_identity_confirmation(account_clients):
    admin, public, username = account_clients
    known = public.post("/api/auth/account-requests", json={"username": username, "kind": "password_reset", "new_password": NEW_PASSWORD})
    unknown = public.post("/api/auth/account-requests", json={"username": "missing-" + uuid4().hex[:10], "kind": "password_reset", "new_password": NEW_PASSWORD})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    row = latest_request(admin, username=username, kind="password_reset")
    assert row["requires_identity_verification"]
    assert admin.post(f"/api/auth/account-requests/{row['id']}/approve", json={}).status_code == 409
    assert login(public, username, NEW_PASSWORD).status_code == 401
    assert login(public, username).status_code == 200
    previous_token = public.cookies[COOKIE_NAME]
    approved = admin.post(f"/api/auth/account-requests/{row['id']}/approve", json={"verification_confirmed": True, "note": "별도 경로로 신청자 확인"})
    assert approved.status_code == 200 and approved.json()["verification_confirmed"]
    assert public.get("/api/auth/me").status_code == 401
    assert login(public, username).status_code == 401
    assert login(public, username, NEW_PASSWORD).status_code == 200
    with SessionLocal() as db:
        assert db.get(AuthSession, token_hash(previous_token)) is None
        saved = db.get(AccountRequest, row["id"])
        assert saved is not None and saved.password_hash is None


def test_authenticated_username_change_is_limited_to_self_and_revokes_session(account_clients):
    admin, public, username = account_clients
    assert login(public, username).status_code == 200
    assert public.post("/api/auth/account-requests", json={"username": "another-user", "kind": "username_change", "requested_username": "changed-user"}).status_code == 403
    new_name = "changed-" + uuid4().hex[:10]
    assert public.post("/api/auth/account-requests", json={"kind": "username_change", "requested_username": new_name}).status_code == 202
    row = latest_request(admin, username=username, kind="username_change")
    assert row["requested_by_user_id"] and not row["requires_identity_verification"]
    assert admin.post(f"/api/auth/account-requests/{row['id']}/approve", json={}).status_code == 200
    assert public.get("/api/auth/me").status_code == 401
    assert login(public, username).status_code == 401
    assert login(public, new_name).status_code == 200


def test_session_presence_is_token_free_rate_limited_and_revocable(account_clients):
    admin, public, username = account_clients
    assert login(public, username).status_code == 200
    original_token = public.cookies[COOKIE_NAME]
    response = admin.get("/api/auth/sessions")
    assert response.status_code == 200
    serialized = json.dumps(response.json())
    assert "token_hash" not in serialized and original_token not in serialized
    row = next(item for item in response.json() if item["username"] == username)
    assert not row["is_current"] and row["last_seen_at"]
    with SessionLocal() as db:
        presence = db.get(SessionPresence, row["id"])
        assert presence is not None
        presence.last_seen_at = utcnow() - timedelta(minutes=2)
        db.commit()
    assert public.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        presence = db.get(SessionPresence, row["id"])
        assert presence is not None
        last_seen = presence.last_seen_at
        assert last_seen > utcnow() - timedelta(seconds=10)
    assert public.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        presence = db.get(SessionPresence, row["id"])
        assert presence is not None and presence.last_seen_at == last_seen
    assert public.get("/api/auth/sessions").status_code == 403
    assert admin.delete(f"/api/auth/sessions/{row['id']}").status_code == 204
    assert public.get("/api/auth/me").status_code == 401
    with SessionLocal() as db:
        assert db.get(SessionPresence, row["id"]) is None


def test_public_requests_keep_origin_csrf_and_admin_boundaries(account_clients):
    admin, public, username = account_clients
    assert public.get("/api/auth/account-requests").status_code == 401
    assert public.post("/api/auth/register", json={"username": "origin-rejected", "password": PASSWORD}, headers={"Origin": "https://invalid.example"}).status_code == 403
    assert login(public, username).status_code == 200
    assert public.post("/api/auth/account-requests", json={"kind": "password_reset", "new_password": NEW_PASSWORD}, headers={"X-CSRF-Token": ""}).status_code == 403
    assert public.post("/api/auth/account-requests", json={"kind": "password_reset", "new_password": NEW_PASSWORD}).status_code == 202
    row = latest_request(admin, username=username, kind="password_reset")
    assert public.post(f"/api/auth/account-requests/{row['id']}/approve", json={}).status_code == 403


def test_public_request_limit_and_stale_request_cleanup(account_clients):
    admin, public, username = account_clients
    payload = {"username": username, "kind": "password_reset", "new_password": NEW_PASSWORD}
    for _ in range(10):
        assert public.post("/api/auth/account-requests", json=payload).status_code == 202
    assert public.post("/api/auth/account-requests", json=payload).status_code == 429
    pending = admin.get("/api/auth/account-requests?kind=password_reset&status=pending&limit=200").json()["items"]
    own = [row for row in pending if row["username"] == username]
    assert len(own) == 10
    approved = own[0]
    assert admin.post(f"/api/auth/account-requests/{approved['id']}/approve", json={"verification_confirmed": True}).status_code == 200
    with SessionLocal() as db:
        previous = db.query(AccountRequest).filter(AccountRequest.username == username,
                                                   AccountRequest.id != approved["id"]).all()
        assert len(previous) == 9
        assert all(row.status == "rejected" and row.password_hash is None for row in previous)
