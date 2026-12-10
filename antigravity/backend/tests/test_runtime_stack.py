"""실행 DB의 스택 계약과 테스트 DB 격리를 검사하며 운영 DB에는 연결하지 않는다."""
import pytest
from sqlalchemy.engine import make_url

import database
from config import settings


@pytest.mark.parametrize("url", ["sqlite:///:memory:", "sqlite:///unused.db", "mysql://unused/unused"])
def test_runtime_rejects_non_postgresql_before_creating_engine(url, monkeypatch):
    def unexpected_connection(*args, **kwargs):
        raise AssertionError("지원하지 않는 DB 엔진 생성 경로에 진입했습니다.")
    monkeypatch.setattr(database, "create_engine", unexpected_connection)
    with pytest.raises(ValueError, match="실행 DB는 PostgreSQL만 지원"):
        database.create_runtime_engine(url)


def test_runtime_passes_postgresql_to_engine_factory(monkeypatch):
    captured: dict[str, object] = {}
    sentinel = object()

    def capture(url, **kwargs):
        captured.update(url=url, **kwargs)
        return sentinel

    monkeypatch.setattr(database, "create_engine", capture)
    url = "postgresql+psycopg://test-only@127.0.0.1:1/unused"
    assert database.create_runtime_engine(url) is sentinel
    assert captured == {"url": url, "pool_pre_ping": True, "echo": False}


def test_sqlite_engine_is_injected_only_by_test_setup():
    assert make_url(settings.DATABASE_URL).get_backend_name() == "postgresql"
    assert database.engine.dialect.name == "sqlite"
    assert database.SessionLocal.kw["bind"] is database.engine
