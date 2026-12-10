"""현재 설치 버전 조회는 실행·이력 기록 없이 인증된 사용자에게 제공한다."""
import subprocess
from uuid import uuid4

from fastapi.testclient import TestClient

from auth import hash_password
from database import SessionLocal
from main import app
from models import AppUser, JobToolVersion, RunToolVersion, ToolVersion
from services import tool_versions


def test_platform_versions_reads_metadata_without_recording_history(client, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("설치 정보 조회에서 명령 실행 또는 소스 해시를 요청했습니다.")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(tool_versions, "source_digest", forbidden)
    monkeypatch.setenv("PGPASSWORD", "PRIVATE_PASSWORD_MARKER")
    monkeypatch.setenv("NCBI_API_KEY", "PRIVATE_KEY_MARKER")
    with SessionLocal() as db:
        before = [db.query(model).count() for model in (ToolVersion, RunToolVersion, JobToolVersion)]
    response = client.get("/api/system/versions")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["application_version"] == app.version
    assert data["checked_at"].endswith("+00:00") and data["adapter_mode"] == "mock"
    tools = {tool["name"]: tool for tool in data["tools"]}
    assert {"Python", "fastapi", "uvicorn", "sqlite", "openmm", "pdbfixer", "mdtraj"} <= tools.keys()
    assert tools["fastapi"]["version"] == tool_versions.metadata.version("fastapi")
    assert tools["sqlite"]["version"]
    for tool in tools.values():
        assert set(tool) == {"name", "category", "version", "status", "source"}
    assert "PRIVATE_PASSWORD_MARKER" not in response.text and "PRIVATE_KEY_MARKER" not in response.text
    with SessionLocal() as db:
        assert before == [db.query(model).count() for model in (ToolVersion, RunToolVersion, JobToolVersion)]


def test_platform_versions_marks_uninstalled_packages(client, monkeypatch):
    original = tool_versions.metadata.version

    def version(name):
        if name == "openmm":
            raise tool_versions.metadata.PackageNotFoundError(name)
        return original(name)

    monkeypatch.setattr(tool_versions.metadata, "version", version)
    data = client.get("/api/system/versions").json()
    openmm = next(tool for tool in data["tools"] if tool["name"] == "openmm")
    assert openmm["version"] is None and openmm["status"] == "NOT_INSTALLED"


def test_platform_versions_requires_login_and_allows_researchers(client):
    name = "version-reader-" + uuid4().hex[:8]
    password = "test-only-version-reader-password"
    with SessionLocal() as db:
        db.add(AppUser(username=name, password_hash=hash_password(password), role="researcher"))
        db.commit()
    with TestClient(app) as reader:
        assert reader.get("/api/system/versions").status_code == 401
        assert reader.post("/api/auth/login", json={"username": name, "password": password}).status_code == 200
        assert reader.get("/api/system/versions").status_code == 200
