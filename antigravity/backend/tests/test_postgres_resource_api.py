"""HTTP는 프로세스 내 ASGI, 회차 잠금은 실제 PostgreSQL로 검증한다."""
from collections.abc import Iterator
from datetime import timedelta
from queue import Queue
from threading import Event, Thread
import time
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from config import settings
from database import get_db
from job_engine import job_engine
from main import app
from models import AnalysisRun, AppUser, Job, JobDispatch, JobExecution, PathogenProfile, Project, ResourcePool, ResourceReservation, utcnow
from services import resources
from services.resources import request_lock_timeout
from tasks import execute_job
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox
from tests.test_postgres_resource_migration import seed_pool


def seed_authenticated_api_run(client: TestClient, postgres_sandbox: PostgresSandbox) -> tuple[sessionmaker[Session], int]:
    """원래 인증 계정의 FK와 공개 벤치마크 메타데이터만 임시 PG에 준비한다."""
    authenticated = client.get("/api/auth/me")
    assert authenticated.status_code == 200, authenticated.text
    actor = authenticated.json()["user"]
    assert actor["role"] == "admin"
    sessions = sessionmaker(bind=postgres_sandbox.engine, autoflush=False, expire_on_commit=False)
    seed_pool(postgres_sandbox.engine)
    with sessions() as db:
        db.add(AppUser(id=actor["id"], username=actor["username"], password_hash="test-only", role="admin", active=True))
        profile = PathogenProfile(name="공개 1UBQ 잠금 검증", code="RESOURCE-API-1UBQ", target_protein="Ubiquitin",
            collection_rules_json={"query": "1UBQ[All Fields]"})
        db.add(profile)
        db.flush()
        project = Project(name="회차 잠금 중 상태 응답", pathogen_profile_id=profile.id,
                          owner_user_id=actor["id"], owner_name=actor["username"])
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={
            "public_benchmark": "1UBQ", "code": profile.code,
            "collection_rules": {"query": "1UBQ[All Fields]"},
        }, parameters_json={})
        db.add(run)
        db.commit()
        return sessions, run.id


