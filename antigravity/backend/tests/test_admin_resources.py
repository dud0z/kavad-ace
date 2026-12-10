"""격리 SQLite에서 관리자 정책 API의 권한·상태·원자적 감사 계약을 검사한다."""
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from config import settings
from database import Base, SessionLocal, get_db
from main import app
from models import (
    AnalysisRun, AppUser, AuditEvent, Job, JobExecution, PathogenProfile, Project,
    ResourceDevice, ResourcePool, ResourceReservation, utcnow,
)


GIB = 1024 ** 3
DEVICE = "GPU-11111111-1111-1111-1111-111111111111"
HELD_JOB = "ADMIN-RESOURCE-GPU-HELD"
GRADES = {"small": GIB, "medium": 2 * GIB, "large": 16 * GIB}


@dataclass
class ResourceCase:
    sessions: sessionmaker[Session]
    admin_id: int


def _payload(**changes: Any) -> dict[str, Any]:
    return {"expected_version": 7, "ram_capacity_bytes": 6 * GIB, "slot_capacity": 4, **changes}


def _known_worker() -> dict[str, Any]:
    return {"state": "KNOWN", "runtime_supported": True, "memory_limit_bytes": 8 * GIB,
            "memory_current_bytes": 3 * GIB, "concurrency": 4, "observed_at": utcnow().isoformat() + "Z"}


@pytest.fixture
def resource_case(client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ResourceCase]:
    # 인증은 기존 client의 실제 세션을 사용하고 정책 장부만 검사별 DB로 분리한다.
    with SessionLocal() as db:
        admin = db.query(AppUser).filter_by(username="test-admin").one()
        admin_fields: dict[str, Any] = {"id": admin.id, "username": admin.username, "password_hash": admin.password_hash,
                                       "role": admin.role, "active": admin.active}
    engine = create_engine(f"sqlite:///{(tmp_path / 'admin-resources.db').as_posix()}",
                           connect_args={"check_same_thread": False})

    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    event.listen(engine, "connect", foreign_keys)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(settings, "RESOURCE_WORKER_HEADROOM_MB", 1024)
    now = utcnow()
    with sessions() as db:
        db.add(AppUser(**admin_fields))
        db.add(PathogenProfile(id=1, name="관리자 자원 검사", code="RESOURCE-TEST", target_protein="공개 벤치마크"))
        db.flush()
        db.add(Project(id=1, name="정책 검사 프로젝트", pathogen_profile_id=1, owner_user_id=admin_fields["id"]))
        db.flush()
        db.add(AnalysisRun(id=1, project_id=1, profile_snapshot_json={}, parameters_json={}))
        db.add(ResourcePool(id="default", ram_capacity_bytes=4 * GIB, ram_reserved_bytes=2 * GIB,
            slot_capacity=3, slots_reserved=2, grades_json=dict(GRADES), default_grade="small",
            paused=False, policy_version=7, runtime_json=_known_worker()))
        db.flush()
        db.add(ResourceDevice(uuid=DEVICE, pool_id="default", name="검증용 GPU", enabled=True,
            reserved_slots=1, observed_at=now, telemetry_json={"telemetry_state": "KNOWN",
                "vram_total_bytes": 8 * GIB, "vram_used_bytes": GIB}))
        for job_id, status in [(HELD_JOB, "FAILED"), ("ADMIN-RESOURCE-CPU-HELD", "RUNNING"),
                               ("ADMIN-RESOURCE-RAM-WAIT", "QUEUED"), ("ADMIN-RESOURCE-TOO-LARGE", "QUEUED"),
                               ("ADMIN-RESOURCE-UNKNOWN-WAIT", "QUEUED")]:
            db.add(Job(id=job_id, run_id=1, job_type="DATA_IMPORT", status=status, params_json={}, result_json={}))
        db.flush()
        db.add(JobExecution(job_id=HELD_JOB, attempt_token="a" * 32, state="UNVERIFIED",
            worker_instance="admin-resource-test", identity_json={}, limits_json={}, result_json={}))
        for job_id, gpu in [(HELD_JOB, True), ("ADMIN-RESOURCE-CPU-HELD", False)]:
            db.add(ResourceReservation(job_id=job_id, pool_id="default", ram_grade="small", ram_bytes=GIB,
                gpu_required=gpu, resolved_platform="CUDA" if gpu else "CPU", policy_version=7, state="HELD",
                reserved_at=now, gpu_uuid=DEVICE if gpu else None, attempt_token="a" * 32 if gpu else None))
        for job_id, grade, state, reason in [
            ("ADMIN-RESOURCE-RAM-WAIT", "small", "WAITING", "WAITING_RAM"),
            ("ADMIN-RESOURCE-TOO-LARGE", "large", "UNRUNNABLE", "UNSCHEDULABLE"),
            ("ADMIN-RESOURCE-UNKNOWN-WAIT", "small", "WAITING", None),
        ]:
            db.add(ResourceReservation(job_id=job_id, pool_id="default", ram_grade=grade, ram_bytes=GRADES[grade],
                gpu_required=False, resolved_platform="CPU", policy_version=7, state=state,
                wait_reason=reason, reason_since=now if reason else None))
        db.commit()

    def policy_database():
        with sessions() as db:
            yield db

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = policy_database
    try:
        yield ResourceCase(sessions=sessions, admin_id=admin_fields["id"])
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def _unchanged(case: ResourceCase) -> None:
    with case.sessions() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        assert (pool.policy_version, pool.ram_capacity_bytes, pool.slot_capacity) == (7, 4 * GIB, 3)
        assert pool.grades_json == GRADES
        assert db.query(AuditEvent).count() == 0


