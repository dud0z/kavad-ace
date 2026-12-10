"""격리한 실제 Compose 스택의 관리자 HTTP API를 검증한다. SQLite·가짜 응답을 사용하지 않는다."""
import argparse
import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="실제 PostgreSQL·Redis·별도 워커의 관리자 연동 검증")
    parser.add_argument("--phase", choices=["normal", "worker-down", "broker-down", "recovered"], default="normal")
    args = parser.parse_args()
    if not (make_url(settings.DATABASE_URL).database or "").startswith("kavad_admin_check_"):
        raise RuntimeError("kavad_admin_check_ 접두사가 있는 임시 DB에서만 검증할 수 있습니다.")
    password = os.environ["KAVAD_ADMIN_CHECK_PASSWORD"]
    from auth import hash_password
    from database import SessionLocal
    from models import AnalysisRun, AppUser, AuditEvent, Job, JobLog, PathogenProfile, Project, utcnow
    from scripts._admin_probe import job_engine
    logging.getLogger("httpx").setLevel(logging.WARNING)

    report: dict[str, Any] = {"phase": args.phase, "checks": []}

    def checked(name):
        report["checks"].append(name)
        print(json.dumps({"passed": name}, ensure_ascii=False), flush=True)

    def response(client, method, path, *, expected=200, **kwargs):
        result = client.request(method, path, **kwargs)
        assert result.status_code == expected, f"{method} {path}: 예상 {expected}, 실제 {result.status_code}, {result.text[:500]}"
        return result

    def login(client, username):
        result = response(client, "POST", "/api/auth/login", json={"username": username, "password": password}).json()
        client.headers["X-CSRF-Token"] = result["csrf_token"]

    def wait_job(client, job_id, wanted=None):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = response(client, "GET", f"/api/admin/jobs/{job_id}").json()
            if result["status"] == wanted or (wanted is None and result["status"] in ("SUCCEEDED", "FAILED", "CANCELLED")):
                return result
            time.sleep(0.1)
        raise AssertionError(f"작업 상태 확인 시간 초과: {job_id}, {result['status']}")

    if args.phase == "normal":
        with SessionLocal() as db:
            assert db.scalar(text("SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"))
            assert not db.scalar(text("SELECT has_schema_privilege(current_user,'public','CREATE')"))
            db.add_all([AppUser(username=name, password_hash=hash_password(password), role=role)
                        for name, role in [("admin_check", "admin"), ("researcher_check", "researcher")]])
            profile = db.query(PathogenProfile).first()
            assert profile is not None
            project = Project(name="관리자 실환경 검증 100%", owner_name="admin_check", pathogen_profile_id=profile.id)
            db.add(project)
            db.flush()
            run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
            db.add(run)
            db.flush()
            run_id = run.id
            now = utcnow()
            for job_id, status, heartbeat, ended in [
                ("ADMIN-CHECK-QUEUED", "QUEUED", None, None), ("ADMIN-CHECK-STALE", "RUNNING", now - timedelta(minutes=5), None),
                ("ADMIN-CHECK-DONE", "SUCCEEDED", now, now), ("ADMIN-CHECK-FAILED", "FAILED", now, now),
            ]:
                db.add(Job(id=job_id, run_id=run_id, job_type="ADMIN_SOFTWARE_PROBE", status=status,
                           progress=100 if status == "SUCCEEDED" else 0, queued_at=now - timedelta(minutes=40),
                           started_at=now - timedelta(minutes=35), heartbeat_at=heartbeat, ended_at=ended,
                           params_json={"software_probe": True}, result_json={}))
            day = datetime(2026, 10, 18, 15)
            for number, moment in enumerate([day - timedelta(microseconds=1), day, day + timedelta(hours=23), day + timedelta(days=1)]):
                db.add(AuditEvent(username="boundary_check", method="POST", route="/admin-check/100%",
                                  target_json={}, status_code=403 if number == 2 else 200,
                                  request_id=f"admin-boundary-{number}", created_at=moment))
            db.commit()
        checked("PostgreSQL 실행 전용 역할·검증 데이터 준비")

    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=12) as client:
        login(client, "admin_check")
        deadline = time.monotonic() + 25
        expected_workers = {"unknown"} if args.phase == "worker-down" else {"unavailable", "unknown"} if args.phase == "broker-down" else {"healthy"}
        expected_broker = "unavailable" if args.phase == "broker-down" else "healthy"
        while time.monotonic() < deadline:
            started = time.monotonic()
            health = response(client, "GET", "/api/admin/system").json()
            assert time.monotonic() - started < 4
            components = {item["key"]: item for item in health["components"]}
            assert all(components[key]["state"] == "healthy" for key in ("api", "database")), health
            if components["broker"]["state"] == expected_broker and components["workers"]["state"] in expected_workers:
                break
            time.sleep(1)
        else:
            raise AssertionError(f"구성 요소 상태 전환 실패: {health}")
        report["system"] = health
        checked("API·PostgreSQL·Redis·별도 워커 상태: " + args.phase)
        if args.phase != "normal":
            if args.phase == "recovered":
                with SessionLocal() as db:
                    recovered_run = db.query(AnalysisRun).first()
                    assert recovered_run is not None
                    job_id = job_engine.enqueue(db, recovered_run.id, "ADMIN_SOFTWARE_PROBE").id
                assert wait_job(client, job_id)["status"] == "SUCCEEDED"
                checked("워커 복구 후 실제 큐 배송·작업 완료")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return

        with httpx.Client(base_url=client.base_url, timeout=12) as visitor:
            for path in ("/api/admin/jobs", "/api/admin/overview", "/api/admin/system", "/api/auth/audit-events"):
                response(visitor, "GET", path, expected=401)
            login(visitor, "researcher_check")
            for path in ("/api/admin/jobs", "/api/admin/overview", "/api/admin/system", "/api/admin/jobs/ADMIN-CHECK-QUEUED", "/api/auth/audit-events"):
                response(visitor, "GET", path, expected=403)
            for action in ("cancel", "retry"):
                response(visitor, "POST", "/api/admin/jobs/ADMIN-CHECK-QUEUED/" + action, expected=403)
        checked("미인증 401·연구자 403·관리자 로그인")

        read = response(client, "GET", "/api/projects", headers={"User-Agent": "KAVAD-security-check"})
        access = response(client, "GET", "/api/admin/security/access-events", params={"request_id": read.headers["X-Request-ID"]}).json()
        assert access["total"] == 1 and access["items"][0]["user_agent"] == "KAVAD-security-check"
        assert access["items"][0]["username"] == "admin_check" and access["items"][0]["session_ref"]
        assert response(client, "GET", "/api/admin/security/overview").json()["retention_days"] >= 1
        with httpx.Client(base_url=client.base_url, timeout=12) as visitor:
            response(visitor, "GET", "/api/admin/security/overview", expected=401)
            login(visitor, "researcher_check")
            response(visitor, "GET", "/api/admin/security/access-events", expected=403)
        with SessionLocal() as db:
            assert not db.scalar(text("SELECT has_table_privilege(current_user, 'access_event', 'UPDATE')"))
            assert not db.scalar(text("SELECT has_table_privilege(current_user, 'access_event', 'DELETE')"))
            assert db.scalar(text("SELECT has_table_privilege(current_user, 'access_event', 'INSERT')"))
        checked("PostgreSQL 접속 기록 저장·관리자 검색·연구자 차단·실행 역할 수정/삭제 금지")

        page = response(client, "GET", "/api/admin/jobs", params={"q": "100%", "owner": "admin_check", "limit": 2}).json()
        assert page["total"] == 4 and len(page["items"]) == 2
        second = response(client, "GET", "/api/admin/jobs", params={"q": "100%", "owner": "admin_check", "limit": 2, "offset": 2}).json()
        assert not {item["id"] for item in page["items"]} & {item["id"] for item in second["items"]}
        assert all("params_json" not in item and "result_json" not in item for item in page["items"])
        for attention, wanted in [("long_queued", "ADMIN-CHECK-QUEUED"), ("stale_running", "ADMIN-CHECK-STALE"), ("failed_24h", "ADMIN-CHECK-FAILED")]:
            items = response(client, "GET", "/api/admin/jobs", params={"attention": attention}).json()["items"]
            assert [item["id"] for item in items] == [wanted]
        overview = response(client, "GET", "/api/admin/overview").json()
        assert overview["long_queued"] == 1 and overview["stale_running"] == 1 and overview["failed_24h"] == 1
        checked("전체 작업 검색·문자 그대로 검색·페이지 이동·관제 집계")

        filters = {"username": "boundary_check", "since": "2026-10-19T00:00:00+09:00", "until": "2026-10-20T00:00:00+09:00", "route": "%", "method": "POST"}
        assert response(client, "GET", "/api/auth/audit-events", params=filters).json()["total"] == 2
        assert response(client, "GET", "/api/auth/audit-events", params={**filters, "outcome": "error"}).json()["total"] == 1
        for endpoint in ("/api/admin/jobs", "/api/auth/audit-events"):
            response(client, "GET", endpoint, params={"since": "2026-10-19T00:00:00"}, expected=422)
            response(client, "GET", endpoint, params={"since": filters["until"], "until": filters["since"]}, expected=422)
        checked("감사 검색·한국 시간 경계·필터 조합·잘못된 기간 거부")

        csrf = client.headers.pop("X-CSRF-Token")
        try:
            response(client, "POST", "/api/admin/jobs/ADMIN-CHECK-QUEUED/cancel", expected=403)
        finally:
            client.headers["X-CSRF-Token"] = csrf
        cancelled = response(client, "POST", "/api/admin/jobs/ADMIN-CHECK-QUEUED/cancel")
        assert wait_job(client, "ADMIN-CHECK-QUEUED")["status"] == "CANCELLED"
        audit = response(client, "GET", "/api/auth/audit-events", params={"request_id": cancelled.headers["X-Request-ID"]}).json()
        assert audit["total"] == 1 and audit["items"][0]["target_json"]["job_id"] == "ADMIN-CHECK-QUEUED"
        response(client, "POST", "/api/admin/jobs/ADMIN-CHECK-DONE/cancel", expected=400)
        response(client, "POST", "/api/admin/jobs/ADMIN-CHECK-DONE/retry", expected=400)
        checked("CSRF 차단·대기 취소·요청 ID 감사 추적·완료 작업 변경 거부")

        with SessionLocal() as db:
            success_id = job_engine.enqueue(db, run_id, "ADMIN_SOFTWARE_PROBE", {"delay": 1}).id
        assert wait_job(client, success_id)["status"] == "SUCCEEDED"
        with SessionLocal() as db:
            done = db.get(Job, success_id)
            assert done is not None and done.result_json["separate_worker"] and done.progress == 100
            assert done.heartbeat_at and done.started_at and done.ended_at
        checked("실제 Redis 배송·별도 prefork 워커·진행률·시각·결과 저장")

        with SessionLocal() as db:
            failed_id = job_engine.enqueue(db, run_id, "ADMIN_SOFTWARE_PROBE", {"fail_once": True}).id
        assert wait_job(client, failed_id)["status"] == "FAILED"
        retried = response(client, "POST", f"/api/admin/jobs/{failed_id}/retry")
        retry_id = retried.json()["job_id"]
        assert retry_id != failed_id and wait_job(client, retry_id)["status"] == "SUCCEEDED"
        with SessionLocal() as db:
            original, retry = db.get(Job, failed_id), db.get(Job, retry_id)
            assert original is not None and retry is not None
            assert original.status == "FAILED" and retry.retry_of == original.id and retry.params_json == original.params_json
        audit = response(client, "GET", "/api/auth/audit-events", params={"request_id": retried.headers["X-Request-ID"]}).json()
        assert {"type": "job", "id": retry_id} in audit["items"][0]["target_json"]["created"]
        checked("실제 실패→관리자 재시도→완료·원본 보존·생성 작업 감사")

        with SessionLocal() as db:
            running_id = job_engine.enqueue(db, run_id, "ADMIN_SOFTWARE_PROBE", {"delay": 5}).id
        wait_job(client, running_id, "RUNNING")
        response(client, "POST", f"/api/admin/jobs/{running_id}/cancel")
        assert wait_job(client, running_id)["status"] == "CANCELLED"
        checked("실행 중 취소 요청→별도 워커 취소 확정")

        with SessionLocal() as db:
            db.add_all([JobLog(job_id=success_id, message=f"{index:03}:" + "x" * 500) for index in range(205)])
            db.commit()
        detail = response(client, "GET", f"/api/admin/jobs/{success_id}").json()
        assert len(detail["logs"]) <= 50000 and "204:" in detail["logs"] and "000:" not in detail["logs"]
        checked("상세 로그 상한·최근 기록 보존")
        report["backend"] = "postgresql"
        report["broker"] = "redis"
        report["worker"] = "separate container / prefork / concurrency 3"
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
