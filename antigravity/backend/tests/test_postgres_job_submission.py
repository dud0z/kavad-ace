"""새 임시 PostgreSQL DB에서 제출 행 잠금을 검증한다. 이관·RBAC 검증은 별도다."""
from collections.abc import Iterator
from dataclasses import dataclass
import os
from queue import Queue
import re
from threading import Barrier, Lock, Thread
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from database import Base
from job_engine import JobConflictError, JobContext, job_engine
from models import AnalysisRun, Job, PathogenProfile, Project, utcnow
from tasks import execute_job


_DATABASE_PREFIX = "kavad_a1_test_"
_CONNECT_TIMEOUT_SECONDS = 5
_WAIT_TIMEOUT_SECONDS = 10
_JOIN_TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class PostgresSandbox:
    admin: Engine
    engine: Engine
    database_name: str

    def terminate_connections(self) -> None:
        """이번 테스트가 만든 DB의 연결만 종료한다."""
        with self.admin.connect() as connection:
            connection.execute(text("""SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = :name AND pid <> pg_backend_pid()"""),
                {"name": self.database_name})


@pytest.fixture
def postgres_sandbox() -> Iterator[PostgresSandbox]:
    raw_url = os.environ.get("KAVAD_TEST_POSTGRES_URL")
    if not raw_url:
        pytest.skip("KAVAD_TEST_POSTGRES_URL 미설정: 실제 PostgreSQL 행 잠금 검증을 건너뜁니다.")
    admin_url = make_url(raw_url)
    if admin_url.get_backend_name() != "postgresql":
        pytest.fail("KAVAD_TEST_POSTGRES_URL에는 검증 전용 PostgreSQL 관리자 URL이 필요합니다.")
    # psycopg의 연결·SQL 제한으로 실패한 접속과 잠금도 유한 시간 안에 종료한다.
    admin_url = admin_url.set(drivername="postgresql+psycopg")
    database_name = _DATABASE_PREFIX + uuid4().hex
    assert re.fullmatch(r"kavad_a1_test_[0-9a-f]{32}", database_name)
    connect_args = {
        "connect_timeout": _CONNECT_TIMEOUT_SECONDS,
        "application_name": database_name,
        "options": "-c statement_timeout=15000 -c lock_timeout=12000",
    }
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", connect_args=connect_args,
                          pool_pre_ping=True, pool_timeout=_CONNECT_TIMEOUT_SECONDS)
    engine: Engine | None = None
    created = False
    try:
        with admin.connect() as connection:
            # 같은 이름이 존재하면 재사용·삭제하지 않는다. 생성 성공 뒤에만 정리 권한을 얻는다.
            assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                         {"name": database_name}), "임시 DB 이름 충돌"
            quoted_name = connection.dialect.identifier_preparer.quote(database_name)
            connection.exec_driver_sql(f"CREATE DATABASE {quoted_name} TEMPLATE template0")
            created = True
        engine = create_engine(admin_url.set(database=database_name), connect_args=connect_args,
                               isolation_level="READ COMMITTED", pool_pre_ping=True,
                               pool_timeout=_CONNECT_TIMEOUT_SECONDS)
        with engine.connect() as connection:
            # URL 쿼리·서비스 설정이 접속 DB를 덮어써도 기존 DB에 DDL을 실행하지 않는다.
            assert connection.scalar(text("SELECT current_database()")) == database_name, "임시 DB 접속 확인 실패"
        # 실행 계정·이관 SQL을 호출하지 않는 ORM 신규 스키마 검증이다.
        Base.metadata.create_all(engine)
        yield PostgresSandbox(admin=admin, engine=engine, database_name=database_name)
    finally:
        if engine is not None:
            engine.dispose()
        try:
            if created:
                sandbox = PostgresSandbox(admin=admin, engine=engine or admin, database_name=database_name)
                sandbox.terminate_connections()
                with admin.connect() as connection:
                    quoted_name = connection.dialect.identifier_preparer.quote(database_name)
                    connection.exec_driver_sql(f"DROP DATABASE {quoted_name} WITH (FORCE)")
                    assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                                 {"name": database_name}), "임시 DB 정리 실패"
        finally:
            admin.dispose()


