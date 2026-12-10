"""
테스트는 임시 DB/저장소 + ADAPTER_MODE=mock(fixtures 녹화본)으로 실행된다.
실행 중인 서버나 개발 DB(kavad_antigen.db)를 건드리지 않는다.
"""
import os
import sys
import tempfile
import time
import asyncio
import threading
from unittest.mock import patch
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="kavad_test_"))
# 실제 접속하지 않는 테스트 전용 PostgreSQL 설정이다. 앱을 가져오기 전에 임시 엔진으로 교체한다.
os.environ["DATABASE_URL"] = "postgresql+psycopg://test-only@127.0.0.1:1/kavad_test"
os.environ["KAVAD_STORAGE_DIR"] = str(_TMP / "storage")
os.environ["ADAPTER_MODE"] = "mock"
os.environ["ALIGNMENT_ENGINE"] = "builtin"
os.environ["CELERY_BROKER_URL"] = "memory://"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

import database  # noqa: E402

# 운영 모듈에는 SQLite 분기를 두지 않는다. 테스트 프로세스의 연결·세션만 임시 DB에 바인딩한다.
database.engine.dispose()
database.engine = create_engine(f"sqlite:///{(_TMP / 'test.db').as_posix()}",
                               connect_args={"check_same_thread": False, "timeout": 30}, pool_pre_ping=True)
database.SessionLocal.configure(bind=database.engine)


@event.listens_for(database.engine, "connect")
def _sqlite_test_pragmas(dbapi_conn, _record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()

from main import app  # noqa: E402
from celery_app import celery_app  # noqa: E402
from celery.contrib.testing.worker import start_worker  # noqa: E402
from database import SessionLocal  # noqa: E402
from auth import hash_password  # noqa: E402
from models import AppUser, Job, JobExecution, ResourcePool  # noqa: E402
from job_engine import job_engine  # noqa: E402
from services import resources  # noqa: E402

_unit_resource_lock = threading.Lock()
_resource_lock = resources.lock_resources
_worker_gate = resources.worker_gate
_legacy_active = resources._legacy_active
_enqueue = job_engine.enqueue


def _unit_enqueue(db, *args, **kwargs):
    job = _enqueue(db, *args, **kwargs)
    if db.get_bind().dialect.name == "sqlite":
        # 단위 어댑터는 격리 감독자를 사용하지 않으므로 배송만 즉시 구동한다.
        # 실제 PG 접수·주기 배정의 응답 시간과 경합은 별도 시험에서 검증한다.
        job_engine.dispatch_pending(job.id, session_factory=sessionmaker(bind=db.get_bind(), autoflush=False))
        db.refresh(job)
    return job


def _unit_lock_resources(db):
    # SQLite 단위 어댑터만 직렬화한다. 실제 PG 자원 시험은 원래 advisory lock을 사용한다.
    if db.get_bind().dialect.name == "sqlite" and not db.info.get("unit_resource_lock"):
        _unit_resource_lock.acquire()
        db.info["unit_resource_lock"] = True
    return _resource_lock(db)


@event.listens_for(Session, "after_transaction_end")
def _release_unit_lock(db, transaction):
    if transaction.parent is None and db.info.pop("unit_resource_lock", False):
        _unit_resource_lock.release()


def _unit_worker_gate(pool):
    return None if pool.runtime_json.get("unit_inline_test") else _worker_gate(pool)


def _unit_legacy_gate(db):
    return False if db.get_bind().dialect.name == "sqlite" else _legacy_active(db)


def _inline_unit_job(job_id, worker, redelivered=False):
    # SQLite의 주입된 엔진·동적 테스트 핸들러를 쓰는 단위 검사 전용이다.
    # 운영 tasks는 항상 새 Python 프로세스에서 실행한다. 실제 격리는 별도 PG 스택으로 검증한다.
    asyncio.run(job_engine.execute(job_id, worker, redelivered))
    with SessionLocal() as db:
        pool = resources.lock_resources(db)
        job = db.get(Job, job_id)
        if job and job.status in ("SUCCEEDED", "FAILED", "CANCELLED") and db.get(JobExecution, job_id) is None:
            resources.release_locked(db, pool, job_id)
        db.commit()
    job_engine.dispatch_pending()


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        # 테스트에도 실제 세션·CSRF 경로를 사용하며 런타임 인증 우회 설정은 두지 않는다.
        password = "test-only-administrator-password"
        with SessionLocal() as db:
            user = db.query(AppUser).filter_by(username="test-admin").first()
            if user is None:
                db.add(AppUser(username="test-admin", password_hash=hash_password(password), role="admin"))
                db.commit()
        session = c.post("/api/auth/login", json={"username": "test-admin", "password": password})
        assert session.status_code == 200, session.text
        c.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        with SessionLocal() as db:
            pool = db.get(ResourcePool, "default")
            assert pool is not None
            # 단위 테스트의 가짜 실행 능력이다. 운영 cap·GPU 인수는 별도 분리 스택으로 검사한다.
            pool.ram_capacity_bytes, pool.slot_capacity = 128 * 1024 ** 3, 64
            pool.runtime_json = {"unit_inline_test": True, "instance": "unit-inline-worker"}
            db.commit()
        with patch("tasks.supervise_job", _inline_unit_job), patch("celery_app.ExecutionGuardian.start"), \
                patch("celery_app.ExecutionGuardian.stop"), \
                patch("services.resources.lock_resources", _unit_lock_resources), \
                patch("services.resources.worker_gate", _unit_worker_gate), \
                patch("services.resources._legacy_active", _unit_legacy_gate), \
                patch.object(job_engine, "enqueue", _unit_enqueue), \
                start_worker(celery_app, pool="threads", concurrency=3, perform_ping_check=False):
            yield c


def wait_job(client: TestClient, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


@pytest.fixture(scope="session")
def wait():
    return wait_job
