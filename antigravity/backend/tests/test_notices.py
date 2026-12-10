"""공지의 빈 초기 상태·영속 저장·공개 범위·관리자 권한·감사 회귀 검증."""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from database import SessionLocal
from main import app
from models import AppUser, AuditEvent, LoginThrottle, Notice

PASSWORD = "notice-test-only-password"


@pytest.fixture
def notice_clients():
    with TestClient(app) as admin, TestClient(app) as researcher, TestClient(app) as public:
        with SessionLocal() as db:
            # conftest가 생성한 임시 DB에서 공지 데이터만 격리한다.
            db.query(Notice).delete()
            db.query(LoginThrottle).delete()
            users = [AppUser(username="notices-" + uuid4().hex[:12], password_hash=hash_password(PASSWORD), role=role)
                     for role in ("admin", "researcher")]
            db.add_all(users)
            db.commit()
            usernames = [user.username for user in users]
        for client, username in zip((admin, researcher), usernames, strict=True):
            login = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
            assert login.status_code == 200
            client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        yield admin, researcher, public


def create_notice(client, title="서비스 이용 안내", body="운영자가 직접 게시한 일반 안내입니다.", pinned=False):
    response = client.post("/api/notices", json={"title": title, "body": body, "pinned": pinned})
    assert response.status_code == 201, response.text
    return response


def test_empty_initial_public_list_has_exact_authentication_boundary(notice_clients):
    _, _, public = notice_clients
    response = public.get("/api/notices")
    assert response.status_code == 200
    assert response.json() == {"total": 0, "offset": 0, "limit": 20, "items": []}
    assert public.get("/api/notices/").status_code == 401
    assert public.get("/api/notices/1").status_code == 401
    assert public.head("/api/notices").status_code == 401
    assert public.post("/api/notices", json={"title": "권한 없음", "body": "등록 불가"}).status_code == 401
    assert public.get("/api/projects").status_code == 401


def test_notice_persists_as_plain_text_without_publishing_account_metadata(notice_clients):
    admin, _, public = notice_clients
    body = "첫 줄\n<strong>평문으로 표시할 내용</strong>"
    created = create_notice(admin, title="  직접 등록한 공지  ", body=body).json()
    assert set(created) == {"id", "title", "body", "pinned", "published_at", "updated_at"}
    assert created["title"] == "직접 등록한 공지" and created["body"] == body
    assert created["published_at"] == created["updated_at"]
    with TestClient(app) as another_visitor:
        assert another_visitor.get("/api/notices").json()["items"] == [created]
    admin_id = admin.get("/api/auth/me").json()["user"]["id"]
    with SessionLocal() as db:
        saved = db.get(Notice, created["id"])
        assert saved is not None and saved.body == body
        assert saved.created_by_user_id == saved.updated_by_user_id == admin_id
        assert saved.deleted_at is None
    assert "password" not in json.dumps(public.get("/api/notices").json())


def test_pinned_order_pagination_and_partial_update(notice_clients):
    admin, _, public = notice_clients
    pinned = create_notice(admin, title="먼저 게시한 고정 공지", pinned=True).json()
    middle = create_notice(admin, title="일반 공지 1").json()
    latest = create_notice(admin, title="일반 공지 2").json()
    assert [row["id"] for row in public.get("/api/notices").json()["items"]] == [pinned["id"], latest["id"], middle["id"]]
    page = public.get("/api/notices?offset=1&limit=2").json()
    assert page["total"] == 3 and page["offset"] == 1 and page["limit"] == 2
    assert [row["id"] for row in page["items"]] == [latest["id"], middle["id"]]
    updated = admin.patch(f"/api/notices/{middle['id']}", json={"title": "수정된 제목", "pinned": True})
    assert updated.status_code == 200
    assert updated.json()["body"] == middle["body"]
    assert updated.json()["published_at"] == middle["published_at"]
    assert updated.json()["updated_at"] >= middle["updated_at"]
    assert [row["id"] for row in public.get("/api/notices").json()["items"]] == [middle["id"], pinned["id"], latest["id"]]
    assert public.get("/api/notices?limit=101").status_code == 422
    assert public.get("/api/notices?offset=-1").status_code == 422


def test_only_admin_with_csrf_and_allowed_origin_can_publish(notice_clients):
    admin, researcher, public = notice_clients
    notice = create_notice(admin).json()
    payload = {"title": "승인되지 않은 변경", "body": "관리자만 변경 가능"}
    assert researcher.post("/api/notices", json=payload).status_code == 403
    assert researcher.patch(f"/api/notices/{notice['id']}", json=payload).status_code == 403
    assert researcher.delete(f"/api/notices/{notice['id']}").status_code == 403
    assert admin.post("/api/notices", json=payload, headers={"X-CSRF-Token": ""}).status_code == 403
    assert admin.patch(f"/api/notices/{notice['id']}", json=payload, headers={"Origin": "https://untrusted.invalid"}).status_code == 403
    assert admin.post("/api/notices", json={"title": "   ", "body": "본문"}).status_code == 422
    assert admin.post("/api/notices", json={"title": "제목", "body": "x" * 10_001}).status_code == 422
    assert admin.patch(f"/api/notices/{notice['id']}", json={"body": None}).status_code == 422
    assert public.get("/api/notices").json()["items"] == [notice]


def test_soft_delete_and_mutation_audit_without_public_read_amplification(notice_clients):
    admin, _, public = notice_clients
    created = create_notice(admin, title="감사 본문 제외", body="PRIVATE_NOTICE_BODY")
    notice_id = created.json()["id"]
    with SessionLocal() as db:
        creation = db.query(AuditEvent).filter_by(request_id=created.headers["X-Request-ID"]).one()
        assert creation.method == "POST" and creation.route == "/api/notices" and creation.status_code == 201
        assert {"type": "notice", "id": notice_id} in creation.target_json["created"]
        before = db.query(AuditEvent).count()
    for _ in range(3):
        assert public.get("/api/notices").status_code == 200
    with SessionLocal() as db:
        assert db.query(AuditEvent).count() == before
    deleted = admin.delete(f"/api/notices/{notice_id}")
    assert deleted.status_code == 204
    assert public.get("/api/notices").json()["total"] == 0
    assert admin.patch(f"/api/notices/{notice_id}", json={"pinned": True}).status_code == 404
    with SessionLocal() as db:
        saved = db.get(Notice, notice_id)
        assert saved is not None and saved.deleted_at is not None
        audit = db.query(AuditEvent).filter_by(request_id=deleted.headers["X-Request-ID"]).one()
        assert audit.username == admin.get("/api/auth/me").json()["user"]["username"]
        assert str(audit.target_json["notice_id"]) == str(notice_id)
        assert "PRIVATE_NOTICE_BODY" not in json.dumps(audit.target_json)
