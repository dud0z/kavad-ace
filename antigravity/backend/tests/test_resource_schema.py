"""예약의 용량·상태·GPU 독점과 작업 수명에 따른 삭제를 검증한다."""
import datetime
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import Base
from models import AnalysisRun, Job, PathogenProfile, Project, ResourceDevice, ResourcePool, ResourceReservation, utcnow


@pytest.fixture
def resource_db() -> Iterator[Session]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            profile = PathogenProfile(name="예약 스키마 검증", code="RESOURCE-1UBQ", target_protein="Ubiquitin")
            db.add(profile)
            db.flush()
            project = Project(name="공개 벤치마크 예약", pathogen_profile_id=profile.id)
            db.add(project)
            db.flush()
            run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
            db.add(run)
            db.flush()
            db.add_all([Job(id=job_id, run_id=run.id, job_type="TEST") for job_id in ("first", "second", "third")])
            db.add(ResourcePool(ram_capacity_bytes=16 * 1024**3, slot_capacity=2,
                                grades_json={"small": 4 * 1024**3}, default_grade="small"))
            db.flush()
            db.add(ResourceDevice(uuid="GPU-resource-schema", pool_id="default", name="검증용 장치"))
            db.commit()
            yield db
    finally:
        engine.dispose()


def reservation(job_id: str = "first", **changes: Any) -> ResourceReservation:
    values: dict[str, Any] = {
        "job_id": job_id, "pool_id": "default", "ram_grade": "small", "ram_bytes": 4 * 1024**3,
        "gpu_required": False, "resolved_platform": "CPU", "policy_version": 1,
    }
    return ResourceReservation(**(values | changes))


def test_resource_defaults_and_bigint_capacity(resource_db: Session) -> None:
    db = resource_db
    db.add(reservation())
    db.commit()
    pool = db.get(ResourcePool, "default")
    device = db.get(ResourceDevice, "GPU-resource-schema")
    job = db.get(Job, "first")
    assert pool is not None and device is not None and job is not None and job.reservation is not None
    assert (pool.ram_capacity_bytes, pool.ram_reserved_bytes, pool.slots_reserved, pool.paused,
            pool.policy_version, pool.runtime_json) == (16 * 1024**3, 0, 0, False, 1, {})
    assert (device.enabled, device.reserved_slots, device.telemetry_json, device.observed_at) == (False, 0, {}, None)
    assert (job.reservation.state, job.reservation.ram_bytes, job.reservation.gpu_uuid,
            job.reservation.attempt_token) == ("WAITING", 4 * 1024**3, None, None)
    assert isinstance(pool.updated_at, datetime.datetime) and pool.updated_at.tzinfo is None
    assert isinstance(job.reservation.requested_at, datetime.datetime) and job.reservation.requested_at.tzinfo is None
    assert job.reservation.job is job


@pytest.mark.parametrize(("table", "assignment"), [
    ("resource_pool", "id='other'"),
    ("resource_pool", "ram_capacity_bytes=0"),
    ("resource_pool", "ram_reserved_bytes=-1"),
    ("resource_pool", "ram_reserved_bytes=ram_capacity_bytes+1"),
    ("resource_pool", "slot_capacity=0"),
    ("resource_pool", "slots_reserved=-1"),
    ("resource_pool", "slots_reserved=slot_capacity+1"),
    ("resource_pool", "policy_version=0"),
    ("resource_device", "reserved_slots=-1"),
    ("resource_device", "reserved_slots=2"),
])
def test_resource_counters_reject_invalid_values(resource_db: Session, table: str, assignment: str) -> None:
    with pytest.raises(IntegrityError):
        resource_db.execute(text(f"UPDATE {table} SET {assignment}"))
        resource_db.commit()
    resource_db.rollback()


@pytest.mark.parametrize("changes", [
    {"ram_bytes": 0}, {"ram_bytes": -1}, {"policy_version": 0},
    {"resolved_platform": "unknown"}, {"state": "unknown"},
    {"gpu_uuid": "GPU-resource-schema"},
    {"state": "HELD"},
    {"state": "HELD", "reserved_at": utcnow(), "released_at": utcnow()},
    {"state": "HELD", "reserved_at": utcnow(), "gpu_required": True, "resolved_platform": "CUDA"},
    {"state": "RELEASED"},
    {"attempt_token": "waiting-attempt"},
    {"state": "UNRUNNABLE", "attempt_token": "unrunnable-attempt"},
])
def test_resource_reservation_rejects_unproven_states(resource_db: Session, changes: dict[str, Any]) -> None:
    resource_db.add(reservation(**changes))
    with pytest.raises(IntegrityError):
        resource_db.commit()
    resource_db.rollback()


def test_held_gpu_is_unique_until_release(resource_db: Session) -> None:
    db = resource_db
    first = reservation(state="HELD", reserved_at=utcnow(), gpu_required=True,
                        resolved_platform="CUDA", gpu_uuid="GPU-resource-schema", attempt_token="first-attempt")
    db.add(first)
    db.commit()
    db.add(reservation("second", state="HELD", reserved_at=utcnow(), gpu_required=True,
                       resolved_platform="CUDA", gpu_uuid="GPU-resource-schema"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    first.state = "RELEASED"
    first.released_at = utcnow()
    db.commit()
    db.add(reservation("second", state="HELD", reserved_at=utcnow(), gpu_required=True,
                       resolved_platform="CUDA", gpu_uuid="GPU-resource-schema"))
    db.add(reservation("third", state="HELD", reserved_at=utcnow(), resolved_platform="Reference"))
    db.commit()
    assert len(db.scalars(select(ResourceReservation).where(ResourceReservation.state == "HELD")).all()) == 2


@pytest.mark.parametrize("statement", [
    "DELETE FROM resource_pool WHERE id='default'",
    "DELETE FROM resource_device WHERE uuid='GPU-resource-schema'",
])
def test_reserved_resources_cannot_be_deleted(resource_db: Session, statement: str) -> None:
    resource_db.add(reservation(state="HELD", reserved_at=utcnow(), gpu_required=True,
                                resolved_platform="CUDA", gpu_uuid="GPU-resource-schema"))
    resource_db.commit()
    with pytest.raises(IntegrityError):
        resource_db.execute(text(statement))
        resource_db.commit()
    resource_db.rollback()


@pytest.mark.parametrize("delete_parent", ["sql_job", "orm_job", "orm_project", "remove_relationship"])
def test_reservation_follows_job_lifetime(resource_db: Session, delete_parent: str) -> None:
    db = resource_db
    job = db.get(Job, "first")
    assert job is not None
    job.reservation = reservation()
    db.commit()
    if delete_parent == "sql_job":
        db.execute(text("DELETE FROM job WHERE id='first'"))
    elif delete_parent == "orm_job":
        db.delete(job)
    elif delete_parent == "orm_project":
        db.delete(db.scalars(select(Project)).one())
    else:
        job.reservation = None
    db.commit()
    assert db.scalar(select(ResourceReservation.job_id)) is None