def test_capacity_view_preserves_contract_and_unverified_reservations(client, resource_case):
    response = client.get("/api/admin/resources")
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"pool", "devices", "queue_counts", "storage"}
    pool = data["pool"]
    assert set(pool) == {"id", "ram_capacity_bytes", "ram_reserved_bytes", "slot_capacity", "slots_reserved",
                         "grades", "default_grade", "paused", "policy_version", "worker"}
    assert pool["ram_capacity_bytes"] == 4 * GIB and pool["ram_reserved_bytes"] == 2 * GIB
    assert pool["slot_capacity"] == 3 and pool["slots_reserved"] == 2
    assert pool["grades"] == [{"name": name, "ram_bytes": amount} for name, amount in GRADES.items()]
    assert pool["worker"]["state"] == "KNOWN" and pool["worker"]["memory_limit_bytes"] == 8 * GIB
    # 화면이 저장 가능한 최댓값(강제 상한 - 운영 여유)을 미리 계산할 수 있어야 한다.
    assert pool["worker"]["headroom_bytes"] == settings.RESOURCE_WORKER_HEADROOM_MB * 1024 ** 2
    device = data["devices"][0]
    assert set(device) == {"uuid", "name", "enabled", "reserved_slots", "telemetry_state", "observed_at",
                           "vram_total_bytes", "vram_used_bytes", "job_id"}
    assert device["job_id"] == HELD_JOB and device["reserved_slots"] == 1
    assert data["queue_counts"] == {"WAITING_RAM": 1, "UNSCHEDULABLE": 1, "UNKNOWN": 1}


def test_missing_observations_remain_null_instead_of_zero(client, resource_case):
    with resource_case.sessions() as db:
        pool, device = db.get(ResourcePool, "default"), db.get(ResourceDevice, DEVICE)
        assert pool is not None and device is not None
        pool.runtime_json = {}
        device.telemetry_json, device.observed_at = {}, None
        db.commit()
    data = client.get("/api/admin/resources").json()
    worker, device = data["pool"]["worker"], data["devices"][0]
    assert worker["state"] == "UNKNOWN" and worker["reason"] == "NO_WORKER_AVAILABLE"
    assert all(worker[key] is None for key in ("memory_limit_bytes", "memory_current_bytes", "concurrency", "observed_at"))
    assert device["telemetry_state"] == "UNKNOWN"
    assert device["vram_total_bytes"] is None and device["vram_used_bytes"] is None
    assert device["reserved_slots"] == 1 and device["job_id"] == HELD_JOB


def test_capacity_update_and_atomic_audit_share_one_transaction(client, resource_case):
    evidence = []

    def before_commit(session):
        dirty = [row for row in session.dirty if isinstance(row, ResourcePool)]
        audit = [row for row in session.new if isinstance(row, AuditEvent) and row.target_json.get("atomic_policy_event")]
        evidence.append((len(dirty), len(audit)))

    event.listen(resource_case.sessions.class_, "before_commit", before_commit)
    try:
        response = client.patch("/api/admin/resources/policy", json=_payload())
    finally:
        event.remove(resource_case.sessions.class_, "before_commit", before_commit)
    assert response.status_code == 200, response.text
    assert evidence == [(1, 1)]
    assert response.json()["pool"]["policy_version"] == 8
    with resource_case.sessions() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None and pool.grades_json == GRADES
        assert (pool.ram_capacity_bytes, pool.slot_capacity) == (6 * GIB, 4)
        audit = db.query(AuditEvent).one()
        assert audit.user_id == resource_case.admin_id
        assert audit.request_id == response.headers["X-Request-ID"]
        assert audit.target_json["atomic_policy_event"] is True and audit.target_json["action"] == "capacity"
        assert audit.target_json["before"]["policy_version"] == 7
        assert audit.target_json["after"]["policy_version"] == 8


