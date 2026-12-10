"""실제 PostgreSQL 임시 DB에서 구 스키마 이관·권한·무결성을 검증한다."""
import json
import os
import uuid
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from config import settings
from models import EpitopePrediction, Job
from scripts.migrate_schema import apply_runtime_policy, upgrade
from services.result_batches import current_predictions, new_batch


def denied(engine, sql):
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
    except DBAPIError as error:
        assert getattr(error.orig, "sqlstate", None) in {"42501", "23502", "23503", "23514", "P0001"}
        return
    raise AssertionError(f"금지한 SQL이 실행됐습니다: {sql.split()[0:3]}")


def main():
    admin = create_engine(settings.DATABASE_URL, isolation_level="AUTOCOMMIT")
    name = "kavad_schema_test_" + uuid.uuid4().hex[:12]
    target = runtime = None
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
        target = create_engine(admin.url.set(database=name))
        baseline = json.loads((Path(__file__).parents[1] / "tests/fixtures/model_schema_legacy.json").read_text(encoding="utf-8"))
        with target.begin() as conn:
            for table in ("pathogen_profile", "project", "analysis_run", "job", "upload_file", "sequence", "artifact", "structure", "approval", "epitope_prediction"):
                conn.exec_driver_sql(baseline["postgresql"][table]["ddl"])
            conn.exec_driver_sql("INSERT INTO pathogen_profile(id,name,code,target_protein) VALUES(1,'공개 기록','PUBLIC','보기 전용')")
            conn.exec_driver_sql("INSERT INTO project(id,name,pathogen_profile_id) VALUES(1,'이관 검사',1)")
            conn.exec_driver_sql("INSERT INTO analysis_run(id,project_id,profile_snapshot_json) VALUES(1,1,'{\"original\":true}'),(2,1,'{}')")
            conn.exec_driver_sql("INSERT INTO job(id,run_id,job_type,status,progress,logs) VALUES('legacy',1,'TEST','SUCCEEDED',100,'기존 로그\n')")
            conn.exec_driver_sql("INSERT INTO artifact(id,job_id,type,name,path,sha256,restricted) VALUES(1,'legacy','TEST','공개 기록','/app/storage/test.txt','hash',NULL)")
            conn.exec_driver_sql("INSERT INTO structure(id,run_id,pdb_id,artifact_id) VALUES(1,2,'CONTROL',1)")
        try:
            upgrade(target)
        except ValueError as error:
            assert "다른 분석" in str(error)
        else:
            raise AssertionError("구조·산출물의 잘못된 소속이 이관되었습니다.")
        with target.begin() as conn:
            assert conn.scalar(text("SELECT to_regclass('public.schema_revision')")) is None
            assert conn.scalar(text("SELECT restricted FROM artifact WHERE id=1")) is None
            conn.exec_driver_sql("UPDATE structure SET run_id=1 WHERE id=1")
        assert upgrade(target) is True
        assert upgrade(target) is False
        password = os.environ["KAVAD_RUNTIME_PASSWORD"]
        apply_runtime_policy(target, password)
        runtime = create_engine(target.url.set(username="kavad_runtime", password=password))
        with runtime.connect() as conn:
            assert conn.scalar(text("SELECT restricted FROM artifact WHERE id=1")) is True
            assert conn.scalar(text("SELECT message FROM job_log WHERE job_id='legacy'")) == "기존 로그\n"
            assert conn.scalar(text("SELECT profile_snapshot_json FROM analysis_run WHERE id=1")) == {"original": True}
        with runtime.begin() as conn:
            conn.exec_driver_sql("UPDATE analysis_run SET status='STEP1_COMPLETED' WHERE id=1")
            conn.exec_driver_sql("INSERT INTO audit_event(method,route,target_json,status_code,request_id,created_at) VALUES('GET','/test','{}',200,'test',now())")
            conn.exec_driver_sql("INSERT INTO artifact(job_id,type,name,path,sha256,restricted) VALUES('legacy','TEST','공개','/app/storage/public','hash',false)")
        for sql in (
            "UPDATE analysis_run SET profile_snapshot_json='{}' WHERE id=1",
            "UPDATE analysis_run SET project_id=999 WHERE id=1",
            "UPDATE job SET progress=101 WHERE id='legacy'",
            "UPDATE artifact SET restricted=NULL WHERE id=1",
            "UPDATE job SET status='UNKNOWN' WHERE id='legacy'",
            "UPDATE job SET run_id=2 WHERE id='legacy'",
            "UPDATE audit_event SET route='/changed'", "DELETE FROM audit_event", "TRUNCATE audit_event",
            "CREATE TABLE public.forbidden(id integer)",
            "UPDATE schema_revision SET revision='bypass'", "DELETE FROM job_log",
            "INSERT INTO job(id,run_id,job_type,retry_of) VALUES('bad-retry',2,'TEST','legacy')",
        ):
            denied(runtime, sql)
        with Session(runtime) as db:
            legacy_job = db.get(Job, "legacy")
            assert legacy_job is not None and legacy_job.logs == "기존 로그\n"
            for _ in range(2):
                batch = new_batch(db, 1, "B_CELL", provenance_json={"test": True})
                db.add(EpitopePrediction(run_id=1, batch_id=batch.id, epitope_type="B_CELL", method="출력 파싱", residue_number=1, residue_code_1="X", score=0))
                db.commit()
            assert db.query(EpitopePrediction).filter_by(run_id=1).count() == 2
            assert current_predictions(db, 1).count() == 1
        # 복구처럼 정책을 재적용해도 감사 금지와 정상 SELECT가 유지되어야 한다.
        apply_runtime_policy(target, password)
        denied(runtime, "DELETE FROM audit_event")
        print("PostgreSQL 구 스키마 이관·재실행·로그 보존·결과 이력·스냅샷·복합 FK·제약조건·실행 역할 검증 통과")
    finally:
        if runtime:
            runtime.dispose()
        if target:
            target.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.dispose()


if __name__ == "__main__":
    main()
