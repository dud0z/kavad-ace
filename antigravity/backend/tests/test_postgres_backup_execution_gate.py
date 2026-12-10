"""완료 작업에 남은 미확인 실행도 운영 백업 경계에서 거부하는지 검증한다."""
from pathlib import Path
import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from models import AnalysisRun, Job, JobExecution, PathogenProfile, Project, utcnow
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def _snapshot_gate() -> str:
    source = (_SCRIPTS / "backup_snapshot.sql").read_text(encoding="utf-8")
    gate = re.search(r"DO \$\$.*?END \$\$;", source, re.DOTALL)
    assert gate is not None, "운영 백업 SQL에서 잠금·거부 블록을 찾지 못했습니다."
    return gate[0]


def _active_precheck() -> str:
    source = (_SCRIPTS / "backup_stack.ps1").read_text(encoding="utf-8")
    sql = re.search(r'^\$activeSql = "([^"\r\n]+)"\s*$', source, re.MULTILINE)
    assert sql is not None, "운영 백업 스크립트의 사전 확인 SQL을 찾지 못했습니다."
    assert source.count("Invoke-KavadSql $pg $activeSql") == 2
    assert "job_execution" in sql[1]
    return sql[1]


@pytest.mark.parametrize("execution_state", ["RUNNING", "UNVERIFIED", "EXITED"])
def test_backup_prechecks_and_snapshot_refuse_unconfirmed_process_of_completed_job(
    postgres_sandbox: PostgresSandbox, execution_state: str,
) -> None:
    engine = postgres_sandbox.engine
    with Session(engine) as db:
        profile = PathogenProfile(name="백업 종료 경계", code="BACKUP-1UBQ", target_protein="Ubiquitin")
        db.add(profile)
        db.flush()
        project = Project(name="공개 메타데이터 백업", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
        db.add(run)
        db.flush()
        db.add(Job(id="completed-job", run_id=run.id, job_type="TEST", status="SUCCEEDED"))
        db.flush()
        db.add(JobExecution(job_id="completed-job", attempt_token="backup-attempt", worker_instance="worker-one",
                            state=execution_state, ended_at=utcnow() if execution_state == "EXITED" else None))
        db.commit()

    with engine.connect() as connection:
        assert connection.scalar(text("""SELECT count(*) FROM job
            WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED')""")) == 0
        count = connection.scalar(text(_active_precheck()))
        assert isinstance(count, int)
        assert count == (0 if execution_state == "EXITED" else 1)
        if execution_state == "EXITED":
            connection.execute(text(_snapshot_gate()))
        else:
            with pytest.raises(DBAPIError) as failure:
                # text()가 운영 format('%I')의 %를 psycopg 매개변수 형식에 맞게 처리한다.
                connection.execute(text(_snapshot_gate()))
            assert getattr(failure.value.orig, "sqlstate", None) == "P0001"
            assert "프로세스" in str(failure.value.orig) and "종료" in str(failure.value.orig)
        connection.rollback()
