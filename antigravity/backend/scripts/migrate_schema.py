"""버전 고정 스키마 이관. API·워커에는 DDL을 허용하지 않는다."""
import argparse
import json
import os
import secrets
from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine
from config import settings
from database import SCHEMA_REVISION

SPEC_FILE = Path(__file__).resolve().parents[1] / "migrations" / "20261019_01.json"
SCHEMA_REVISIONS = ("20261019_01", "20261020_01", "20261109_01", "20261109_02")


def upgrade_access_security(conn: Connection) -> None:
    spec = json.loads(SPEC_FILE.with_name("20261020_01.json").read_text(encoding="utf-8"))
    for statement in spec["statements"]:
        conn.exec_driver_sql(statement)


def upgrade_job_execution(conn: Connection) -> None:
    """기존 실행의 프로세스 식별자를 추정하지 않고 새 실행·발행 저장소를 만든다."""
    spec = json.loads(SPEC_FILE.with_name("20261109_01.json").read_text(encoding="utf-8"))
    for statement in spec["statements"]:
        conn.exec_driver_sql(statement)


def upgrade_resource_reservations(conn: Connection) -> None:
    """용량이나 기존 실행의 예약을 추정하지 않고 자원 저장소만 만든다."""
    spec = json.loads(SPEC_FILE.with_name("20261109_02.json").read_text(encoding="utf-8"))
    for statement in spec["statements"]:
        conn.exec_driver_sql(statement)


def upgrade_after(conn: Connection, current: str) -> None:
    """현재 리비전 뒤의 고정 이관을 목표 리비전까지 순서대로 적용한다."""
    for revision, apply in (
        ("20261020_01", upgrade_access_security),
        ("20261109_01", upgrade_job_execution),
        ("20261109_02", upgrade_resource_reservations),
    ):
        if SCHEMA_REVISIONS.index(current) < SCHEMA_REVISIONS.index(revision) <= SCHEMA_REVISIONS.index(SCHEMA_REVISION):
            apply(conn)


def backfill(conn: Connection) -> None:
    for name in ("sequence", "artifact", "upload_file"):
        conn.execute(text(f'UPDATE "{name}" SET restricted = true WHERE restricted IS NULL'))
    for table, field, default in (
        ("structure", "is_representative", "false"), ("job", "status", "'QUEUED'"),
        ("job", "progress", "0"), ("project", "status", "'ACTIVE'"),
        ("analysis_run", "status", "'INITIALIZED'"), ("approval", "decision", "'APPROVED'"),
        ("upload_file", "validation_status", "'PENDING'"), ("upload_file", "total_rows", "0"),
        ("upload_file", "valid_rows", "0"), ("upload_file", "warning_rows", "0"),
        ("artifact", "integrity_status", "'VERIFIED'"),
    ):
        conn.execute(text(f'UPDATE "{table}" SET "{field}" = {default} WHERE "{field}" IS NULL'))
    for table, name, user_id in (("project", "owner_name", "owner_user_id"),
                                 ("approval", "user_name", "user_id"),
                                 ("upload_file", "uploaded_by", "uploaded_by_user_id")):
        # 이름만 같다는 이유로 현재 계정에 과거 행을 귀속시키지 않는다.
        conn.execute(text(f'''UPDATE "{table}" t SET "{user_id}" = e.user_id FROM audit_event e
            WHERE t."{user_id}" IS NULL AND e.user_id IS NOT NULL AND e.username=t."{name}"
            AND e.target_json::jsonb @> jsonb_build_object('created', jsonb_build_array(
                jsonb_build_object('type', CAST(:table_name AS text), 'id', t.id)))'''), {"table_name": table})
    if "logs" in {column["name"] for column in inspect(conn).get_columns("job")}:
        conn.execute(text("""INSERT INTO job_log (job_id, message, created_at)
            SELECT id, logs, COALESCE(queued_at, timezone('utc', now())) FROM job WHERE logs IS NOT NULL AND logs <> ''"""))
        conn.execute(text("ALTER TABLE job DROP COLUMN logs"))
    # 충돌을 임의로 버리면 외부 JSON/산출물의 ID가 잘못 연결될 수 있다.
    for sql, message in (
        ("SELECT 1 FROM sequence GROUP BY run_id, sequence_hash HAVING count(*)>1", "서열 중복: 출처 및 산출물의 ID 참조를 대조한 뒤 병합해야 합니다."),
        ("SELECT 1 FROM structure WHERE is_representative GROUP BY run_id HAVING count(*)>1", "대표구조 중복: 승인 기록을 확인한 뒤 하나를 선택해야 합니다."),
        ("SELECT 1 FROM structure s JOIN artifact a ON a.id=s.artifact_id JOIN job j ON j.id=a.job_id WHERE s.run_id<>j.run_id", "기존 구조가 다른 분석의 산출물을 참조합니다."),
    ):
        if conn.execute(text(sql)).first():
            raise ValueError(message)
    conn.execute(text("""INSERT INTO sequence_occurrence (sequence_id, evidence_json, created_at)
        SELECT id, to_jsonb(s), COALESCE(created_at, timezone('utc', now())) FROM sequence s"""))
    pairs = conn.execute(text("SELECT DISTINCT run_id, epitope_type FROM epitope_prediction WHERE batch_id IS NULL")).all()
    for run_id, kind in pairs:
        batch_id = conn.scalar(text("""INSERT INTO result_batch
            (run_id, epitope_type, is_current, provenance_json, created_at)
            VALUES (:run, :kind, true, '{"migration":"legacy; input linkage unverified"}', timezone('utc', now())) RETURNING id"""),
            {"run": run_id, "kind": kind})
        conn.execute(text("UPDATE epitope_prediction SET batch_id=:batch WHERE run_id=:run AND epitope_type=:kind AND batch_id IS NULL"),
                     {"batch": batch_id, "run": run_id, "kind": kind})


