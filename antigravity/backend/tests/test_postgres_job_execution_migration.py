"""임시 PostgreSQL DB에서 동결된 이전 리비전과 발행 대기 보정을 검증한다."""
from unittest.mock import patch

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from database import SCHEMA_REVISION
from models import AnalysisRun, AuditEvent, Job, JobExecution, JobLog, PathogenProfile, Project, utcnow
from scripts import migrate_schema
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


@pytest.mark.parametrize("previous_revision", [None, "20261019_01", "20261020_01"])
def test_frozen_revisions_upgrade_in_order_without_guessing_legacy_execution(
    postgres_sandbox: PostgresSandbox, previous_revision: str | None,
) -> None:
    engine = postgres_sandbox.engine
    with engine.begin() as connection:
        # 이 fixture가 이번 실행에서 생성한 DB임을 확인한 뒤에만 초기화한다.
        assert connection.scalar(text("SELECT current_database()")) == postgres_sandbox.database_name
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")

    if previous_revision is not None:
        with patch.object(migrate_schema, "SCHEMA_REVISION", previous_revision):
            assert migrate_schema.upgrade(engine) is True
        with Session(engine) as db:
            profile = PathogenProfile(name="구 리비전 보존", code="MIGRATION-1UBQ", target_protein="Ubiquitin")
            db.add(profile)
            db.flush()
            project = Project(name="공개 기록 이관", pathogen_profile_id=profile.id)
            db.add(project)
            db.flush()
            run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
            db.add(run)
            db.flush()
            queued_at = utcnow()
            db.add_all([Job(id=state, run_id=run.id, job_type="TEST", status=state, queued_at=queued_at)
                        for state in ("QUEUED", "RUNNING", "CANCEL_REQUESTED", "SUCCEEDED")])
            db.flush()
            db.add(JobLog(job_id="RUNNING", message="기존 실행 로그"))
            db.add(AuditEvent(method="POST", route="/api/test", status_code=200,
                              request_id="migration-audit", target_json={"public_benchmark": "1UBQ"}))
            db.commit()

    assert migrate_schema.upgrade(engine) is True
    assert migrate_schema.upgrade(engine) is False
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT revision FROM schema_revision WHERE singleton=true")) == SCHEMA_REVISION
        assert connection.scalar(text("SELECT count(*) FROM job_execution")) == 0
        dispatches = connection.execute(text("SELECT job_id, attempts, next_attempt_at, sent_at FROM job_dispatch")).all()
        if previous_revision is None:
            assert dispatches == []
        else:
            assert dispatches == [("QUEUED", 0, queued_at, None)]
            assert connection.scalar(text("SELECT count(*) FROM job")) == 4
            assert connection.scalar(text("SELECT message FROM job_log WHERE job_id='RUNNING'")) == "기존 실행 로그"
            assert connection.scalar(text("SELECT count(*) FROM audit_event WHERE request_id='migration-audit'")) == 1
            assert connection.scalar(text("SELECT profile_snapshot_json FROM analysis_run")) == {"public_benchmark": "1UBQ"}

        schema = inspect(connection)
        for table in ("job_execution", "job_dispatch"):
            assert schema.get_pk_constraint(table)["constrained_columns"] == ["job_id"]
            foreign_key, = schema.get_foreign_keys(table)
            assert foreign_key["referred_table"] == "job"
            assert foreign_key["options"]["ondelete"] == "CASCADE"
        assert {index["name"] for index in schema.get_indexes("job_execution")} >= {"ix_job_execution_state"}
        assert {index["name"] for index in schema.get_indexes("job_dispatch")} >= {"ix_job_dispatch_pending"}

    if previous_revision is not None:
        with Session(engine) as db:
            db.add(JobExecution(job_id="QUEUED", attempt_token="migration-attempt", worker_instance="worker-one"))
            db.commit()
        for statement in (
            "UPDATE job_execution SET state='EXITED' WHERE job_id='QUEUED'",
            "UPDATE job_execution SET ended_at=timezone('utc',now()) WHERE job_id='QUEUED'",
            "UPDATE job_execution SET state='UNKNOWN' WHERE job_id='QUEUED'",
            "UPDATE job_dispatch SET attempts=-1 WHERE job_id='QUEUED'",
        ):
            with pytest.raises(DBAPIError) as error:
                with engine.begin() as connection:
                    connection.exec_driver_sql(statement)
            assert getattr(error.value.orig, "sqlstate", None) == "23514"
        with pytest.raises(DBAPIError):
            with engine.begin() as connection:
                connection.exec_driver_sql("DELETE FROM audit_event")
        with engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM job WHERE id='QUEUED'")
            assert connection.scalar(text("SELECT count(*) FROM job_dispatch")) == 0
            assert connection.scalar(text("SELECT count(*) FROM job_execution")) == 0
