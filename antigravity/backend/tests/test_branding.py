"""플랫폼 표시명만 검증하며 사용자 데이터나 외부 분석 도구는 사용하지 않는다."""
from auth import COOKIE_NAME
from celery_app import celery_app
from config import settings
from database import SessionLocal
from main import app, health_check
from services.tool_versions import collect_tools


def test_api_documents_use_platform_name():
    info = app.openapi()["info"]
    assert settings.PROJECT_NAME == "KAVAD-ACE"
    assert info["title"] == "KAVAD-ACE"
    assert info["description"] == "Antigen Candidate Evaluation Platform · 항원 후보 평가 플랫폼"


def test_source_metadata_uses_platform_name():
    with SessionLocal() as db:
        source = next(tool for tool in collect_tools(db) if tool["source"] == "source-sha256")
    assert source["name"] == "KAVAD-ACE 백엔드 소스"


def test_runtime_identifiers_remain_compatible():
    assert COOKIE_NAME == "kavad_session"
    assert celery_app.conf.task_default_queue == "kavad"
    assert health_check()["service"] == "kavad-backend"