def test_two_connections_submit_one_job_after_observed_row_lock(
    postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = postgres_sandbox
    sessions = sessionmaker(bind=sandbox.engine, autoflush=False, expire_on_commit=False)
    with sessions() as db:
        from services.resources import lock_resources
        pool = lock_resources(db)
        pool.runtime_json = {"state": "KNOWN", "runtime_supported": True, "memory_limit_bytes": 8 * 1024 ** 3,
                             "concurrency": 1, "observed_at": utcnow().isoformat() + "Z"}
        profile = PathogenProfile(name="실제 PG 제출 검증", code="A1-PG-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="독립 세션 경합 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"},
                          parameters_json={})
        db.add(run)
        db.commit()
        run_id = run.id

    async def unused_handler(_context: JobContext) -> None:
        """배송만 관측하므로 실제 분석 핸들러는 실행하지 않는다."""

    job_type = "A1_PG_SUBMISSION_TEST"
    monkeypatch.setitem(job_engine._handlers, job_type, unused_handler)
    deliveries: list[tuple[list[str], str]] = []
    delivery_lock = Lock()

    def record_delivery(*, args: list[str], task_id: str) -> None:
        with delivery_lock:
            deliveries.append((args, task_id))

    monkeypatch.setattr(execute_job, "apply_async", record_delivery)
    token = uuid4().hex
    application_names = [f"kavad_a1_{token}_{index}" for index in range(2)]
    start = Barrier(3, timeout=_WAIT_TIMEOUT_SECONDS)
    connections: Queue[tuple[str, int]] = Queue()
    outcomes: Queue[tuple[str, str]] = Queue()
    errors: Queue[BaseException] = Queue()

    def submit(application_name: str) -> None:
        try:
            # 스레드 사이에서 Session·Connection을 공유하지 않는다.
            with sessions() as db:
                db.execute(text("SELECT set_config('application_name', :name, false)"),
                           {"name": application_name})
                pid = db.scalar(text("SELECT pg_backend_pid()"))
                assert isinstance(pid, int)
                connections.put((application_name, pid))
                start.wait()
                try:
                    accepted = job_engine.enqueue(db, run_id, job_type, {"public_benchmark": "1UBQ"})
                    outcomes.put(("accepted", accepted.id))
                except JobConflictError as conflict:
                    assert not db.in_transaction()
                    outcomes.put(("conflict", conflict.active_job_id))
        except BaseException as error:
            errors.put(error)

    threads = [Thread(target=submit, args=(name,), name=name) for name in application_names]
    holder: Session = sessions()
    started: list[Thread] = []
    try:
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        holder.execute(select(AnalysisRun.id).where(AnalysisRun.id == run_id).with_for_update()).scalar_one()
        for thread in threads:
            thread.start()
            started.append(thread)
        start.wait()
        worker_pids = dict(connections.get_nowait() for _ in range(2))
        assert len(set(worker_pids.values())) == 2
        assert holder_pid not in worker_pids.values()

        deadline = time.monotonic() + _WAIT_TIMEOUT_SECONDS
        observed: dict[str, int] = {}
        # AUTOCOMMIT 관측 연결은 pg_stat_activity의 트랜잭션별 스냅샷을 재사용하지 않는다.
        with sandbox.admin.connect() as observer:
            while time.monotonic() < deadline:
                activity = observer.execute(text("""SELECT pid, application_name, state,
                        wait_event_type, query
                    FROM pg_stat_activity
                    WHERE datname = :database_name
                      AND application_name IN (:first, :second)"""),
                    {"database_name": sandbox.database_name,
                     "first": application_names[0], "second": application_names[1]}).mappings().all()
                observed = {
                    row["application_name"]: row["pid"] for row in activity
                    if row["state"] == "active" and row["wait_event_type"] == "Lock"
                    and "FOR UPDATE" in row["query"].upper() and "analysis_run" in row["query"]
                }
                if observed == worker_pids:
                    break
                if not errors.empty():
                    break
                time.sleep(0.025)
        assert observed == worker_pids, "서로 다른 두 연결의 분석 회차 FOR UPDATE 잠금 대기를 관측하지 못했습니다."
        assert outcomes.empty() and deliveries == []
        holder.rollback()
        deadline = time.monotonic() + _JOIN_TIMEOUT_SECONDS
        for thread in started:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        assert not any(thread.is_alive() for thread in started), "제출 스레드 종료 시간 초과"
        assert errors.empty(), f"제출 스레드 실패: {list(errors.queue)!r}"
        results = [outcomes.get_nowait() for _ in range(outcomes.qsize())]
        assert sorted(kind for kind, _ in results) == ["accepted", "conflict"]
        accepted_id = next(job_id for kind, job_id in results if kind == "accepted")
        assert {job_id for _, job_id in results} == {accepted_id}
        with sessions() as db:
            saved = db.scalars(select(Job)).all()
            assert len(saved) == 1
            assert (saved[0].id, saved[0].run_id, saved[0].job_type, saved[0].status) == (
                accepted_id, run_id, job_type, "QUEUED")
        assert deliveries == []
        assert job_engine.dispatch_pending(accepted_id, session_factory=sessions) == 1
        assert deliveries == [([accepted_id], accepted_id)]
    finally:
        # 관측·assert 실패 시에도 부모 잠금과 Barrier를 먼저 풀고 스레드를 회수한다.
        start.abort()
        try:
            holder.rollback()
        finally:
            try:
                holder.close()
            finally:
                try:
                    if any(thread.is_alive() for thread in started):
                        sandbox.terminate_connections()
                finally:
                    deadline = time.monotonic() + _JOIN_TIMEOUT_SECONDS
                    for thread in started:
                        thread.join(timeout=max(0.0, deadline - time.monotonic()))
                    assert not any(thread.is_alive() for thread in started), "임시 DB 종료 후에도 제출 스레드가 남았습니다."
