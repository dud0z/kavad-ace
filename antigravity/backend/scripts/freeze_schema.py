"""새 리비전 작성 시 SQL 명세를 출력한다. 기존 이관 파일은 덮어쓰지 않는다."""
import json
from typing import Any
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable
from database import Base
import models  # noqa: F401

GUARDS = [
    """CREATE OR REPLACE FUNCTION kavad_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN IF NEW.profile_snapshot_json::jsonb IS DISTINCT FROM OLD.profile_snapshot_json::jsonb
          OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN
      RAISE EXCEPTION '기존 분석 스냅샷 및 프로젝트 변경 금지'; END IF; RETURN NEW; END $$""",
    "CREATE TRIGGER immutable_run_snapshot BEFORE UPDATE ON analysis_run FOR EACH ROW EXECUTE FUNCTION kavad_snapshot_guard()",
    """CREATE OR REPLACE FUNCTION kavad_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN IF to_jsonb(NEW)->TG_ARGV[0] IS DISTINCT FROM to_jsonb(OLD)->TG_ARGV[0] THEN
      RAISE EXCEPTION '기존 레코드 소속 변경 금지'; END IF; RETURN NEW; END $$""",
    """CREATE OR REPLACE FUNCTION kavad_artifact_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN IF NEW.artifact_id IS NOT NULL AND NOT EXISTS
      (SELECT 1 FROM artifact a JOIN job j ON j.id=a.job_id WHERE a.id=NEW.artifact_id AND j.run_id=NEW.run_id)
      THEN RAISE EXCEPTION '다른 분석의 산출물 참조 금지'; END IF; RETURN NEW; END $$""",
    """CREATE OR REPLACE FUNCTION kavad_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION '감사 기록 수정 및 삭제 금지'; END $$""",
    "CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_event FOR EACH STATEMENT EXECUTE FUNCTION kavad_audit_guard()",
]
for table, column in (("job", "run_id"), ("upload_file", "run_id"), ("artifact", "job_id"),
                      ("result_batch", "run_id"), ("result_batch", "epitope_type")):
    GUARDS.append(f"CREATE TRIGGER immutable_{table}_{column} BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION kavad_scope_guard('{column}')")
for table in ("structure", "result_batch"):
    GUARDS.append(f"CREATE TRIGGER scoped_{table}_artifact BEFORE INSERT OR UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION kavad_artifact_scope_guard()")


def frozen_spec():
    dialect = postgresql.dialect()
    tables: list[dict[str, Any]] = []
    foreign_keys: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        columns: list[dict[str, Any]] = []
        constraints: list[dict[str, Any]] = []
        for column in table.columns:
            columns.append({"name": column.name, "nullable": column.nullable,
                            "default": str(getattr(column.server_default, "arg", "")) if column.server_default else None,
                            "add": f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column.type.compile(dialect=dialect)}'})
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                name = constraint.name or f"fk_{table.name}_{'_'.join(constraint.column_keys)}"
                constraint.name = name
                foreign_keys.append({"table": table.name, "columns": list(constraint.column_keys),
                    "parent": constraint.elements[0].column.table.name,
                    "parent_columns": [element.column.name for element in constraint.elements],
                    "sql": str(AddConstraint(constraint).compile(dialect=dialect))})
            elif isinstance(constraint, (CheckConstraint, UniqueConstraint)) and constraint.name:
                constraints.append({"name": constraint.name, "foreign": False,
                                    "sql": str(AddConstraint(constraint).compile(dialect=dialect))})
        # AddConstraint는 원본 제약을 create에서 제외시키므로 생성용 DDL은 별도로 포함한다.
        create = str(CreateTable(table, include_foreign_key_constraints=[]).compile(dialect=dialect))
        for definition in constraints:
            clause = definition["sql"].split(" ADD ", 1)[1]
            create = create.rstrip().removesuffix(")") + ",\n\t" + clause + "\n)\n"
        indexes = [str(CreateIndex(index, if_not_exists=True).compile(dialect=dialect)) for index in table.indexes]
        tables.append({"name": table.name, "create": create, "columns": columns,
                       "constraints": sorted(constraints, key=lambda c: c["name"]), "indexes": sorted(indexes)})
    return {"revision": "20261019_01", "tables": tables, "foreign_keys": sorted(foreign_keys, key=lambda c: (c["table"], c["sql"])), "guards": GUARDS}


if __name__ == "__main__":
    print(json.dumps(frozen_spec(), ensure_ascii=False, indent=2))
