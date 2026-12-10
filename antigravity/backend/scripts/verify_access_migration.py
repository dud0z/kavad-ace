"""격리 검증 DB에서만 구 리비전→접속 수집 리비전과 보관 정리를 확인한다."""
import os
import sys
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from config import settings
from models import utcnow
from scripts import migrate_schema, prune_access_events


def main() -> None:
    owner = create_engine(settings.DATABASE_URL, hide_parameters=True)
    if not (owner.url.database or "").startswith("kavad_admin_check_"):
        raise ValueError("임시 관리자 검증 DB에서만 실행할 수 있습니다.")
    name = "kavad_access_check_" + uuid4().hex[:12]
    target = create_engine(owner.url.set(database=name), hide_parameters=True)
    runtime = create_engine(target.url.set(username="kavad_runtime", password=os.environ["KAVAD_RUNTIME_PASSWORD"]), hide_parameters=True)
    try:
        with owner.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
        # 저장소의 동결된 20261019_01 명세로 실제 이전 스키마를 만든다.
        with patch.object(migrate_schema, "SCHEMA_REVISION", "20261019_01"), patch.object(migrate_schema, "upgrade_access_security", lambda conn: None):
            assert migrate_schema.upgrade(target)
        with target.begin() as conn:
            conn.exec_driver_sql("INSERT INTO app_user(id,username,password_hash,role,active,created_at) VALUES (1,'migration-check','test-only','admin',true,timezone('utc',now()))")
            conn.exec_driver_sql("INSERT INTO auth_session(token_hash,user_id,created_at,expires_at) VALUES ('test-only-token-hash',1,timezone('utc',now()),timezone('utc',now())+interval '1 hour')")
            conn.exec_driver_sql("INSERT INTO session_presence(token_hash,last_seen_at) VALUES ('test-only-token-hash',timezone('utc',now()))")
            conn.exec_driver_sql("INSERT INTO audit_event(user_id,username,method,route,target_json,status_code,request_id,created_at) VALUES (1,'migration-check','POST','/api/test','{}',200,'migration-audit',timezone('utc',now()))")
        assert migrate_schema.upgrade(target)
        assert not migrate_schema.upgrade(target)
        migrate_schema.apply_runtime_policy(target, os.environ["KAVAD_RUNTIME_PASSWORD"])
        with target.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM audit_event WHERE request_id='migration-audit'")) == 1
            assert conn.scalar(text("SELECT count(*) FROM session_presence WHERE login_ip IS NULL AND session_ref IS NULL")) == 1
        for statement in ("UPDATE audit_event SET status_code=201", "DELETE FROM audit_event", "UPDATE access_event SET client_ip=NULL", "DELETE FROM access_event"):
            try:
                with runtime.begin() as conn:
                    conn.exec_driver_sql(statement)
            except DBAPIError:
                pass
            else:
                raise AssertionError("실행 계정이 보호된 기록을 변경할 수 있습니다.")
        with runtime.begin() as conn:
            for request_id, created in (("expired", utcnow() - timedelta(days=settings.ACCESS_RETENTION_DAYS + 1)), ("recent", utcnow())):
                conn.execute(text("INSERT INTO access_event(request_id,ip_source,method,route,status_code,duration_ms,event_type,created_at) VALUES (:request_id,'peer','GET','/api/test',200,1,'request',:created)"), {"request_id": request_id, "created": created})
        with patch.object(settings, "DATABASE_URL", target.url.render_as_string(hide_password=False)), patch.object(sys, "argv", ["prune_access_events", "--apply"]):
            prune_access_events.main()
        with runtime.connect() as conn:
            assert conn.execute(text("SELECT request_id FROM access_event")).scalars().all() == ["recent"]
            assert conn.scalar(text("SELECT count(*) FROM audit_event")) == 1
        print("구 리비전 이관·기존 계정/감사/세션 보존·재실행·실행 권한·유지관리 기한 정리 검증 통과")
    finally:
        runtime.dispose()
        target.dispose()
        with owner.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:name AND pid<>pg_backend_pid()"), {"name": name})
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')
        owner.dispose()


if __name__ == "__main__":
    main()
