"""소수 독립 세션의 동시사용 회귀. 부하 한계나 성능 SLA를 측정하지 않는다."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import hash_password
from database import SessionLocal
from main import app
from models import AppUser, AuditEvent, PathogenProfile, Project


def test_five_independent_sessions_keep_project_and_audit_actors_separate():
    """임시 DB에서 일반 프로젝트 메타데이터만 동시에 생성·조회한다."""
    password = "concurrent-test-only-password"
    with ExitStack() as stack:
        clients = [stack.enter_context(TestClient(app)) for _ in range(5)]
        with SessionLocal() as db:
            profile = db.query(PathogenProfile).filter_by(active=True).first()
            assert profile is not None
            profile_id = profile.id
            users = [AppUser(username="concurrent-" + uuid4().hex[:12],
                             password_hash=hash_password(password), role="researcher") for _ in clients]
            db.add_all(users)
            db.commit()
            actors = [(user.id, user.username) for user in users]
        for client, (_, username) in zip(clients, actors, strict=True):
            login = client.post("/api/auth/login", json={"username": username, "password": password})
            assert login.status_code == 200, login.text
            client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        # 각 클라이언트는 쿠키 저장소·세션·CSRF가 모두 독립적이다.
        assert len({client.cookies["kavad_session"] for client in clients}) == len(clients)
        assert len({client.headers["X-CSRF-Token"] for client in clients}) == len(clients)
        start = Barrier(len(clients))

        def create_and_read(index: int):
            client = clients[index]
            user_id, username = actors[index]
            start.wait(timeout=20)
            results = []
            for iteration in range(4):
                name = f"동시 프로젝트 {username} {iteration}"
                created = client.post("/api/projects", json={
                    "name": name, "pathogen_profile_id": profile_id, "owner_name": "임의 요청 사용자",
                })
                assert created.status_code == 200, created.text
                project = created.json()
                assert project["name"] == name and project["owner_name"] == username
                read = client.get(f"/api/projects/{project['id']}")
                assert read.status_code == 200, read.text
                assert read.json()["id"] == project["id"] and read.json()["owner_name"] == username
                results.append({"id": project["id"], "user_id": user_id, "username": username,
                                "create_request_id": created.headers["X-Request-ID"],
                                "read_request_id": read.headers["X-Request-ID"]})
            listed = client.get("/api/projects")
            assert listed.status_code == 200
            own_ids = {row["id"] for row in results}
            assert own_ids <= {row["id"] for row in listed.json()}
            return results

        with ThreadPoolExecutor(max_workers=len(clients)) as executor:
            results = [row for batch in executor.map(create_and_read, range(len(clients))) for row in batch]

    assert len(results) == 20 and len({row["id"] for row in results}) == 20
    request_ids = {row["create_request_id"] for row in results}
    assert len(request_ids) == 20
    with SessionLocal() as db:
        saved = {row.id: row for row in db.query(Project).filter(Project.id.in_([row["id"] for row in results]))}
        events = {row.request_id: row for row in db.query(AuditEvent).filter(AuditEvent.request_id.in_(request_ids))}
        assert len(saved) == 20 and len(events) == 20
        for row in results:
            assert saved[row["id"]].owner_name == row["username"]
            creation = events[row["create_request_id"]]
            assert creation.user_id == row["user_id"] and creation.username == row["username"]
            assert creation.status_code == 200
            assert creation.method == "POST" and creation.route == "/api/projects"
            assert {"type": "project", "id": row["id"]} in creation.target_json["created"]
        read_request_ids = {row["read_request_id"] for row in results}
        assert db.query(AuditEvent).filter(AuditEvent.request_id.in_(read_request_ids)).count() == 0
