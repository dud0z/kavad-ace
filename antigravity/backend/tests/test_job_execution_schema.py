"""격리 실행의 종료 불변식과 발행 대기 행의 작업 수명을 검증한다."""
import datetime
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import Base
from models import AnalysisRun, Job, JobDispatch, JobExecution, PathogenProfile, Project, utcnow


@pytest.fixture
def execution_db() -> Iterator[Session]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            profile = PathogenProfile(name="실행 스키마 검증", code="SCHEMA-1UBQ", target_protein="Ubiquitin")
            db.add(profile)
            db.flush()
            project = Project(name="공개 벤치마크 실행", pathogen_profile_id=profile.id)
            db.add(project)
            db.flush()
            run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
            db.add(run)
            db.flush()
            db.add_all([Job(id=job_id, run_id=run.id, job_type="TEST") for job_id in ("first", "second")])
            db.commit()
            yield db
    finally:
        engine.dispose()


def test_execution_and_dispatch_defaults_and_exit_transition(execution_db: Session) -> None:
    db = execution_db
    execution = JobExecution(job_id="first", attempt_token="attempt-first", worker_instance="worker-one")
    dispatch = JobDispatch(job_id="first")
    db.add_all([execution, dispatch])
    db.commit()
    assert (execution.state, execution.ended_at, execution.identity_json, execution.limits_json,
            execution.result_json) == ("STARTING", None, {}, {}, {})
    assert isinstance(execution.started_at, datetime.datetime)
    assert isinstance(execution.heartbeat_at, datetime.datetime)
    assert execution.started_at.tzinfo is None and execution.heartbeat_at.tzinfo is None
    assert dispatch.attempts == 0 and dispatch.sent_at is None
    assert isinstance(dispatch.next_attempt_at, datetime.datetime)
    execution.state = "EXITED"
    execution.ended_at = utcnow()
    execution.exit_code = 0
    db.commit()
    saved = db.get(JobExecution, "first")
    assert saved is not None and saved.state == "EXITED"


@pytest.mark.parametrize(("state", "ended_at"), [
    ("EXITED", None), ("RUNNING", utcnow()), ("UNVERIFIED", utcnow()), ("UNKNOWN", None),
])
def test_execution_rejects_unproven_end_state(execution_db: Session, state: str,
                                            ended_at: datetime.datetime | None) -> None:
    execution_db.add(JobExecution(job_id="first", attempt_token="attempt-first", worker_instance="worker-one",
                                  state=state, ended_at=ended_at))
    with pytest.raises(IntegrityError):
        execution_db.commit()
    execution_db.rollback()


def test_execution_attempt_token_cannot_be_shared_between_jobs(execution_db: Session) -> None:
    execution_db.add_all([JobExecution(job_id=job_id, attempt_token="same-attempt", worker_instance="worker-one")
                          for job_id in ("first", "second")])
    with pytest.raises(IntegrityError):
        execution_db.commit()
    execution_db.rollback()


def test_dispatch_rejects_negative_retry_count(execution_db: Session) -> None:
    execution_db.add(JobDispatch(job_id="first", attempts=-1))
    with pytest.raises(IntegrityError):
        execution_db.commit()
    execution_db.rollback()


@pytest.mark.parametrize("delete_parent", ["sql_job", "orm_project"])
def test_execution_and_dispatch_follow_existing_job_lifetime(execution_db: Session, delete_parent: str) -> None:
    db = execution_db
    db.add_all([JobExecution(job_id="first", attempt_token="attempt-first", worker_instance="worker-one"),
                JobDispatch(job_id="first")])
    db.commit()
    if delete_parent == "sql_job":
        db.execute(text("DELETE FROM job WHERE id='first'"))
    else:
        db.delete(db.scalars(select(Project)).one())
    db.commit()
    # ORM의 기존 프로젝트→분석→작업 삭제와 직접 SQL 삭제 모두 DB CASCADE를 따른다.
    assert db.scalar(select(JobExecution.job_id)) is None
    assert db.scalar(select(JobDispatch.job_id)) is None
