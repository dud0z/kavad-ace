"""임시 PostgreSQL에서 자원 이관·기존 기록·예약 불변식·실행 권한을 검증한다."""
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import CheckConstraint, create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from database import Base, SCHEMA_REVISION
from models import AnalysisRun, AuditEvent, Job, JobLog, PathogenProfile, Project, ResourceDevice, ResourcePool, ResourceReservation, utcnow
from scripts import migrate_schema
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


def reset_sandbox(sandbox: PostgresSandbox) -> None:
    with sandbox.engine.begin() as connection:
        # 이번 fixture가 만든 DB임을 확인한 뒤 그 DB의 스키마만 초기화한다.
        assert connection.scalar(text("SELECT current_database()")) == sandbox.database_name
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")


def seed_jobs(engine: Engine) -> int:
    with Session(engine) as db:
        profile = PathogenProfile(name="리소스 구 기록", code="RESOURCE-MIGRATION-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="공개 기록 자원 이관", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
        db.add(run)
        db.flush()
        db.add_all([Job(id=state, run_id=run.id, job_type="TEST", status=state)
                    for state in ("QUEUED", "RUNNING", "CANCEL_REQUESTED", "SUCCEEDED")])
        db.flush()
        db.add(JobLog(job_id="RUNNING", message="자원 이관 전 실행 로그"))
        db.add(AuditEvent(method="POST", route="/api/test", status_code=200,
                          request_id="resource-migration-audit", target_json={"public_benchmark": "1UBQ"}))
        db.commit()
        return run.id


def seed_pool(engine: Engine) -> None:
    with Session(engine) as db:
        db.add(ResourcePool(ram_capacity_bytes=16 * 1024**3, slot_capacity=2,
                            grades_json={"small": 4 * 1024**3}, default_grade="small"))
        db.flush()
        db.add(ResourceDevice(uuid="GPU-resource-migration", pool_id="default", name="공개 검증 장치"))
        db.commit()


def reservation(job_id: str = "QUEUED", **changes: Any) -> ResourceReservation:
    values: dict[str, Any] = {
        "job_id": job_id, "pool_id": "default", "ram_grade": "small", "ram_bytes": 4 * 1024**3,
        "gpu_required": False, "resolved_platform": "CPU", "policy_version": 1,
    }
    return ResourceReservation(**(values | changes))


@pytest.mark.parametrize("previous_revision", [None, "20261019_01", "20261020_01", "20261109_01"])
def test_frozen_resource_migration_preserves_legacy_without_inventing_reservations(
    postgres_sandbox: PostgresSandbox, previous_revision: str | None,
) -> None:
    engine = postgres_sandbox.engine
    reset_sandbox(postgres_sandbox)
    if previous_revision is not None:
        with patch.object(migrate_schema, "SCHEMA_REVISION", previous_revision):
            assert migrate_schema.upgrade(engine) is True
        seed_jobs(engine)
    assert migrate_schema.upgrade(engine) is True
    assert migrate_schema.upgrade(engine) is False
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT revision FROM schema_revision WHERE singleton=true")) == SCHEMA_REVISION
        for table in ("resource_pool", "resource_device", "resource_reservation"):
            assert connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        assert connection.scalar(text("SELECT count(*) FROM job_execution")) == 0
        if previous_revision is not None:
            assert connection.scalar(text("SELECT count(*) FROM job")) == 4
            assert connection.scalar(text("SELECT message FROM job_log WHERE job_id='RUNNING'")) == "자원 이관 전 실행 로그"
            assert connection.scalar(text("SELECT count(*) FROM audit_event WHERE request_id='resource-migration-audit'")) == 1
            assert connection.scalar(text("SELECT profile_snapshot_json FROM analysis_run")) == {"public_benchmark": "1UBQ"}
            assert connection.execute(text("SELECT id,status FROM job ORDER BY id")).all() == [
                ("CANCEL_REQUESTED", "CANCEL_REQUESTED"), ("QUEUED", "QUEUED"),
                ("RUNNING", "RUNNING"), ("SUCCEEDED", "SUCCEEDED"),
            ]
        schema = inspect(connection)
        for table_name in ("resource_pool", "resource_device", "resource_reservation"):
            expected = Base.metadata.tables[table_name]
            actual_columns = {column["name"]: column for column in schema.get_columns(table_name)}
            assert set(actual_columns) == set(expected.columns.keys())
            for column in expected.columns:
                actual = actual_columns[column.name]
                assert actual["nullable"] is column.nullable
                assert actual["type"].compile(dialect=connection.dialect) == column.type.compile(dialect=connection.dialect)
            assert {constraint["name"] for constraint in schema.get_check_constraints(table_name)} == {
                constraint.name for constraint in expected.constraints if isinstance(constraint, CheckConstraint)
            }
        assert schema.get_pk_constraint("resource_pool")["constrained_columns"] == ["id"]
        assert schema.get_pk_constraint("resource_device")["constrained_columns"] == ["uuid"]
        assert schema.get_pk_constraint("resource_reservation")["constrained_columns"] == ["job_id"]
        foreign_keys = {tuple(fk["constrained_columns"]): fk for fk in schema.get_foreign_keys("resource_reservation")}
        for foreign_column, parent, action in (("job_id", "job", "CASCADE"), ("pool_id", "resource_pool", "RESTRICT"),
                                               ("gpu_uuid", "resource_device", "RESTRICT")):
            assert foreign_keys[(foreign_column,)]["referred_table"] == parent
            assert foreign_keys[(foreign_column,)]["options"]["ondelete"] == action
        device_foreign_key, = schema.get_foreign_keys("resource_device")
        assert device_foreign_key["referred_table"] == "resource_pool"
        assert device_foreign_key["options"]["ondelete"] == "RESTRICT"
        indexes = {index["name"]: index for index in schema.get_indexes("resource_reservation")}
        assert indexes["ix_resource_reservation_queue"]["column_names"] == ["state", "requested_at", "job_id"]
        assert indexes["uq_resource_reservation_held_gpu"]["unique"] is True
        assert "HELD" in str(indexes["uq_resource_reservation_held_gpu"]["dialect_options"]["postgresql_where"])


def test_postgres_resource_constraints_exclusivity_and_job_cascade(postgres_sandbox: PostgresSandbox) -> None:
    engine = postgres_sandbox.engine
    reset_sandbox(postgres_sandbox)
    migrate_schema.upgrade(engine)
    seed_jobs(engine)
    seed_pool(engine)
    with Session(engine) as db:
        db.add(reservation())
        db.commit()
    for statement in (
        "UPDATE resource_pool SET id='other'", "UPDATE resource_pool SET ram_capacity_bytes=0",
        "UPDATE resource_pool SET ram_reserved_bytes=-1",
        "UPDATE resource_pool SET ram_reserved_bytes=ram_capacity_bytes+1",
        "UPDATE resource_pool SET slot_capacity=0", "UPDATE resource_pool SET slots_reserved=-1",
        "UPDATE resource_pool SET slots_reserved=slot_capacity+1", "UPDATE resource_pool SET policy_version=0",
        "UPDATE resource_device SET reserved_slots=-1", "UPDATE resource_device SET reserved_slots=2",
        "UPDATE resource_reservation SET ram_bytes=0", "UPDATE resource_reservation SET policy_version=0",
        "UPDATE resource_reservation SET state='UNKNOWN'", "UPDATE resource_reservation SET resolved_platform='UNKNOWN'",
        "UPDATE resource_reservation SET state='HELD'",
        "UPDATE resource_reservation SET state='HELD',reserved_at=timezone('utc',now()),gpu_required=true",
        "UPDATE resource_reservation SET state='HELD',reserved_at=timezone('utc',now()),released_at=timezone('utc',now())",
        "UPDATE resource_reservation SET state='RELEASED'",
        "UPDATE resource_reservation SET gpu_uuid='GPU-resource-migration'",
        "UPDATE resource_reservation SET attempt_token='unheld-attempt'",
    ):
        with pytest.raises(DBAPIError) as error:
            with engine.begin() as connection:
                connection.exec_driver_sql(statement)
        assert getattr(error.value.orig, "sqlstate", None) == "23514"
    with Session(engine) as db:
        held = db.get(ResourceReservation, "QUEUED")
        assert held is not None
        held.state, held.reserved_at = "HELD", utcnow()
        held.gpu_required, held.resolved_platform = True, "CUDA"
        held.gpu_uuid, held.attempt_token = "GPU-resource-migration", "held-attempt"
        db.commit()
        db.add(reservation("RUNNING", state="HELD", reserved_at=utcnow(), gpu_required=True,
                           resolved_platform="CUDA", gpu_uuid="GPU-resource-migration"))
        with pytest.raises(DBAPIError) as error:
            db.commit()
        assert getattr(error.value.orig, "sqlstate", None) == "23505"
        db.rollback()
        held.state, held.released_at = "RELEASED", utcnow()
        db.commit()
        db.add(reservation("RUNNING", state="HELD", reserved_at=utcnow(), gpu_required=True,
                           resolved_platform="CUDA", gpu_uuid="GPU-resource-migration"))
        db.add(reservation("CANCEL_REQUESTED", state="HELD", reserved_at=utcnow(), resolved_platform="Reference"))
        db.commit()
    for statement in ("DELETE FROM resource_pool", "DELETE FROM resource_device"):
        with pytest.raises(DBAPIError) as error:
            with engine.begin() as connection:
                connection.exec_driver_sql(statement)
        assert getattr(error.value.orig, "sqlstate", None) == "23503"
    with engine.begin() as connection:
        connection.exec_driver_sql("DELETE FROM job WHERE id IN ('QUEUED','RUNNING','CANCEL_REQUESTED')")
        assert connection.scalar(text("SELECT count(*) FROM resource_reservation")) == 0
        assert connection.scalar(text("SELECT count(*) FROM resource_pool")) == 1
        assert connection.scalar(text("SELECT count(*) FROM resource_device")) == 1


def test_resource_runtime_role_dml_and_schema_boundaries(
    postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = uuid4().hex + uuid4().hex
    monkeypatch.setenv("KAVAD_RUNTIME_PASSWORD", password)
    engine = postgres_sandbox.engine
    reset_sandbox(postgres_sandbox)
    migrate_schema.upgrade(engine)
    seed_jobs(engine)
    migrate_schema.apply_runtime_policy(engine, password)
    runtime = create_engine(engine.url.set(username="kavad_runtime", password=password), hide_parameters=True,
                            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=15000 -c lock_timeout=12000"})
    try:
        seed_pool(runtime)
        with Session(runtime) as db:
            db.add(reservation())
            db.commit()
            row = db.get(ResourceReservation, "QUEUED")
            assert row is not None
            row.wait_reason = "CAPACITY"
            db.commit()
            db.delete(row)
            db.commit()
        for statement in (
            "CREATE TABLE forbidden_resource_ddl (id integer)",
            "UPDATE schema_revision SET revision='forbidden'",
            "DELETE FROM audit_event", "DELETE FROM access_event", "UPDATE job_log SET message='forbidden'",
        ):
            with pytest.raises(DBAPIError) as error:
                with runtime.begin() as connection:
                    connection.exec_driver_sql(statement)
            assert getattr(error.value.orig, "sqlstate", None) == "42501"
    finally:
        runtime.dispose()