def test_old_policy_version_is_rejected_without_mutation(client, resource_case):
    response = client.patch("/api/admin/resources/policy", json=_payload(expected_version=6))
    assert response.status_code == 409
    assert "정책이 변경" in response.json()["detail"]
    _unchanged(resource_case)


def test_capacity_cannot_shrink_below_held_ram_or_slots(client, resource_case):
    for changes in [{"ram_capacity_bytes": GIB}, {"slot_capacity": 1}]:
        response = client.patch("/api/admin/resources/policy", json=_payload(**changes))
        assert response.status_code == 409
        assert "현재 예약량보다" in response.json()["detail"]
    _unchanged(resource_case)


def test_worker_unknown_stale_caps_headroom_and_concurrency_block_updates(client, resource_case):
    cases: list[tuple[dict[str, Any], dict[str, Any]]] = [
        ({"state": "UNKNOWN"}, {}), ({"runtime_supported": False}, {}),
        ({"observed_at": (utcnow() - timedelta(days=1)).isoformat() + "Z"}, {}),
        ({"memory_limit_bytes": None}, {}), ({"memory_limit_bytes": True}, {}),
        ({"memory_limit_bytes": 3 * GIB}, {"ram_capacity_bytes": 4 * GIB}),
        ({"memory_limit_bytes": 4 * GIB}, {"ram_capacity_bytes": 4 * GIB}),
        ({"concurrency": None}, {}), ({"concurrency": True}, {}), ({}, {"slot_capacity": 5}),
    ]
    for observation, payload in cases:
        with resource_case.sessions() as db:
            pool = db.get(ResourcePool, "default")
            assert pool is not None
            pool.runtime_json = {**_known_worker(), **observation}
            db.commit()
        response = client.patch("/api/admin/resources/policy", json=_payload(**payload))
        assert response.status_code == 409, (observation, payload, response.text)
        _unchanged(resource_case)


def test_policy_inputs_require_strict_integers_booleans_and_fixed_grades(client, resource_case):
    cases = [
        ("PATCH", "/policy", _payload(expected_version=True)),
        ("PATCH", "/policy", _payload(ram_capacity_bytes=True)),
        ("PATCH", "/policy", _payload(ram_capacity_bytes=str(4 * GIB))),
        ("PATCH", "/policy", _payload(slot_capacity=True)),
        ("PATCH", "/policy", _payload(slot_capacity=2.5)),
        ("PATCH", "/policy", _payload(grades={"small": 1})),
        ("POST", "/pause", {"expected_version": "7"}),
        ("PATCH", f"/devices/{DEVICE}", {"expected_version": 7, "enabled": 1}),
    ]
    for method, path, payload in cases:
        response = client.request(method, "/api/admin/resources" + path, json=payload)
        assert response.status_code == 422, (path, payload, response.text)
    _unchanged(resource_case)