def test_locked_postgres_run_times_out_submission_while_inprocess_health_responds(
    client: TestClient, postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """공통 인증·감사는 SQLite에 두고 업무 DB 의존성만 임시 PG로 바꾼다."""
    monkeypatch.setattr(settings, "RESOURCE_REQUEST_LOCK_TIMEOUT_MS", 2000)
    sessions, run_id = seed_authenticated_api_run(client, postgres_sandbox)

    application_name = "resource_api_" + uuid4().hex
    pids: Queue[int] = Queue()
    results: Queue[tuple[int, dict[str, Any], dict[str, str], float]] = Queue()
    errors: Queue[BaseException] = Queue()
    finished = Event()

    def postgres_request_db() -> Iterator[Session]:
        with sessions() as db:
            # 운영 get_db와 같은 첫 트랜잭션 제한을 적용하고 관측용 이름만 추가한다.
            request_lock_timeout(db)
            db.execute(text("SELECT set_config('application_name', :name, true)"), {"name": application_name})
            pid = db.scalar(text("SELECT pg_backend_pid()"))
            assert isinstance(pid, int)
            pids.put(pid)
            yield db

    def submit() -> None:
        started = time.monotonic()
        try:
            response = client.post(f"/api/runs/{run_id}/ncbi-collect", json={}, timeout=8)
            results.put((response.status_code, response.json(), dict(response.headers), time.monotonic() - started))
        except BaseException as error:
            errors.put(error)
        finally:
            finished.set()

    previous_override = app.dependency_overrides.get(get_db)
    had_override = get_db in app.dependency_overrides
    holder = sessions()
    submission = Thread(target=submit, name=application_name, daemon=True)
    started = False
    try:
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        holder.execute(select(AnalysisRun.id).where(AnalysisRun.id == run_id).with_for_update()).scalar_one()
        app.dependency_overrides[get_db] = postgres_request_db
        submission.start()
        started = True
        submission_pid = pids.get(timeout=8)
        assert submission_pid != holder_pid
        observed = False
        deadline = time.monotonic() + 1.5
        with postgres_sandbox.admin.connect() as observer:
            while time.monotonic() < deadline:
                activity = observer.execute(text("""SELECT state,wait_event_type,query,pg_blocking_pids(pid) AS blockers
                    FROM pg_stat_activity WHERE datname=:database_name AND application_name=:name AND pid=:pid"""),
                    {"database_name": postgres_sandbox.database_name, "name": application_name,
                     "pid": submission_pid}).mappings().one_or_none()
                observed = bool(activity and activity["state"] == "active" and activity["wait_event_type"] == "Lock"
                    and "analysis_run" in activity["query"] and "FOR UPDATE" in activity["query"].upper()
                    and holder_pid in activity["blockers"])
                if observed or finished.is_set():
                    break
                time.sleep(0.01)
        assert errors.empty(), f"제출 요청 실패: {list(errors.queue)!r}"
        assert observed and not finished.is_set(), "제출 연결의 실제 회차 행 잠금 대기를 관측하지 못했습니다."

        health_started = time.monotonic()
        health = client.get("/api/health", timeout=2)
        health_elapsed = time.monotonic() - health_started
        assert health.status_code == 200 and health.json()["status"] == "healthy"
        assert not finished.is_set() and submission.is_alive(), "잠긴 제출이 끝난 뒤에야 health가 응답했습니다."
        assert health_elapsed < 2, "잠금 대기 예산 안에 프로세스 내 health가 응답하지 못했습니다."
        with postgres_sandbox.admin.connect() as observer:
            still_blocked = observer.scalar(text("""SELECT wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))
                FROM pg_stat_activity WHERE datname=:database_name AND pid=:pid"""),
                {"holder": holder_pid, "database_name": postgres_sandbox.database_name, "pid": submission_pid})
        assert still_blocked is True, "health 응답 시점에 실제 PG 제출 잠금 대기가 이미 끝났습니다."
        # 부모 행 잠금을 유지한 채 요청 자체의 제한 시간이 응답을 만드는지 확인한다.
        submission.join(timeout=8)
        assert not submission.is_alive(), "제출 요청이 제한 시간 안에 종료하지 않았습니다."
        assert errors.empty(), f"제출 요청 실패: {list(errors.queue)!r}"
        status, body, headers, elapsed = results.get_nowait()
        assert status == 409 and body["code"] == "RESOURCE_LOCK_BUSY"
        assert headers["retry-after"] == "2" and elapsed < 10
        with sessions() as db:
            for table in ("job", "resource_reservation", "job_dispatch"):
                assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
    finally:
        try:
            holder.rollback()
        finally:
            holder.close()
            try:
                if started:
                    submission.join(timeout=10)
                    if submission.is_alive():
                        postgres_sandbox.terminate_connections()
                        submission.join(timeout=5)
                    assert not submission.is_alive(), "임시 DB 정리 후에도 제출 스레드가 남았습니다."
            finally:
                if had_override:
                    assert previous_override is not None
                    app.dependency_overrides[get_db] = previous_override
                else:
                    app.dependency_overrides.pop(get_db, None)


@pytest.mark.parametrize("operation", ["submit", "retry"])
def test_accepted_job_does_not_wait_for_global_resource_lock_after_commit(
    client: TestClient, postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    """접수의 업무 트랜잭션과 후속 배정·발행 트랜잭션을 실제 PG에서 구분한다."""
    monkeypatch.setattr(settings, "RESOURCE_REQUEST_LOCK_TIMEOUT_MS", 2000)
    sessions, run_id = seed_authenticated_api_run(client, postgres_sandbox)
    gib = 1024**3
    original_id = "api-retry-original"
    original_token = uuid4().hex
    now = utcnow()
    with sessions() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        pool.ram_capacity_bytes, pool.slot_capacity = 3 * gib, 4
        pool.grades_json, pool.default_grade = {"small": gib, "standard": 2 * gib, "large": 3 * gib}, "standard"
        # 실제 워커를 실행하지 않는 관측 계약 입력이다. 수동 dispatcher만 이 PG를 사용한다.
        pool.runtime_json = {"state": "KNOWN", "runtime_supported": True, "instance": "api-contract-worker",
            "memory_limit_bytes": 8 * gib, "concurrency": 4, "observed_at": resources.stamp(now)}
        if operation == "retry":
            db.add(Job(id=original_id, run_id=run_id, job_type="NCBI_COLLECT", status="FAILED",
                queued_at=now - timedelta(seconds=60), started_at=now - timedelta(seconds=55), ended_at=now,
                error_class="RESOURCE_LIMIT_RAM", error_message="이전 실행의 RAM 예산 초과",
                params_json={"query": "1UBQ[All Fields]", "max_results": 1}, result_json={"preserved": True}))
            db.flush()
            db.add(JobExecution(job_id=original_id, attempt_token=original_token, state="EXITED",
                worker_instance="api-contract-worker", started_at=now - timedelta(seconds=55), heartbeat_at=now,
                ended_at=now, exit_code=-9, identity_json={"worker_instance": "api-contract-worker"},
                limits_json={"ram_limit_bytes": gib}, result_json={"termination_confirmed": True}))
            db.add(ResourceReservation(job_id=original_id, pool_id="default", ram_grade="small", ram_bytes=gib,
                gpu_required=False, resolved_platform="CPU", policy_version=1, state="RELEASED",
                attempt_token=original_token, requested_at=now - timedelta(seconds=60),
                reserved_at=now - timedelta(seconds=55), released_at=now))
            db.add(JobDispatch(job_id=original_id, attempts=1, sent_at=now - timedelta(seconds=55)))
        db.commit()

    deliveries: list[str] = []

    def publish(*, args: list[str], task_id: str) -> None:
        assert args == [task_id]
        deliveries.append(task_id)

    monkeypatch.setattr(execute_job, "apply_async", publish)
    application_name = "resource_accept_" + uuid4().hex

    def postgres_request_db() -> Iterator[Session]:
        with sessions() as db:
            request_lock_timeout(db)
            db.execute(text("SELECT set_config('application_name', :name, true)"), {"name": application_name})
            yield db

    results: Queue[tuple[int, dict[str, Any], float]] = Queue()
    errors: Queue[BaseException] = Queue()
    finished = Event()

    def accept() -> None:
        started_at = time.monotonic()
        try:
            path = f"/api/runs/{run_id}/ncbi-collect" if operation == "submit" else f"/api/jobs/{original_id}/retry"
            payload = {} if operation == "submit" else {"ram_grade": "large"}
            response = client.post(path, json=payload, timeout=5)
            results.put((response.status_code, response.json(), time.monotonic() - started_at))
        except BaseException as error:
            errors.put(error)
        finally:
            finished.set()

    previous_override = app.dependency_overrides.get(get_db)
    had_override = get_db in app.dependency_overrides
    holder = sessions()
    request_thread = Thread(target=accept, name=application_name, daemon=True)
    started = False
    try:
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(holder_pid, int)
        holder.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": resources.RESOURCE_LOCK})
        app.dependency_overrides[get_db] = postgres_request_db
        request_thread.start()
        started = True
        # 전역 자원 잠금을 계속 보유한다. 수정 전의 enqueue→dispatch는 이곳에서 멈춘다.
        request_thread.join(timeout=2)
        assert finished.is_set() and not request_thread.is_alive(), "이미 커밋한 접수 응답이 후속 자원 잠금을 기다립니다."
        assert errors.empty(), f"접수 요청 실패: {list(errors.queue)!r}"
        status, body, elapsed = results.get_nowait()
        assert status == 200, body
        assert elapsed < 2 and body["status"] == "QUEUED"
        accepted_id = body["job_id"]
        assert accepted_id != original_id and deliveries == []
        with postgres_sandbox.admin.connect() as observer:
            assert observer.scalar(text("""SELECT EXISTS(SELECT 1 FROM pg_locks
                WHERE pid=:pid AND locktype='advisory' AND granted AND objid=:key)"""),
                {"pid": holder_pid, "key": resources.RESOURCE_LOCK}) is True
        # 응답과 별개인 독립 연결에서 세 행이 이미 확정됐음을 확인한다.
        with sessions() as db:
            job, dispatch = db.get(Job, accepted_id), db.get(JobDispatch, accepted_id)
            reservation = db.get(ResourceReservation, accepted_id)
            pool = db.get(ResourcePool, "default")
            assert job is not None and dispatch is not None and reservation is not None and pool is not None
            assert job.status == "QUEUED" and job.run_id == run_id
            assert job.retry_of == (original_id if operation == "retry" else None)
            assert (dispatch.attempts, dispatch.sent_at) == (0, None)
            assert reservation.state == "WAITING" and reservation.reserved_at is None and reservation.attempt_token is None
            assert reservation.ram_bytes == (3 * gib if operation == "retry" else 2 * gib)
            assert (pool.ram_reserved_bytes, pool.slots_reserved) == (0, 0)
            assert db.get(JobExecution, accepted_id) is None
            if operation == "retry":
                original, execution = db.get(Job, original_id), db.get(JobExecution, original_id)
                previous = db.get(ResourceReservation, original_id)
                assert original is not None and execution is not None and previous is not None
                assert original.status == "FAILED" and original.error_class == "RESOURCE_LIMIT_RAM"
                assert original.result_json == {"preserved": True}
                assert execution.state == "EXITED" and execution.attempt_token == original_token
                assert (previous.state, previous.ram_grade, previous.released_at) == ("RELEASED", "small", now)
        # HTTP가 끝난 뒤에만 잠금을 풀고 주기 실행기와 같은 별도 발행 동작을 구동한다.
        holder.rollback()
        assert job_engine.dispatch_pending(accepted_id, session_factory=sessions) == 1
        assert deliveries == [accepted_id]
        with sessions() as db:
            dispatch = db.get(JobDispatch, accepted_id)
            reservation = db.get(ResourceReservation, accepted_id)
            assert dispatch is not None and reservation is not None
            assert dispatch.sent_at is not None and dispatch.attempts == 1
            assert reservation.state == "HELD"
    finally:
        try:
            holder.rollback()
        finally:
            holder.close()
            try:
                if started:
                    request_thread.join(timeout=10)
                    if request_thread.is_alive():
                        postgres_sandbox.terminate_connections()
                        request_thread.join(timeout=5)
                    assert not request_thread.is_alive(), "임시 DB 정리 후에도 접수 스레드가 남았습니다."
            finally:
                if had_override:
                    assert previous_override is not None
                    app.dependency_overrides[get_db] = previous_override
                else:
                    app.dependency_overrides.pop(get_db, None)
