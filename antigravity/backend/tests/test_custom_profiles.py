"""자유 설정과 관리자 프로파일 API. 공개 비병원성 샘플·Mock만 사용한다."""
import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from adapters.ncbi_adapter import MockNcbiAdapter, get_ncbi_adapter
from adapters.rcsb_adapter import MockRcsbAdapter, get_rcsb_adapter
from auth import hash_password
from config import settings
from database import SessionLocal
from job_engine import JobError
from main import app
from models import AppUser, PathogenProfile
from routers.profiles import ensure_custom_profile, seed_profiles


def new_project(client, **fields):
    response = client.post("/api/projects", json={"name": "자유설정-" + uuid4().hex[:12], **fields})
    assert response.status_code == 200, response.text
    return response.json()


def new_run(client, project=None, **parameters):
    project = project or new_project(client)
    response = client.post(f"/api/projects/{project['id']}/runs", json={"parameters": parameters})
    assert response.status_code == 200, response.text
    return response.json()


def new_profile(client, endpoint="/api/admin/profiles", **fields):
    key = uuid4().hex[:12]
    response = client.post(endpoint, json={"code": "PUBLIC-" + key, "name": "공개 단백질 " + key,
                                          "target_protein": "Ubiquitin", **fields})
    assert response.status_code == 200, response.text
    return response.json()


def test_custom_project_snapshot_and_dashboard(client):
    original_active = [row["id"] for row in client.get("/api/pathogen-profiles").json()]
    project = new_project(client, target_protein="Ubiquitin", description="사용자 메모")
    assert project["profile"]["code"] == "CUSTOM"
    assert project["profile"]["active"] is False
    assert project["description"] == "대상 단백질: Ubiquitin\n사용자 메모"
    run = new_run(client, project)
    snapshot = run["profile_snapshot_json"]
    assert snapshot["is_custom"] is True and snapshot["target_protein"] == "Ubiquitin"
    assert run["parameters_json"]["target_protein"] == "Ubiquitin"
    assert client.get(f"/api/runs/{run['id']}/summary").json()["profile"]["outdated"] is False
    dashboard = client.get("/api/dashboard/results", params={"q": project["name"]}).json()
    assert dashboard["total"] == 1
    assert dashboard["items"][0]["latest_run_id"] == run["id"]
    assert dashboard["items"][0]["profile_code"] == "CUSTOM"
    assert dashboard["items"][0]["target_protein"] == "Ubiquitin"
    assert [row["id"] for row in client.get("/api/pathogen-profiles").json()] == original_active
    assert all(row["code"] != "CUSTOM" for row in client.get("/api/admin/profiles").json())
    other = new_project(client, pathogen_profile_id=None, target_protein="SCAP")
    assert other["pathogen_profile_id"] == project["pathogen_profile_id"]
    assert new_run(client, other)["profile_snapshot_json"]["target_protein"] == "SCAP"
    assert client.get(f"/api/runs/{run['id']}").json()["profile_snapshot_json"] == snapshot
    with SessionLocal() as db:
        assert ensure_custom_profile(db).id == project["pathogen_profile_id"]
        assert db.query(PathogenProfile).filter_by(code="CUSTOM").count() == 1


def test_custom_initial_rules_are_captured_once(client):
    project = new_project(client, target_protein="프로젝트 기본값")
    parameters = {"target_protein": "Ubiquitin", "custom_collection_rules": {"gene": "UBB"},
                  "custom_structure_rules": {"query": "1UBQ"},
                  "custom_cvv": {"name": "공개 테스트 참조", "sequence": "MQIFVKTLTGKTITLEVEPSD"}}
    run = new_run(client, project, **parameters)
    snapshot = run["profile_snapshot_json"]
    assert snapshot["collection_rules"] == parameters["custom_collection_rules"]
    assert snapshot["structure_rules"] == parameters["custom_structure_rules"]
    assert snapshot["cvv_config"] == parameters["custom_cvv"]
    assert snapshot["target_protein"] == "Ubiquitin"
    assert client.get(f"/api/runs/{run['id']}/ncbi-query").json()["query"] == "UBB[Gene Name]"
    invalid_cases: tuple[dict[str, object], ...] = (
        {"custom_collection_rules": []}, {"custom_structure_rules": {"query": 123}},
        {"target_protein": " "}, {"custom_cvv": {"sequence": 123}},
    )
    for bad in invalid_cases:
        response = client.post(f"/api/projects/{project['id']}/runs", json={"parameters": bad})
        assert response.status_code == 422, response.text


