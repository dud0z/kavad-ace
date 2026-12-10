"""실제 PG의 운영 회복·감사 원자성과 같은 정책 버전의 등급 추가 경합을 검증한다."""
from datetime import timedelta
from queue import Queue
from threading import Barrier, Thread
import time
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from config import settings
from models import AnalysisRun, AuditEvent, Job, JobExecution, PathogenProfile, Project, ResourceDevice, ResourcePool, ResourceReservation, utcnow
from services import job_execution, resources, worker_recovery as recovery
from services.resource_policy import add_ram_grade
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox
from tests.test_worker_recovery import BOOT, CONTAINER, GIB, MACHINE, TOKEN, receipt

GPU = "GPU-00000000-0000-0000-0000-000000000001"


@pytest.fixture
def pg_operations(postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch) -> sessionmaker[Session]:
    sessions = sessionmaker(bind=postgres_sandbox.engine, autoflush=False, expire_on_commit=False)
    for module in (resources, job_execution, recovery):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    monkeypatch.setattr(job_execution, "cleanup_scratch", lambda *_args: True)
    monkeypatch.setattr(job_execution, "release_upload_reservation", lambda *_args: True)
    with sessions() as db:
        profile = PathogenProfile(name="공개 PG 운영 회복", code="PG-OPERATIONS-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="PG 회복·정책 경합", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
        db.add(run)
        db.add(ResourcePool(id="default", ram_capacity_bytes=8 * GIB, ram_reserved_bytes=GIB,
            slot_capacity=4, slots_reserved=1, grades_json={"small": GIB, "standard": 2 * GIB},
            default_grade="standard", paused=True, policy_version=7))
        db.flush()
        db.add(Job(id="recovery-job", run_id=run.id, job_type="TEST", status="SUCCEEDED",
                   result_json={"committed": True}, progress=100))
        db.add(ResourceDevice(uuid=GPU, pool_id="default", name="계약 검증 장치", enabled=False, reserved_slots=1))
        db.flush()
        started = utcnow() - timedelta(minutes=2)
        db.add(JobExecution(job_id="recovery-job", attempt_token=TOKEN, worker_instance="recovery-instance",
            state="UNVERIFIED", exit_code=-9, started_at=started,
            identity_json={"container_hostname": CONTAINER[:12], "host_machine_id": MACHINE, "host_boot_id": BOOT}))
        db.add(ResourceReservation(job_id="recovery-job", pool_id="default", ram_grade="small", ram_bytes=GIB,
            gpu_required=True, gpu_uuid=GPU, resolved_platform="CUDA", policy_version=7,
            state="HELD", attempt_token=TOKEN, reserved_at=started))
        db.commit()
    return sessions


def test_postgres_recovery_audit_failure_rolls_back_exit_and_every_counter(
    postgres_sandbox: PostgresSandbox, pg_operations: sessionmaker[Session],
) -> None:
    with postgres_sandbox.engine.begin() as connection:
        # fixture가 이번 시험에 생성한 DB에서만 실패 주입용 DDL을 실행한다.
        assert connection.scalar(text("SELECT current_database()")) == postgres_sandbox.database_name
        connection.exec_driver_sql("""CREATE FUNCTION reject_recovery_audit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.route = 'private/worker-recovery' THEN
                    RAISE EXCEPTION '검증용 회복 감사 insert 거부' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END $$""")
        connection.exec_driver_sql("""CREATE TRIGGER reject_recovery_audit
            BEFORE INSERT ON audit_event FOR EACH ROW EXECUTE FUNCTION reject_recovery_audit()""")
    with pytest.raises(DBAPIError) as error:
        recovery.apply_proof(receipt())
    assert getattr(error.value.orig, "sqlstate", None) == "23514"
    with pg_operations() as db:
        job, execution = db.get(Job, "recovery-job"), db.get(JobExecution, "recovery-job")
        reservation, pool = db.get(ResourceReservation, "recovery-job"), db.get(ResourcePool, "default")
        device = db.get(ResourceDevice, GPU)
        assert job is not None and execution is not None and reservation is not None and pool is not None and device is not None
        assert job.status == "SUCCEEDED" and job.result_json == {"committed": True}
        assert execution.state == "UNVERIFIED" and execution.ended_at is None
        assert "host_recovery" not in execution.result_json
        assert reservation.state == "HELD" and reservation.released_at is None and reservation.attempt_token == TOKEN
        assert (pool.ram_reserved_bytes, pool.slots_reserved, device.reserved_slots) == (GIB, 1, 1)
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_postgres_recovery_returns_gpu_capacity_once_and_preserves_committed_success(
    pg_operations: sessionmaker[Session],
) -> None:
    proof = receipt()
    for _ in range(2):
        result = recovery.apply_proof(proof)
        assert result["state"] == "EXITED" and result["reservation_state"] == "RELEASED"
    with pg_operations() as db:
        job, execution = db.get(Job, "recovery-job"), db.get(JobExecution, "recovery-job")
        reservation, pool = db.get(ResourceReservation, "recovery-job"), db.get(ResourcePool, "default")
        device = db.get(ResourceDevice, GPU)
        assert job is not None and execution is not None and reservation is not None and pool is not None and device is not None
        assert job.status == "SUCCEEDED" and job.result_json == {"committed": True}
        assert execution.state == "EXITED" and execution.ended_at is not None and execution.exit_code == -9
        assert reservation.state == "RELEASED" and reservation.released_at is not None and reservation.attempt_token == TOKEN
        assert (pool.ram_reserved_bytes, pool.slots_reserved, device.reserved_slots) == (0, 0, 0)
        assert pool.paused is True and device.enabled is False
        audit = db.scalars(select(AuditEvent)).one()
        assert audit.method == "CLI" and audit.user_id is None and audit.username == "운영CLI"
        assert audit.route == "private/worker-recovery" and audit.target_json["job_id"] == job.id


def test_postgres_two_connections_add_one_grade_for_same_expected_version(
    postgres_sandbox: PostgresSandbox, pg_operations: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = pg_operations
    monkeypatch.setattr(settings, "RESOURCE_REQUEST_LOCK_TIMEOUT_MS", 10000)
    names = [f"ram_grade_{uuid4().hex}_{index}" for index in range(2)]
    grades = ["xlarge_a", "xlarge_b"]
    pids: Queue[tuple[str, int]] = Queue()
    results: Queue[tuple[str, str, str]] = Queue()
    errors: Queue[BaseException] = Queue()
    start = Barrier(3, timeout=10)

    def add(index: int) -> None:
        try:
            with sessions() as db:
                db.execute(text("SELECT set_config('application_name', :name, false)"), {"name": names[index]})
                pid = db.scalar(text("SELECT pg_backend_pid()"))
                assert isinstance(pid, int)
                pids.put((names[index], pid))
                start.wait()
                try:
                    accepted = add_ram_grade(db, grades[index], 4096, 7, make_default=True)
                    assert accepted["policy_version"] == 8
                    results.put(("accepted", grades[index], ""))
                except ValueError as conflict:
                    db.rollback()
                    results.put(("conflict", grades[index], str(conflict)))
        except BaseException as error:
            errors.put(error)

    holder = sessions()
    threads = [Thread(target=add, args=(index,), name=names[index], daemon=True) for index in range(2)]
    started: list[Thread] = []
    try:
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        resources.lock_resources(holder)
        for thread in threads:
            thread.start()
            started.append(thread)
        start.wait()
        expected = dict(pids.get(timeout=10) for _ in threads)
        assert set(expected) == set(names) and len(set(expected.values())) == 2 and holder_pid not in expected.values()
        observed: dict[str, int] = {}
        deadline = time.monotonic() + 8
        with postgres_sandbox.admin.connect() as observer:
            while time.monotonic() < deadline:
                rows = observer.execute(text("""SELECT pid,application_name,wait_event_type,query
                    FROM pg_stat_activity WHERE datname=:database_name AND application_name IN (:first,:second)"""),
                    {"database_name": postgres_sandbox.database_name, "first": names[0], "second": names[1]}).mappings().all()
                observed = {row["application_name"]: row["pid"] for row in rows
                    if row["wait_event_type"] == "Lock" and "pg_advisory_xact_lock" in row["query"]}
                if observed == expected or not errors.empty():
                    break
                time.sleep(0.02)
        assert errors.empty(), f"등급 변경 연결 실패: {list(errors.queue)!r}"
        assert observed == expected and results.empty(), "서로 다른 두 연결의 정책 변경 잠금 대기를 관측하지 못했습니다."
        holder.rollback()
        deadline = time.monotonic() + 20
        for thread in started:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        assert not any(thread.is_alive() for thread in started)
        assert errors.empty(), f"등급 변경 경합 실패: {list(errors.queue)!r}"
        outcomes = [results.get_nowait() for _ in threads]
        assert sorted(item[0] for item in outcomes) == ["accepted", "conflict"]
        winner = next(item[1] for item in outcomes if item[0] == "accepted")
        assert "정책 버전" in next(item[2] for item in outcomes if item[0] == "conflict")
        with sessions() as db:
            pool, reservation = db.get(ResourcePool, "default"), db.get(ResourceReservation, "recovery-job")
            assert pool is not None and reservation is not None
            assert pool.policy_version == 8 and pool.default_grade == winner
            assert pool.grades_json == {"small": GIB, "standard": 2 * GIB, winner: 4 * GIB}
            assert (pool.ram_reserved_bytes, pool.slots_reserved) == (GIB, 1)
            assert (reservation.ram_grade, reservation.ram_bytes, reservation.policy_version) == ("small", GIB, 7)
            audit = db.scalars(select(AuditEvent)).one()
            assert audit.route == "resource/add-ram-grade" and audit.target_json["action"] == "add_ram_grade"
            assert audit.target_json["before"]["policy_version"] == 7 and audit.target_json["after"]["policy_version"] == 8
            assert audit.target_json["after"]["default_grade"] == winner
    finally:
        start.abort()
        try:
            holder.rollback()
        finally:
            holder.close()
            if any(thread.is_alive() for thread in started):
                postgres_sandbox.terminate_connections()
            deadline = time.monotonic() + 20
            for thread in started:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            assert not any(thread.is_alive() for thread in started), "정리 후에도 등급 변경 스레드가 남았습니다."