def upgrade(target: Engine) -> bool:
    if target.dialect.name != "postgresql":
        raise ValueError("운영 스키마 이관은 PostgreSQL만 지원합니다.")
    spec = json.loads(SPEC_FILE.read_text(encoding="utf-8"))
    with target.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(2026101901)"))
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_revision (singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), revision varchar(32) NOT NULL)"))
        current = conn.scalar(text("SELECT revision FROM schema_revision WHERE singleton=true"))
        if current == SCHEMA_REVISION:
            return False
        if SCHEMA_REVISION not in SCHEMA_REVISIONS or (current is not None and current not in SCHEMA_REVISIONS):
            raise ValueError("지원하지 않는 스키마 버전입니다. 순서에 맞는 이관이 필요합니다.")
        if current is not None and SCHEMA_REVISIONS.index(current) > SCHEMA_REVISIONS.index(SCHEMA_REVISION):
            raise ValueError("이전 스키마 버전으로 되돌리는 이관은 지원하지 않습니다.")
        if current is not None:
            upgrade_after(conn, current)
            conn.execute(text("UPDATE schema_revision SET revision=:revision WHERE singleton=true"), {"revision": SCHEMA_REVISION})
            return True
        existing = set(inspect(conn).get_table_names())
        # 고정 명세를 사용한다. 다음 변경은 이 명세를 고치지 말고 새 리비전으로 추가한다.
        for table in spec["tables"]:
            if table["name"] not in existing:
                conn.exec_driver_sql(table["create"])
            else:
                columns = {c["name"] for c in inspect(conn).get_columns(table["name"])}
                for column in table["columns"]:
                    if column["name"] not in columns:
                        conn.exec_driver_sql(column["add"])
        backfill(conn)
        for is_fk in (False, True):
            for table in spec["tables"]:
                if table["name"] not in existing:
                    continue
                known = {c["name"] for c in inspect(conn).get_foreign_keys(table["name"])} if is_fk else {
                    c["name"] for c in inspect(conn).get_unique_constraints(table["name"]) + inspect(conn).get_check_constraints(table["name"])}
                for constraint in table["constraints"]:
                    if constraint["foreign"] == is_fk and constraint["name"] not in known:
                        conn.exec_driver_sql(constraint["sql"])
        for table in spec["tables"]:
            if table["name"] in existing:
                for column in table["columns"]:
                    if not column["nullable"]:
                        conn.exec_driver_sql(f'ALTER TABLE "{table["name"]}" ALTER COLUMN "{column["name"]}" SET NOT NULL')
                    if column["default"] is not None:
                        conn.exec_driver_sql(f'ALTER TABLE "{table["name"]}" ALTER COLUMN "{column["name"]}" SET DEFAULT {column["default"]}')
            for index in table["indexes"]:
                conn.exec_driver_sql(index)
        for foreign_key in spec["foreign_keys"]:
            table = foreign_key["table"]
            existing_fks = inspect(conn).get_foreign_keys(table)
            if any(fk["constrained_columns"] == foreign_key["columns"] and fk["referred_table"] == foreign_key["parent"]
                   and fk["referred_columns"] == foreign_key["parent_columns"] for fk in existing_fks):
                continue
            conn.exec_driver_sql(foreign_key["sql"])
        for table in spec["tables"]:
            for index in inspect(conn).get_indexes(table["name"]):
                if not index.get("duplicates_constraint") and index["column_names"] == ["id"] and not index["unique"]:
                    conn.exec_driver_sql(f'DROP INDEX "{index["name"]}"')
        for statement in spec["guards"]:
            conn.exec_driver_sql(statement)
        reset_sequences(conn)
        upgrade_after(conn, "20261019_01")
        conn.execute(text("INSERT INTO schema_revision(singleton,revision) VALUES (true,:revision)"), {"revision": SCHEMA_REVISION})
    return True