def test_structured_collection_preview_persistence_and_mock_fallback(client, wait):
    run = new_run(client)
    base = f"/api/runs/{run['id']}"
    snapshot = run["profile_snapshot_json"]
    rules = {"organism": "Gallus gallus", "gene": "SCAP", "length_min": 250, "length_max": 320}
    preview = client.get(base + "/ncbi-query", params=rules)
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert result["query"] == '"Gallus gallus"[Organism] AND SCAP[Gene Name] AND 250:320[SLEN]'
    assert result["mode"] == "mock" and result["is_placeholder"] is True
    assert result["estimated_count"] > 0 and result["fixture_profile_code"] != "CUSTOM"
    assert "custom_collection_rules" not in client.get(base).json()["parameters_json"]  # 미리보기는 읽기 전용
    accepted = client.post(base + "/ncbi-collect", json={**rules, "max_results": 3})
    assert accepted.status_code == 200, accepted.text
    job = wait(client, accepted.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    assert job["params_json"]["query"] == result["query"]
    assert job["result_json"]["is_placeholder"] is True
    assert job["result_json"]["fixture_profile_code"] == result["fixture_profile_code"]
    updated = client.get(base).json()
    assert updated["parameters_json"]["custom_collection_rules"] == rules
    assert updated["profile_snapshot_json"] == snapshot
    assert client.get(base + "/ncbi-query").json()["query"] == result["query"]
    assert all(row["is_mock"] for row in client.get(base + "/sequences").json()["items"])


def test_ncbi_rule_priority_and_raw_query_reuse(client, wait):
    profile = new_profile(client, collection_rules_json={"organism": "Gallus gallus", "gene": "SCAP"})
    project = new_project(client, pathogen_profile_id=profile["id"])
    run = new_run(client, project, custom_collection_rules={"gene": "UBB"})
    base = f"/api/runs/{run['id']}"
    assert client.get(base + "/ncbi-query").json()["query"] == "UBB[Gene Name]"
    assert client.get(base + "/ncbi-query", params={"protein_name": "ubiquitin"}).json()["query"] == '"ubiquitin"[Protein Name]'
    assert client.get(base + "/ncbi-query", params={"gene": "SCAP", "query_override": "1UBQ[All Fields]"}).json()["query"] == "(1UBQ[All Fields])"
    terms = client.get(base + "/ncbi-query", params=[("gene", "UBB"), ("extra_terms", "reviewed[filter]"), ("extra_terms", "srcdb_refseq[PROP]")]).json()
    assert terms["query"] == "reviewed[filter] AND srcdb_refseq[PROP] AND UBB[Gene Name]"
    job = wait(client, client.post(base + "/ncbi-collect", json={"query_override": "UBB[Gene Name]", "max_results": 1}).json()["job_id"])
    assert job["status"] == "SUCCEEDED" and job["result_json"]["is_placeholder"] is True
    assert client.get(base + "/ncbi-query").json()["query"] == "(UBB[Gene Name])"
    fallback_run = new_run(client, project)
    query = client.get(f"/api/runs/{fallback_run['id']}/ncbi-query").json()["query"]
    assert '"Gallus gallus"[Organism]' in query and "SCAP[Gene Name]" in query


@pytest.mark.parametrize("fields", [{}, {"gene": " "}, {"length_min": 0}, {"length_min": 320, "length_max": 250},
                                   {"date_from": "2026-02-01", "date_to": "2026-01-01", "gene": "UBB"}])
def test_empty_or_invalid_ncbi_queries_reject_without_jobs(client, fields):
    run = new_run(client)
    base = f"/api/runs/{run['id']}"
    for response in (client.get(base + "/ncbi-query", params=fields), client.post(base + "/ncbi-collect", json=fields)):
        assert response.status_code == 422, response.text
        if not fields:
            assert "생물종(Organism)" in response.text
    assert client.get(base + "/jobs").json() == []
    assert client.get(base).json()["parameters_json"] == {}


def test_custom_rcsb_requires_query_and_preserves_fallback_provenance(client, wait):
    run = new_run(client)
    base = f"/api/runs/{run['id']}"
    rejected = client.post(base + "/structure-search", json={})
    assert rejected.status_code == 422 and "검색할 단백질명" in rejected.text
    accepted = client.post(base + "/structure-search", json={"query": "1UBQ", "max_results": 1})
    job = wait(client, accepted.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    assert job["params_json"]["query"] == "1UBQ"
    assert job["result_json"]["is_placeholder"] is True
    candidate = client.get(base + "/pdb-candidates").json()[0]
    assert candidate["is_mock"] and candidate["metadata_json"]["is_placeholder"]
    project = new_project(client, target_protein="Ubiquitin")
    targeted = new_run(client, project)
    job = wait(client, client.post(f"/api/runs/{targeted['id']}/structure-search", json={"max_results": 1}).json()["job_id"])
    assert job["status"] == "SUCCEEDED" and job["params_json"]["query"] == "Ubiquitin"


def test_admin_profile_lifecycle_and_immutable_runs(client):
    profile = new_profile(client, collection_rules_json={"gene": "UBB"})
    project = new_project(client, pathogen_profile_id=profile["id"])
    run = new_run(client, project)
    endpoint = f"/api/pathogen-profiles/{profile['id']}"
    changed = client.patch(endpoint, json={"collection_rules_json": {"organism": "Homo sapiens", "gene": "UBB"}})
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == "1.0.1"
    summary = client.get(f"/api/runs/{run['id']}/summary").json()
    assert summary["profile"]["outdated"] is True and summary["profile"]["version"] == "1.0.0"
    assert client.get(f"/api/runs/{run['id']}").json()["profile_snapshot_json"] == run["profile_snapshot_json"]
    assert client.patch(endpoint, json={"target_protein": "Ubiquitin", "version": "1.0.1"}).json()["version"] == "1.0.1"
    explicit = client.patch(endpoint, json={"target_protein": "Ubiquitin reference", "version": "2.0.0"})
    assert explicit.json()["version"] == "2.0.0"
    assert client.patch(endpoint, json={"version": "1.0.0"}).status_code == 422
    row = next(row for row in client.get("/api/admin/profiles").json() if row["id"] == profile["id"])
    assert row["project_count"] == 1 and row["active"]
    deleted = client.delete(endpoint)
    assert deleted.json() == {"id": profile["id"], "action": "deactivated", "project_count": 1, "active": False}
    assert all(row["id"] != profile["id"] for row in client.get("/api/pathogen-profiles").json())
    assert client.get(f"/api/projects/{project['id']}").status_code == 200
    assert client.post("/api/projects", json={"name": "비활성 신규 프로젝트", "pathogen_profile_id": profile["id"]}).status_code == 409
    unused = new_profile(client, endpoint="/api/pathogen-profiles")
    assert client.delete(f"/api/pathogen-profiles/{unused['id']}").json() == {"id": unused["id"], "action": "deleted", "project_count": 0}
    with SessionLocal() as db:
        assert db.get(PathogenProfile, unused["id"]) is None


@pytest.mark.parametrize("rules", [{"length_range": [1, 100]}, {"organism": 1}, {"gene": "UBB", "length_range": [30, 10]},
                                  {"gene": "UBB", "extra_terms": "invalid"}, {"gene": "UBB", "length_min": 0}])
def test_admin_rejects_malformed_collection_rules_on_create_and_patch(client, rules):
    profile = new_profile(client)
    response = client.patch(f"/api/pathogen-profiles/{profile['id']}", json={"collection_rules_json": rules})
    assert response.status_code == 422, response.text
    response = client.post("/api/admin/profiles", json={"name": "잘못된 규칙", "code": "BAD-RULES", "target_protein": "Ubiquitin", "collection_rules_json": rules})
    assert response.status_code == 422, response.text


def test_reserved_profile_and_patch_validation(client):
    custom = new_project(client)["profile"]
    for path in ("/api/pathogen-profiles", "/api/admin/profiles", "/api/antigen-profiles"):
        response = client.post(path, json={"name": "예약 코드", "code": "CUSTOM", "target_protein": "Ubiquitin"})
        assert response.status_code == 400 and "시스템 예약 코드" in response.text
        assert client.patch(f"{path}/{custom['id']}", json={"active": True}).status_code == 400
        assert client.delete(f"{path}/{custom['id']}").status_code == 400
    profile = new_profile(client)
    for change in ({"name": None}, {"code": "OTHER"}, {"host_categories_json": {"human": "invalid"}}, {"cvv_config_json": {"name": "empty"}}):
        assert client.patch(f"/api/pathogen-profiles/{profile['id']}", json=change).status_code == 422


def test_researcher_cannot_mutate_profile_subpaths_or_read_admin_list(client):
    password = "profile-test-only-password"
    with SessionLocal() as db:
        account = AppUser(username="profile-researcher-" + uuid4().hex[:8], role="researcher", password_hash=hash_password(password))
        db.add(account)
        db.commit()
        name = account.username
    with TestClient(app) as researcher:
        login = researcher.post("/api/auth/login", json={"username": name, "password": password})
        assert login.status_code == 200, login.text
        researcher.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        assert researcher.get("/api/admin/profiles").status_code == 403
        assert researcher.get("/api/pathogen-profiles").status_code == 200
        for base in ("/api/pathogen-profiles", "/api/antigen-profiles", "/api/admin/profiles"):
            for method, path in (("POST", base), ("PATCH", base + "/1"), ("PUT", base + "/1"), ("DELETE", base + "/1")):
                assert researcher.request(method, path, json={}).status_code == 403
        assert researcher.post("/api/projects", json={"name": "연구자 자유 설정"}).status_code == 200


def test_mock_missing_fixture_and_real_mode_remain_explicit(monkeypatch, tmp_path):
    for adapter in (MockNcbiAdapter("UNREGISTERED-CODE"), MockRcsbAdapter("UNREGISTERED-CODE")):
        with pytest.raises(JobError) as error:
            asyncio.run(adapter.count("UBB") if isinstance(adapter, MockNcbiAdapter) else adapter.search("1UBQ", 1))
        assert error.value.code == "MOCK_FIXTURE_MISSING"
    monkeypatch.setattr(settings, "FIXTURE_DIR", tmp_path)
    with pytest.raises(JobError) as error:
        asyncio.run(MockNcbiAdapter("CUSTOM").count("UBB"))
    assert error.value.code == "MOCK_FIXTURE_MISSING"
    with pytest.raises(JobError) as error:
        asyncio.run(MockRcsbAdapter("CUSTOM").search("1UBQ", 1))
    assert error.value.code == "MOCK_FIXTURE_MISSING"
    monkeypatch.setattr(settings, "ADAPTER_MODE", "real")
    assert get_ncbi_adapter("CUSTOM", allow_fixture_fallback=True).mode == "real"
    assert get_rcsb_adapter("CUSTOM", allow_fixture_fallback=True).mode == "real"


def test_seed_does_not_revert_admin_edits_or_activation(client, monkeypatch):
    profile = new_profile(client, active=False, version="2.0.0")
    monkeypatch.setattr("routers.profiles.load_default_profiles", lambda: [{"code": profile["code"], "name": "이전 이름",
                        "target_protein": "Ubiquitin", "version": "1.0.0"}])
    with SessionLocal() as db:
        seed_profiles(db)
        saved = db.get(PathogenProfile, profile["id"])
        assert saved is not None
        assert saved.name == profile["name"] and saved.version == "2.0.0" and saved.active is False
