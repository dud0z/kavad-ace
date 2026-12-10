"""버전 메타데이터 기록만 검사하며 분석 도구·서열 입력은 사용하지 않는다."""
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from database import SessionLocal
from job_engine import JobContext, job_engine
from models import AnalysisRun, Job, Project, ToolVersion
from services import tool_versions as versions


@pytest.fixture
def version_run(client):
    with SessionLocal() as db:
        project = Project(name="버전 메타데이터", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={})
        db.add(run)
        db.commit()
        return run.id


def test_create_run_records_api_environment(client):
    profile = client.get("/api/pathogen-profiles").json()[0]
    project = client.post("/api/projects", json={"name": "버전 API", "pathogen_profile_id": profile["id"]}).json()
    run = client.post(f"/api/projects/{project['id']}/runs", json={}).json()
    response = client.get(f"/api/runs/{run['id']}/tool-versions")
    assert response.status_code == 200
    data = response.json()
    assert data["scope"] == "run_creation" and data["captured_at"] and data["adapter_mode"] == "mock"
    python = next(tool for tool in data["tools"] if tool["name"] == "Python")
    assert python["version"] and python["status"] == "KNOWN"
    assert {"openmm", "pdbfixer", "mdtraj"} <= {tool["name"] for tool in data["tools"]}


def test_existing_targets_are_not_backfilled(version_run, client):
    with SessionLocal() as db:
        db.add(Job(id="VERSION-LEGACY", run_id=version_run, job_type="SOFTWARE_METADATA", status="SUCCEEDED"))
        db.commit()
    for url in (f"/api/runs/{version_run}/tool-versions", "/api/jobs/VERSION-LEGACY/tool-versions"):
        data = client.get(url).json()
        assert data["tools"] == [] and data["captured_at"] is None
    assert client.get("/api/runs/999999/tool-versions").status_code == 404
    assert client.get("/api/jobs/VERSION-MISSING/tool-versions").status_code == 404


def test_immutable_snapshots_and_retry_versions(version_run):
    first = versions.evidence("TEST-METADATA", "package", "test-1", "unit-test")
    second = versions.evidence("TEST-METADATA", "package", "test-2", "unit-test")
    with SessionLocal() as db:
        assert versions.capture_versions(db, "run_creation", version_run, [first])
        assert not versions.capture_versions(db, "run_creation", version_run, [second])
        db.add_all([Job(id="VERSION-FIRST", run_id=version_run, job_type="SOFTWARE_METADATA", status="SUCCEEDED"),
                    Job(id="VERSION-RETRY", run_id=version_run, job_type="SOFTWARE_METADATA", status="SUCCEEDED", retry_of="VERSION-FIRST")])
        db.flush()
        versions.capture_versions(db, "job_start", "VERSION-FIRST", [first])
        versions.capture_versions(db, "job_start", "VERSION-RETRY", [second])
        db.commit()
        assert versions.read_versions(db, "run_creation", version_run)["tools"][0]["version"] == "test-1"
        assert versions.read_versions(db, "job_start", "VERSION-FIRST")["tools"][0]["version"] == "test-1"
        assert versions.read_versions(db, "job_start", "VERSION-RETRY")["tools"][0]["version"] == "test-2"
        assert db.query(ToolVersion).filter_by(name="TEST-METADATA").count() == 2


def test_worker_records_environment_at_execution(version_run, client, wait):
    async def handler(ctx: JobContext) -> None:
        ctx.set_result(checked=True)
    job_engine.register("VERSION-WORKER-METADATA")(handler)
    with SessionLocal() as db:
        job_id = job_engine.enqueue(db, version_run, "VERSION-WORKER-METADATA").id
    assert wait(client, job_id)["status"] == "SUCCEEDED"
    data = client.get(f"/api/jobs/{job_id}/tool-versions").json()
    assert data["scope"] == "job_start" and data["captured_at"]
    assert any(tool["name"] == "Python" for tool in data["tools"])
    assert {"openmm", "pdbfixer", "mdtraj"} <= {tool["name"] for tool in data["tools"]}


def test_metadata_does_not_execute_commands_or_publish_environment_secrets(version_run, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("버전 수집에서 외부 명령을 실행했습니다.")
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(versions.shutil, "which", lambda _: "/private/command-marker")
    monkeypatch.setenv("PGPASSWORD", "PRIVATE_PASSWORD_MARKER")
    monkeypatch.setenv("NCBI_API_KEY", "PRIVATE_API_KEY_MARKER")
    with SessionLocal() as db:
        data = versions.collect_tools(db)
    raw = json.dumps(data)
    assert "PRIVATE_PASSWORD_MARKER" not in raw and "PRIVATE_API_KEY_MARKER" not in raw and "/private/command-marker" not in raw
    commands = [entry for entry in data if entry["source"] == "command-presence"]
    assert commands and all(entry["version"] is None and entry["status"] == "UNKNOWN" for entry in commands)


def test_concurrent_registry_insert_is_deduplicated(version_run):
    entry = versions.evidence("CONCURRENT-METADATA", "package", "test", "unit-test", first=True, second=False)
    barrier = threading.Barrier(2)
    def insert() -> int:
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            tool = versions.register_tool(db, entry)
            db.commit()
            return tool.id
    with ThreadPoolExecutor(max_workers=2) as executor:
        ids = list(executor.map(lambda _: insert(), range(2)))
    assert ids[0] == ids[1]


@pytest.mark.parametrize("installed", [True, False])
def test_md_versions_use_package_metadata_only(version_run, monkeypatch, installed):
    original = versions.metadata.version
    md_names = {"openmm", "pdbfixer", "mdtraj"}

    def package_version(name):
        if name not in md_names:
            return original(name)
        if not installed:
            raise versions.metadata.PackageNotFoundError(name)
        return "test-1.2.3"

    monkeypatch.setattr(versions.metadata, "version", package_version)
    with SessionLocal() as db:
        entries = {entry["name"]: entry for entry in versions.collect_tools(db) if entry["name"] in md_names}
    assert set(entries) == md_names
    for entry in entries.values():
        assert entry["source"] == "installed-package" and entry["category"] == "package"
        assert entry["version"] == ("test-1.2.3" if installed else None)
        assert entry["status"] == ("KNOWN" if installed else "NOT_INSTALLED")
