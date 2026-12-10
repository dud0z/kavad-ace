"""임시 복구한 구 PostgreSQL과 갱신된 운영 DB를 읽기 전용으로 대조한다."""
import argparse
from sqlalchemy import MetaData, create_engine, select, text
from sqlalchemy.engine import make_url
from config import settings

DEFAULTS = {("structure", "is_representative"): False, ("job", "status"): "QUEUED", ("job", "progress"): 0,
            ("project", "status"): "ACTIVE", ("analysis_run", "status"): "INITIALIZED", ("approval", "decision"): "APPROVED",
            ("upload_file", "validation_status"): "PENDING", ("upload_file", "total_rows"): 0,
            ("upload_file", "valid_rows"): 0, ("upload_file", "warning_rows"): 0}


def main():
    parser = argparse.ArgumentParser(description="구 PostgreSQL 스냅샷 보존 확인")
    parser.add_argument("--source-database", required=True)
    args = parser.parse_args()
    if not args.source_database.startswith("kavad_upgrade_check_") or not args.source_database.replace("_", "").isalnum():
        raise ValueError("격리 복구한 검증 DB만 원본으로 지정할 수 있습니다.")
    source = create_engine(make_url(settings.DATABASE_URL).set(database=args.source_database), hide_parameters=True,
                           execution_options={"postgresql_readonly": True})
    target = create_engine(settings.DATABASE_URL, hide_parameters=True, execution_options={"postgresql_readonly": True})
    before, after = MetaData(), MetaData()
    before.reflect(source)
    after.reflect(target)
    report = {}
    try:
        with source.connect() as src, target.connect() as dst:
            for name, table in before.tables.items():
                keys = [column.name for column in table.primary_key.columns]
                count = 0
                for row in src.execute(select(table)).mappings():
                    query = select(after.tables[name])
                    for key in keys:
                        query = query.where(after.tables[name].c[key] == row[key])
                    current = dst.execute(query).mappings().one()
                    for field, original in row.items():
                        if name == "job" and field == "logs":
                            actual = dst.scalar(text("SELECT COALESCE(string_agg(message,'' ORDER BY id),'') FROM job_log WHERE job_id=:id"), {"id": row["id"]})
                            expected = original or ""
                        else:
                            actual, expected = current[field], original
                            if original is None and field == "restricted":
                                expected = True
                            elif original is None and (name, field) in DEFAULTS:
                                expected = DEFAULTS[(name, field)]
                        if actual != expected:
                            raise ValueError(f"기존 자료 불일치: {name}.{field}")
                    count += 1
                report[name] = count
        print(f"읽기 전용 대조 통과: {len(report)}개 원본 테이블, {sum(report.values())}개 기존 행의 값 보존")
    finally:
        source.dispose()
        target.dispose()


if __name__ == "__main__":
    main()
