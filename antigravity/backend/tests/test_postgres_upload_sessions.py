"""독립 PostgreSQL DB에서 설치별 전송 예약 경합과 실제 백업 거부 SQL을 검증한다."""
from pathlib import Path
from queue import Queue
import re
from threading import Barrier, Thread
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from config import settings
from models import AnalysisRun, Job, PathogenProfile, Project, UploadFile
from schemas import UploadSessionCreate
from services import upload_sessions
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


_MIB = 1024 ** 2
_WAIT_SECONDS = 10
_JOIN_SECONDS = 20


def _seed_runs(sessions: sessionmaker[Session], count: int = 1) -> list[int]:
    with sessions() as db:
        profile = PathogenProfile(name="전송 메타데이터 검증", code="A2-PG-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="설치별 임시 저장 예약 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        runs = [AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"},
                            parameters_json={}) for _ in range(count)]
        db.add_all(runs)
        db.commit()
        return [run.id for run in runs]


def test_cross_run_admission_serializes_on_observed_installation_pool_lock(
    postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    sandbox = postgres_sandbox
    sessions = sessionmaker(bind=sandbox.engine, autoflush=False, expire_on_commit=False)
    run_ids = _seed_runs(sessions, count=2)
    assert len(set(run_ids)) == 2
    monkeypatch.setattr(settings, "UPLOAD_STAGING_DIR", tmp_path)
    monkeypatch.setattr(settings, "UPLOAD_STAGING_BUDGET_MB", 3)
    monkeypatch.setattr(settings, "UPLOAD_INDEX_BUDGET_MB", 1)
    monkeypatch.setattr(settings, "UPLOAD_MIN_FREE_MB", 0)
    monkeypatch.setattr(upload_sessions.shutil, "disk_usage", lambda _path: SimpleNamespace(free=100 * _MIB))
    token = uuid4().hex
    names = [f"kavad_a2_{token}_{index}" for index in range(2)]
    start = Barrier(3, timeout=_WAIT_SECONDS)
    connections: Queue[tuple[str, int]] = Queue()
    outcomes: Queue[tuple[str, int, int]] = Queue()
    errors: Queue[BaseException] = Queue()

    def submit(name: str, run_id: int) -> None:
        try:
            # 각 회차는 다른 연결을 사용한다. 공통 풀 잠금만 두 요청의 예산 검사를 직렬화한다.
            with sessions() as db:
                db.execute(text("SELECT set_config('application_name', :name, false)"), {"name": name})
                pid = db.scalar(text("SELECT pg_backend_pid()"))
                assert isinstance(pid, int)
                connections.put((name, pid))
                start.wait()
                try:
                    upload = upload_sessions.create_session(db, run_id,
                        UploadSessionCreate(original_name="public.fasta", size_bytes=_MIB))
                    outcomes.put(("accepted", run_id, upload.id))
                except HTTPException as error:
                    db.rollback()
                    outcomes.put(("rejected", run_id, error.status_code))
        except BaseException as error:
            errors.put(error)

    threads = [Thread(target=submit, args=(name, run_id), name=name) for name, run_id in zip(names, run_ids)]
    holder = sessions()
    started: list[Thread] = []
    try:
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        holder.execute(text("SELECT pg_advisory_xact_lock(:pool)"), {"pool": upload_sessions._POOL_LOCK})
        for thread in threads:
            thread.start()
            started.append(thread)
        start.wait()
        worker_pids = dict(connections.get_nowait() for _ in range(2))
        assert len(set(worker_pids.values())) == 2
        assert holder_pid not in worker_pids.values()
        observed: dict[str, int] = {}
        deadline = time.monotonic() + _WAIT_SECONDS
        with sandbox.admin.connect() as observer:
            while time.monotonic() < deadline:
                activity = observer.execute(text("""SELECT pid, application_name, state,
                        wait_event_type, wait_event, query, pg_blocking_pids(pid) AS blockers
                    FROM pg_stat_activity
                    WHERE datname = :database_name AND application_name IN (:first, :second)"""),
                    {"database_name": sandbox.database_name, "first": names[0], "second": names[1]}).mappings().all()
                observed = {
                    row["application_name"]: row["pid"] for row in activity
                    if row["state"] == "active" and row["wait_event_type"] == "Lock"
                    and row["wait_event"] == "advisory" and "pg_advisory_xact_lock" in row["query"]
                    and holder_pid in row["blockers"]
                }
                if observed == worker_pids or not errors.empty():
                    break
                time.sleep(0.025)
        assert observed == worker_pids, "다른 두 회차가 설치 공통 advisory 잠금을 기다리는 상태를 관측하지 못했습니다."
        assert outcomes.empty()
        holder.rollback()
        deadline = time.monotonic() + _JOIN_SECONDS
        for thread in started:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        assert not any(thread.is_alive() for thread in started), "전송 세션 생성 스레드 종료 시간 초과"
        assert errors.empty(), f"전송 세션 생성 실패: {list(errors.queue)!r}"
        results = [outcomes.get_nowait() for _ in range(outcomes.qsize())]
        assert sorted(kind for kind, _, _ in results) == ["accepted", "rejected"]
        accepted = next(result for result in results if result[0] == "accepted")
        rejected = next(result for result in results if result[0] == "rejected")
        assert rejected[2] == 507 and accepted[1] != rejected[1]
        with sessions() as db:
            saved = db.scalars(select(UploadFile)).all()
            assert len(saved) == 1
            assert (saved[0].run_id, saved[0].id) == accepted[1:]
            assert upload_sessions.transfer(saved[0])["reserved_bytes"] == 2 * _MIB
            reserved = db.scalar(text("""SELECT coalesce(sum(
                    (validation_report_json->'transfer'->>'reserved_bytes')::bigint), 0)
                FROM upload_file WHERE validation_status IS DISTINCT FROM 'DISCARDED'"""))
            assert reserved == 2 * _MIB <= settings.UPLOAD_STAGING_BUDGET_MB * _MIB
        assert list(tmp_path.iterdir()) == []
    finally:
        # 관측 실패 시에도 부모 잠금을 해제하고 이번 임시 DB 연결만 종료해 스레드를 회수한다.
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
                    deadline = time.monotonic() + _JOIN_SECONDS
                    for thread in started:
                        thread.join(timeout=max(0.0, deadline - time.monotonic()))
                    assert not any(thread.is_alive() for thread in started), "임시 DB 종료 후 전송 스레드가 남았습니다."


def _backup_gate() -> str:
    sql = (Path(__file__).resolve().parents[3] / "scripts" / "backup_snapshot.sql").read_text(encoding="utf-8")
    # 운영 스크립트의 첫 DO 블록을 그대로 실행해 테이블 잠금과 두 거부 조건을 함께 확인한다.
    gate = re.search(r"DO \$\$.*?END \$\$;", sql, re.DOTALL)
    assert gate is not None
    return gate[0]


@pytest.mark.parametrize("status,state,checksum,rejected", [
    ("PENDING", "RECEIVING", "", True),
    ("PENDING", "RECEIVING", "a" * 64, True),
    ("PENDING", "SEALED", "", True),
    ("PENDING", "SEALED", "a" * 64, True),
    ("FAILED", "FAILED", "", True),
    ("COMMITTED", "COMMITTED", "a" * 64, False),
    ("DISCARDED", "RECEIVING", "", False),
    ("VALIDATED", None, "a" * 64, False),
])
def test_backup_sql_refuses_unfinished_transfer_and_preserves_completed_uploads(
    postgres_sandbox: PostgresSandbox, status: str, state: str | None, checksum: str, rejected: bool,
) -> None:
    sandbox = postgres_sandbox
    sessions = sessionmaker(bind=sandbox.engine, autoflush=False, expire_on_commit=False)
    run_id = _seed_runs(sessions)[0]
    with sessions() as db:
        db.add(UploadFile(run_id=run_id, original_name="public.fasta",
            saved_path="/app/storage/uploads/session-marker.fasta", sha256=checksum,
            validation_status=status, validation_report_json={"transfer": {"state": state}} if state else {}))
        db.commit()
    with sandbox.engine.connect() as connection:
        if rejected:
            with pytest.raises(DBAPIError) as failure:
                connection.execute(text(_backup_gate()))
            assert getattr(failure.value.orig, "sqlstate", None) == "P0001"
            assert "완료되지 않은 업로드 전송 세션" in str(failure.value.orig)
            assert "폐기" in str(failure.value.orig)
        else:
            connection.execute(text(_backup_gate()))
        connection.rollback()


@pytest.mark.parametrize("status", ["QUEUED", "RUNNING", "CANCEL_REQUESTED"])
def test_backup_sql_refuses_active_jobs_without_transfer_sessions(
    postgres_sandbox: PostgresSandbox, status: str,
) -> None:
    sandbox = postgres_sandbox
    sessions = sessionmaker(bind=sandbox.engine, autoflush=False, expire_on_commit=False)
    run_id = _seed_runs(sessions)[0]
    with sessions() as db:
        db.add(Job(id=uuid4().hex, run_id=run_id, job_type="UPLOAD_VALIDATE", status=status))
        db.commit()
        assert db.query(UploadFile).count() == 0
    with sandbox.engine.connect() as connection:
        with pytest.raises(DBAPIError) as failure:
            connection.execute(text(_backup_gate()))
        assert getattr(failure.value.orig, "sqlstate", None) == "P0001"
        assert "진행 중인 작업이 있어 백업할 수 없습니다" in str(failure.value.orig)
        connection.rollback()
