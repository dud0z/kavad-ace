from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from config import settings

SCHEMA_REVISION = "20261109_02"


def create_runtime_engine(url: str) -> Engine:
    """실행 DB는 PostgreSQL만 허용한다. 격리 테스트 엔진은 테스트에서 주입한다."""
    if make_url(url).get_backend_name() != "postgresql":
        raise ValueError("실행 DB는 PostgreSQL만 지원합니다. SQLite는 격리 테스트·읽기 전용 이관 원본으로만 사용하세요.")
    return create_engine(url, pool_pre_ping=True, echo=False)


engine = create_runtime_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    with SessionLocal() as db:
        # API 요청의 첫 잠금부터 대기 예산을 적용한다. 워커의 긴 적재 세션과는 분리한다.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"),
                       {"timeout": f"{settings.RESOURCE_REQUEST_LOCK_TIMEOUT_MS}ms"})
        yield db


def ensure_schema() -> list[str]:
    """운영에서는 검증만 한다. DDL은 scripts.migrate_schema 전용 계정이 실행한다."""
    if engine.dialect.name == "sqlite":
        import models  # noqa: F401
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS immutable_run_snapshot
                BEFORE UPDATE OF profile_snapshot_json ON analysis_run
                WHEN NEW.profile_snapshot_json IS NOT OLD.profile_snapshot_json
                BEGIN SELECT RAISE(ABORT, '분석 스냅샷 변경 금지'); END""")
        return []
    with engine.connect() as connection:
        revision = connection.scalar(text("SELECT revision FROM schema_revision WHERE singleton = true"))
        if revision != SCHEMA_REVISION:
            raise RuntimeError("DB 스키마 버전이 다릅니다. 전용 이관 명령을 먼저 실행하세요.")
        unsafe = connection.scalar(text("""SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls
            FROM pg_roles WHERE rolname = current_user"""))
        if unsafe or connection.scalar(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")):
            raise RuntimeError("API·워커에는 DDL 권한이 없는 실행 전용 계정이 필요합니다.")
    return []
