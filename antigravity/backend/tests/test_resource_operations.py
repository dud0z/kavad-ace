"""운영 등급 추가의 원자성과 저장 예약 조회의 제한된 메모리를 검사한다."""
from collections import namedtuple
import tracemalloc

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from config import settings
from database import Base
from models import AnalysisRun, AuditEvent, Job, PathogenProfile, Project, ResourcePool, ResourceReservation, UploadFile
from services.resource_policy import add_ram_grade
from services import storage_status as storage_service

GIB = 1024 ** 3


@pytest.fixture
def operations_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        profile = PathogenProfile(name="공개 입력 운영 검사", code="OP-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="저장·정책 검사", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
        db.add(run)
        pool = ResourcePool(id="default", ram_capacity_bytes=8 * GIB, slot_capacity=2,
            grades_json={"standard": 2 * GIB}, default_grade="standard", policy_version=7)
        db.add(pool)
        db.flush()
        run_id = run.id
        db.add(Job(id="OP-ORIGINAL", run_id=run_id, job_type="UPLOAD_VALIDATE", status="QUEUED"))
        db.flush()
        db.add(ResourceReservation(job_id="OP-ORIGINAL", pool_id="default", ram_grade="standard", ram_bytes=2 * GIB,
            gpu_required=False, resolved_platform="CPU", policy_version=7, state="WAITING"))
        db.commit()
        yield db, run_id
    engine.dispose()


def test_new_grade_preserves_existing_request_and_records_atomic_policy_event(operations_db):
    db, _ = operations_db
    result = add_ram_grade(db, "xlarge", 4096, 7, make_default=True)
    assert result == {"name": "xlarge", "ram_bytes": 4 * GIB, "default_grade": "xlarge", "policy_version": 8}
    pool, request = db.get(ResourcePool, "default"), db.get(ResourceReservation, "OP-ORIGINAL")
    assert pool is not None and request is not None
    assert pool.grades_json == {"standard": 2 * GIB, "xlarge": 4 * GIB}
    assert (request.ram_grade, request.ram_bytes, request.policy_version) == ("standard", 2 * GIB, 7)
    audit = db.query(AuditEvent).one()
    assert audit.method == "CLI" and audit.user_id is None and audit.target_json["atomic_policy_event"]
    assert audit.target_json["before"]["default_grade"] == "standard"
    assert audit.target_json["after"]["policy_version"] == 8


@pytest.mark.parametrize("name,mb,version", [("standard", 2048, 7), ("xlarge", 16384, 7), ("xlarge", 4096, 6), ("../bad", 4096, 7)])
def test_invalid_grade_change_keeps_policy_and_audit(operations_db, name, mb, version):
    db, _ = operations_db
    with pytest.raises(ValueError):
        add_ram_grade(db, name, mb, version)
    db.rollback()
    pool = db.get(ResourcePool, "default")
    assert pool is not None and pool.policy_version == 7 and pool.grades_json == {"standard": 2 * GIB}
    assert db.query(AuditEvent).count() == 0


def test_grade_change_rolls_back_when_atomic_audit_fails(operations_db):
    db, _ = operations_db
    def fail(*_args):
        raise RuntimeError("감사 저장 실패 주입")
    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="감사 저장"):
            add_ram_grade(db, "xlarge", 4096, 7)
    finally:
        event.remove(AuditEvent, "before_insert", fail)
        db.rollback()
    pool = db.get(ResourcePool, "default")
    assert pool is not None and pool.policy_version == 7 and "xlarge" not in pool.grades_json


def test_storage_view_uses_small_transfer_projection_and_physical_outstanding(operations_db, monkeypatch):
    db, run_id = operations_db
    db.add(UploadFile(run_id=run_id, type="GISAID", original_name="public.fasta", saved_path="test-only", sha256="",
        validation_report_json={"preview_padding": "x" * (16 * 1024 ** 2), "transfer": {
            "reserved_bytes": 5 * GIB, "received_bytes": GIB}}, validation_status="PENDING"))
    db.commit()
    monkeypatch.setattr(settings, "UPLOAD_STAGING_BUDGET_MB", 20 * 1024)
    monkeypatch.setattr(settings, "UPLOAD_MIN_FREE_MB", 1024)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(storage_service.shutil, "disk_usage", lambda _path: Usage(100 * GIB, 90 * GIB, 10 * GIB))
    tracemalloc.start()
    try:
        status = storage_service.storage_status(db)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert status["state"] == "KNOWN" and status["reserved_bytes"] == 5 * GIB
    assert status["outstanding_bytes"] == 4 * GIB and status["reservation_count"] == 1
    assert status["filesystem_free_bytes"] == 10 * GIB and status["admission_available_bytes"] == 5 * GIB
    assert peak < 4 * 1024 ** 2, "전체 검증 보고서를 Python으로 읽으면 응답 메모리가 커집니다."


def test_storage_observation_failure_is_unknown_not_zero(operations_db, monkeypatch):
    db, _ = operations_db
    def fail(_path):
        raise OSError("파일시스템 관측 실패")
    monkeypatch.setattr(storage_service.shutil, "disk_usage", fail)
    status = storage_service.storage_status(db)
    assert status["state"] == "UNKNOWN" and status["filesystem_free_bytes"] is None
    assert status["reserved_bytes"] is None and status["admission_available_bytes"] is None