def reset_sequences(conn: Connection) -> None:
    for table in inspect(conn).get_table_names():
        if "id" not in {column["name"] for column in inspect(conn).get_columns(table)}:
            continue
        sequence = conn.scalar(text("SELECT pg_get_serial_sequence(:table,'id')"), {"table": table})
        if sequence:
            conn.execute(text(f'SELECT setval(:sequence, GREATEST(COALESCE((SELECT max(id) FROM "{table}"),1),1), EXISTS(SELECT 1 FROM "{table}"))'), {"sequence": sequence})


def apply_runtime_policy(target: Engine, password: str) -> None:
    """이관 소유자와 별개인 실행 역할에 필요한 DML만 허용한다."""
    role = "kavad_runtime"
    if len(password) < 24:
        raise ValueError("실행 비밀번호는 24자 이상이어야 합니다.")
    with target.begin() as conn:
        if conn.scalar(text("SELECT current_user")) == role:
            raise ValueError("권한 설정에는 별도 이관 계정이 필요합니다.")
        if not conn.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=:role)"), {"role": role}):
            conn.exec_driver_sql('CREATE ROLE kavad_runtime LOGIN')
        sql = conn.scalar(text("SELECT format('ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L', CAST(:role AS text), CAST(:password AS text))"),
                          {"role": role, "password": password})
        conn.exec_driver_sql(sql)
        parents = conn.execute(text("SELECT parent.rolname FROM pg_auth_members m JOIN pg_roles parent ON parent.oid=m.roleid JOIN pg_roles child ON child.oid=m.member WHERE child.rolname=:role"), {"role": role}).scalars().all()
        for parent in parents:
            conn.exec_driver_sql(f'REVOKE {conn.dialect.identifier_preparer.quote(parent)} FROM kavad_runtime')
        if conn.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND tableowner=:role)"), {"role": role}):
            raise ValueError("실행 역할이 테이블 소유자입니다. 소유권을 이관 계정으로 옮겨야 합니다.")
        for sql in (
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC, kavad_runtime",
            "GRANT USAGE ON SCHEMA public TO kavad_runtime",
            "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, kavad_runtime",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO kavad_runtime",
            "REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, kavad_runtime",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO kavad_runtime",
            "REVOKE ALL ON schema_revision FROM kavad_runtime",
            "GRANT SELECT ON schema_revision TO kavad_runtime",
            "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON data_import FROM kavad_runtime",
            "REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON audit_event FROM kavad_runtime",
            "REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON access_event FROM kavad_runtime",
            "REVOKE UPDATE, DELETE, TRUNCATE ON job_log FROM kavad_runtime",
        ):
            conn.exec_driver_sql(sql)


def prepare_env(path: Path, rotate: bool = False) -> None:
    if not path.is_file():
        raise ValueError("기존 .env 파일이 필요합니다.")
    content = path.read_text(encoding="utf-8")
    if not rotate and any(line.startswith("KAVAD_RUNTIME_PASSWORD=") and line.split("=", 1)[1].strip() for line in content.splitlines()):
        print("실행 계정 비밀번호가 이미 설정되어 있습니다.")
        return
    content = "\n".join(line for line in content.splitlines() if not line.startswith("KAVAD_RUNTIME_PASSWORD="))
    path.write_text(content + "\nKAVAD_RUNTIME_PASSWORD=" + secrets.token_urlsafe(36) + "\n", encoding="utf-8")
    print(".env에 실행 전용 비밀번호를 생성했습니다. 값은 출력하지 않습니다.")


def main() -> None:
    parser = argparse.ArgumentParser(description="버전 고정 DB 스키마 이관")
    parser.add_argument("--prepare-env", type=Path)
    parser.add_argument("--rotate-password", action="store_true")
    args = parser.parse_args()
    if args.prepare_env:
        prepare_env(args.prepare_env, args.rotate_password)
        return
    target = create_engine(settings.DATABASE_URL, hide_parameters=True)
    try:
        changed = upgrade(target)
        apply_runtime_policy(target, os.environ["KAVAD_RUNTIME_PASSWORD"])
        print(f"스키마 {SCHEMA_REVISION}: {'갱신' if changed else '기존 버전 확인'}, 실행 권한 적용 완료")
    finally:
        target.dispose()


if __name__ == "__main__":
    main()
