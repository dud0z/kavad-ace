"""독립 DB에서 운영 종료 근거·감사·예약 반환의 원자성을 검증한다."""
from collections.abc import Iterator
from copy import deepcopy
from datetime import timedelta
from io import BytesIO, StringIO
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from database import Base
from models import AnalysisRun, AuditEvent, Job, JobExecution, PathogenProfile, Project, ResourceDevice, ResourcePool, ResourceReservation, utcnow
from scripts.worker_recovery import MAX_INPUT, read_proof
from services import job_execution, resources, worker_recovery as recovery

CONTAINER = "a" * 64
TOKEN = "b" * 32
MACHINE = "c" * 32
BOOT = "11111111-1111-1111-1111-111111111111"
NEW_BOOT = "22222222-2222-2222-2222-222222222222"
GIB = 1024**3


@pytest.fixture
def recovery_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in (resources, job_execution, recovery):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    monkeypatch.setattr(job_execution, "cleanup_scratch", lambda *_args: True)
    monkeypatch.setattr(job_execution, "release_upload_reservation", lambda *_args: True)
    with sessions() as db:
        profile = PathogenProfile(name="공개 회복 검증", code="RECOVERY-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="회복 장부", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
        db.add(run)
        db.flush()
        db.add(Job(id="recovery-job", run_id=run.id, job_type="TEST", status="SUCCEEDED", result_json={"committed": True}))
        db.add(ResourcePool(ram_capacity_bytes=3 * GIB, ram_reserved_bytes=GIB, slot_capacity=2, slots_reserved=1,
            grades_json={"small": GIB}, default_grade="small", paused=True))
        db.flush()
        started = utcnow() - timedelta(minutes=2)
        db.add(JobExecution(job_id="recovery-job", attempt_token=TOKEN, worker_instance="recovery-instance", state="UNVERIFIED",
            exit_code=-9, started_at=started, identity_json={"container_hostname": CONTAINER[:12], "host_machine_id": MACHINE,
                                                          "host_boot_id": BOOT}))
        db.add(ResourceReservation(job_id="recovery-job", pool_id="default", ram_grade="small", ram_bytes=GIB,
            gpu_required=False, resolved_platform="CPU", policy_version=1, state="HELD", attempt_token=TOKEN, reserved_at=started))
        db.commit()
    try:
        yield sessions
    finally:
        engine.dispose()


def receipt() -> dict[str, Any]:
    description = recovery.describe("recovery-job")
    started = recovery.timestamp(description["started_at"])
    return {"version": 1, "kind": "CONTAINER_CGROUP_EMPTY", "job_id": description["job_id"], "attempt_token": TOKEN,
        "started_at": description["started_at"], "worker_instance": description["worker_instance"],
        "identity": description["identity"], "project": "recovery-project", "host_boot_id": BOOT,
        "host_machine_id": MACHINE, "checked_at": recovery.stamp(utcnow()),
        "worker": {"id": CONTAINER, "hostname": CONTAINER[:12], "project": "recovery-project", "service": "worker",
            "created_at": recovery.stamp(started - timedelta(minutes=1)), "finished_at": recovery.stamp(started + timedelta(minutes=1)),
            "status": "exited", "pid": 0, "running": False, "paused": False, "restarting": False,
            "safe_topology": True, "cgroup_driver": "systemd", "cgroup_state": "EMPTY",
            "cgroup_path": f"/sys/fs/cgroup/system.slice/docker-{CONTAINER}.scope"}}


def assert_held(sessions: sessionmaker[Session]) -> None:
    with sessions() as db:
        execution, reservation = db.get(JobExecution, "recovery-job"), db.get(ResourceReservation, "recovery-job")
        pool = db.get(ResourcePool, "default")
        assert execution is not None and reservation is not None and pool is not None
        assert execution.state == "UNVERIFIED" and execution.ended_at is None
        assert reservation.state == "HELD" and reservation.released_at is None
        assert (pool.ram_reserved_bytes, pool.slots_reserved) == (GIB, 1)
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_describe_is_read_only_and_apply_preserves_success_and_releases_once(recovery_db: sessionmaker[Session]) -> None:
    proof = receipt()
    assert recovery.describe("recovery-job")["pool_paused"] is True
    assert_held(recovery_db)
    for _ in range(2):
        result = recovery.apply_proof(proof)
        assert result["state"] == "EXITED" and result["reservation_state"] == "RELEASED"
    with recovery_db() as db:
        job, execution = db.get(Job, "recovery-job"), db.get(JobExecution, "recovery-job")
        pool = db.get(ResourcePool, "default")
        assert job is not None and execution is not None and pool is not None
        assert job.status == "SUCCEEDED" and job.result_json == {"committed": True}
        assert execution.exit_code == -9 and execution.ended_at is not None
        assert execution.result_json["host_recovery"]["kind"] == "CONTAINER_CGROUP_EMPTY"
        assert (pool.ram_reserved_bytes, pool.slots_reserved) == (0, 0)
        audits = db.scalars(select(AuditEvent)).all()
        assert len(audits) == 1 and audits[0].method == "CLI" and audits[0].user_id is None
        assert audits[0].username == "운영CLI" and audits[0].target_json["job_id"] == job.id


@pytest.mark.parametrize("change", ["token", "identity", "host", "stale", "future", "alive", "parent", "project", "time", "state"])
def test_ambiguous_or_stale_receipts_never_release(recovery_db: sessionmaker[Session], change: str) -> None:
    proof = deepcopy(receipt())
    if change == "token":
        proof["attempt_token"] = "f" * 32
    elif change == "identity":
        proof["identity"]["container_hostname"] = "d" * 12
    elif change == "host":
        proof["host_machine_id"] = "d" * 32
    elif change == "stale":
        proof["checked_at"] = recovery.stamp(utcnow() - timedelta(seconds=61))
    elif change == "future":
        proof["checked_at"] = recovery.stamp(utcnow() + timedelta(seconds=10))
    elif change == "alive":
        proof["worker"]["running"] = True
    elif change == "parent":
        proof["worker"]["cgroup_path"] = "/sys/fs/cgroup/custom/scope"
    elif change == "project":
        proof["worker"]["project"] = "other-project"
    elif change == "time":
        proof["worker"]["finished_at"] = recovery.stamp(utcnow() - timedelta(days=1))
    else:
        proof["worker"]["cgroup_state"] = "POPULATED"
    with pytest.raises(recovery.RecoveryRefused):
        recovery.apply_proof(proof)
    assert_held(recovery_db)


def test_pool_pause_and_gpu_disable_are_rechecked_under_same_transaction(recovery_db: sessionmaker[Session]) -> None:
    proof = receipt()
    with recovery_db() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        pool.paused = False
        db.commit()
    with pytest.raises(recovery.RecoveryRefused):
        recovery.apply_proof(proof)
    assert_held(recovery_db)
    with recovery_db() as db:
        pool = db.get(ResourcePool, "default")
        reservation = db.get(ResourceReservation, "recovery-job")
        assert pool is not None and reservation is not None
        pool.paused = True
        db.add(ResourceDevice(uuid="GPU-recovery-test", pool_id="default", name="계약 장치", enabled=True, reserved_slots=1))
        db.flush()
        reservation.gpu_required, reservation.resolved_platform, reservation.gpu_uuid = True, "CUDA", "GPU-recovery-test"
        db.commit()
    with pytest.raises(recovery.RecoveryRefused):
        recovery.apply_proof(proof)
    assert_held(recovery_db)
    with recovery_db() as db:
        device = db.get(ResourceDevice, "GPU-recovery-test")
        assert device is not None
        device.enabled = False
        db.commit()
    recovery.apply_proof(proof)
    with recovery_db() as db:
        device = db.get(ResourceDevice, "GPU-recovery-test")
        assert device is not None and device.reserved_slots == 0 and device.enabled is False


def test_audit_failure_rolls_back_exit_and_all_resource_counters(recovery_db: sessionmaker[Session]) -> None:
    def unavailable_audit(_mapper, _connection, _row):
        raise RuntimeError("검증용 감사 저장 실패")

    event.listen(AuditEvent, "before_insert", unavailable_audit)
    try:
        with pytest.raises(RuntimeError, match="감사 저장 실패"):
            recovery.apply_proof(receipt())
    finally:
        event.remove(AuditEvent, "before_insert", unavailable_audit)
    assert_held(recovery_db)


def test_reboot_requires_recorded_same_host_machine_id(recovery_db: sessionmaker[Session]) -> None:
    proof = receipt()
    proof.update(kind="HOST_REBOOT", worker=None, host_boot_id=NEW_BOOT)
    with recovery_db() as db:
        execution = db.get(JobExecution, "recovery-job")
        assert execution is not None
        execution.identity_json = {**execution.identity_json, "host_machine_id": None}
        db.commit()
    proof["identity"]["host_machine_id"] = None
    with pytest.raises(recovery.RecoveryRefused):
        recovery.apply_proof(proof)
    assert_held(recovery_db)
    with recovery_db() as db:
        execution = db.get(JobExecution, "recovery-job")
        assert execution is not None
        execution.identity_json = {**execution.identity_json, "host_machine_id": MACHINE}
        db.commit()
    proof["identity"]["host_machine_id"] = MACHINE
    assert recovery.apply_proof(proof)["state"] == "EXITED"


def test_running_execution_cannot_use_private_host_recovery(recovery_db: sessionmaker[Session]) -> None:
    proof = receipt()
    with recovery_db() as db:
        execution = db.get(JobExecution, "recovery-job")
        assert execution is not None
        execution.state = "RUNNING"
        db.commit()
    with pytest.raises(recovery.RecoveryRefused):
        recovery.apply_proof(proof)
    with recovery_db() as db:
        execution, reservation = db.get(JobExecution, "recovery-job"), db.get(ResourceReservation, "recovery-job")
        assert execution is not None and reservation is not None
        assert execution.state == "RUNNING" and reservation.state == "HELD"
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_claim_adds_local_container_metadata_without_trusting_caller_values(
    recovery_db: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:
    with recovery_db() as db:
        execution = db.get(JobExecution, "recovery-job")
        reservation, pool, job = db.get(ResourceReservation, "recovery-job"), db.get(ResourcePool, "default"), db.get(Job, "recovery-job")
        assert execution is not None and reservation is not None and pool is not None and job is not None
        db.delete(execution)
        job.status, reservation.attempt_token = "QUEUED", None
        pool.runtime_json = {"state": "KNOWN", "runtime_supported": True, "memory_limit_bytes": 8 * GIB,
            "concurrency": 2, "instance": "recovery-instance", "observed_at": recovery.stamp(utcnow())}
        db.commit()
    monkeypatch.setattr(recovery, "claim_host_identity", lambda: {"container_hostname": CONTAINER[:12], "host_machine_id": None})
    token = job_execution.claim_execution("recovery-job", "계약 워커", {
        "worker_instance": "recovery-instance", "host_boot_id": BOOT,
        "container_hostname": "caller-value", "host_machine_id": "caller-value",
    }, {"ram_limit_bytes": GIB})
    assert token is not None
    with recovery_db() as db:
        execution = db.get(JobExecution, "recovery-job")
        assert execution is not None
        assert execution.identity_json["container_hostname"] == CONTAINER[:12]
        assert execution.identity_json["host_machine_id"] is None


@pytest.mark.parametrize("content", [MACHINE, "invalid", "", MACHINE + " " * 100])
def test_claim_host_id_is_optional_and_strictly_formatted(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    monkeypatch.setattr(recovery, "Path", lambda _path: SimpleNamespace(open=lambda **_kwargs: StringIO(content)))
    monkeypatch.setattr(recovery, "socket", SimpleNamespace(gethostname=lambda: CONTAINER[:12]))
    result = recovery.claim_host_identity()
    assert result == {"container_hostname": CONTAINER[:12], "host_machine_id": MACHINE if content == MACHINE else None}


@pytest.mark.parametrize("raw", [b"[]", b"invalid", b"{}" * (MAX_INPUT // 2 + 1)])
def test_private_json_input_rejects_invalid_or_oversized_receipts(raw: bytes) -> None:
    stream = BytesIO(raw)
    with pytest.raises(recovery.RecoveryRefused):
        read_proof(stream)
    assert stream.tell() <= MAX_INPUT + 1