def test_pause_resume_and_device_disable_keep_existing_held_counters(client, resource_case):
    for method, path, payload, version in [
        ("POST", "/pause", {"expected_version": 7}, 8),
        ("POST", "/resume", {"expected_version": 8}, 9),
        ("PATCH", f"/devices/{DEVICE}", {"expected_version": 9, "enabled": False}, 10),
    ]:
        response = client.request(method, "/api/admin/resources" + path, json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["pool"]["policy_version"] == version
        assert (data["pool"]["ram_reserved_bytes"], data["pool"]["slots_reserved"]) == (2 * GIB, 2)
        assert data["devices"][0]["reserved_slots"] == 1 and data["devices"][0]["job_id"] == HELD_JOB
        assert data["pool"]["paused"] is (path == "/pause")
    with resource_case.sessions() as db:
        device = db.get(ResourceDevice, DEVICE)
        reservation = db.get(ResourceReservation, HELD_JOB)
        execution = db.get(JobExecution, HELD_JOB)
        assert device is not None and device.enabled is False and device.reserved_slots == 1
        assert reservation is not None and reservation.state == "HELD" and reservation.attempt_token == "a" * 32
        assert execution is not None and execution.state == "UNVERIFIED"
        assert {row.target_json["action"] for row in db.query(AuditEvent).all()} == {"pause", "resume", "device"}


def test_resources_require_admin_and_mutations_require_csrf(client, resource_case):
    assert client.get("/api/admin/resources", headers={"Cookie": ""}).status_code == 401
    assert client.patch("/api/admin/resources/policy", json=_payload(), headers={"Cookie": ""}).status_code == 401
    assert client.post("/api/admin/resources/pause", json={"expected_version": 7},
                       headers={"X-CSRF-Token": "incorrect"}).status_code == 403
    with SessionLocal() as db:
        user = db.get(AppUser, resource_case.admin_id)
        assert user is not None
        user.role = "researcher"
        db.commit()
    try:
        assert client.get("/api/admin/resources").status_code == 403
        for method, path, payload in [
            ("PATCH", "/policy", _payload()), ("POST", "/pause", {"expected_version": 7}),
            ("POST", "/resume", {"expected_version": 7}),
            ("PATCH", f"/devices/{DEVICE}", {"expected_version": 7, "enabled": False}),
        ]:
            assert client.request(method, "/api/admin/resources" + path, json=payload).status_code == 403
    finally:
        with SessionLocal() as db:
            user = db.get(AppUser, resource_case.admin_id)
            assert user is not None
            user.role = "admin"
            db.commit()
    _unchanged(resource_case)


def test_failed_atomic_audit_insert_rolls_back_policy(client, resource_case):
    def reject_atomic_audit(_mapper, _connection, target):
        if target.target_json.get("atomic_policy_event"):
            raise RuntimeError("검증용 정책 감사 저장 실패")

    event.listen(AuditEvent, "before_insert", reject_atomic_audit)
    try:
        with pytest.raises(RuntimeError, match="검증용 정책 감사 저장 실패"):
            client.patch("/api/admin/resources/policy", json=_payload())
    finally:
        event.remove(AuditEvent, "before_insert", reject_atomic_audit)
    _unchanged(resource_case)


def test_unknown_device_change_is_not_a_policy_update(client, resource_case):
    response = client.patch("/api/admin/resources/devices/GPU-missing", json={"expected_version": 7, "enabled": False})
    assert response.status_code == 404
    _unchanged(resource_case)


def test_stale_telemetry_is_labeled_unknown_and_keeps_provenance(client, resource_case):
    old = utcnow() - timedelta(days=1)
    with resource_case.sessions() as db:
        pool, device = db.get(ResourcePool, "default"), db.get(ResourceDevice, DEVICE)
        assert pool is not None and device is not None
        pool.runtime_json = {**_known_worker(), "observed_at": old.isoformat() + "Z"}
        device.observed_at = old
        db.commit()
    data = client.get("/api/admin/resources").json()
    assert data["pool"]["worker"]["state"] == "UNKNOWN"
    assert data["pool"]["worker"]["reason"] == "NO_WORKER_AVAILABLE"
    assert data["pool"]["worker"]["memory_limit_bytes"] == 8 * GIB
    assert data["devices"][0]["telemetry_state"] == "UNKNOWN"
    assert data["devices"][0]["observed_at"] == old.isoformat() + "Z"
    assert data["devices"][0]["reserved_slots"] == 1


def test_policy_updates_grades_and_default_grade(client, resource_case):
    new_grades = {"small": 4 * GIB, "standard": 8 * GIB, "large": 16 * GIB}
    response = client.patch(
        "/api/admin/resources/policy",
        json=_payload(
            ram_capacity_bytes=6 * GIB,
            slot_capacity=4,
            grades_json=new_grades,
            default_grade="small",
        ),
    )
    assert response.status_code == 200, response.text
    pool_view = response.json()["pool"]
    assert pool_view["policy_version"] == 8
    assert pool_view["default_grade"] == "small"
    assert pool_view["grades"] == [{"name": k, "ram_bytes": v} for k, v in new_grades.items()]
    with resource_case.sessions() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        assert pool.grades_json == new_grades and pool.default_grade == "small"
        audit = db.query(AuditEvent).one()
        assert audit.target_json["after"]["grades_json"] == new_grades
        assert audit.target_json["after"]["default_grade"] == "small"
