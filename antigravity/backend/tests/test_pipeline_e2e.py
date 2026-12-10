"""Step 1 → Step 2 전체 흐름 E2E (mock 모드: 실제 NCBI/RCSB 응답 녹화본 사용)."""
import pytest

from database import SessionLocal
from job_engine import job_engine
from models import Job, utcnow
from tests.upload_helpers import upload_and_validate, commit_validated
from routers.profiles import load_default_profiles

REF_SEQ = "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG"


@pytest.fixture(scope="module")
def run(client):
    profiles = client.get("/api/pathogen-profiles").json()
    primary = profiles[0]
    project = client.post("/api/projects", json={"name": f"E2E {primary['code']}", "pathogen_profile_id": primary["id"]}).json()
    run = client.post(f"/api/projects/{project['id']}/runs", json={"label": "e2e"}).json()
    return run


def test_health_reports_mock_mode(client):
    health = client.get("/api/health").json()
    assert health["adapter_mode"] == "mock"
    assert "mafft" in health


def test_profiles_seeded_with_verified_cvv(client):
    seeds = {s["code"]: s for s in load_default_profiles()}
    profiles = {p["code"]: p for p in client.get("/api/pathogen-profiles").json()}
    assert set(profiles) >= set(seeds)
    for code, seed in seeds.items():
        assert profiles[code]["cvv_config_json"]["accession"] == seed["cvv_config_json"]["accession"]
        assert len(profiles[code]["cvv_config_json"]["sequence"]) == len(seed["cvv_config_json"]["sequence"])
    assert any(p.get("host_categories_json", {}).get("camel") == "Camelid" for p in profiles.values())
    assert len(client.get("/api/host-categories").json()) == 17


def test_ncbi_collect_ingests_real_metadata(client, run, wait):
    preview = client.get(f"/api/runs/{run['id']}/ncbi-query").json()
    assert "[Organism]" in preview["query"] and preview["estimated_count"] == 12 and preview["mode"] == "mock"

    accepted = client.post(f"/api/runs/{run['id']}/ncbi-collect", json={"max_results": 12}).json()
    job = wait(client, accepted["job_id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    result = job["result_json"]
    assert result["fetched"] == 12 and result["adapter_mode"] == "mock"
    # 동일 발병 사례의 동일 서열은 sequence_hash 기준으로 1건만 적재된다
    assert result["ingested"] + result["duplicates"] == 12 and 0 < result["ingested"] < 12
    run["ncbi_unique"] = result["ingested"]

    page = client.get(f"/api/runs/{run['id']}/sequences", params={"limit": 3}).json()
    assert page["total"] == run["ncbi_unique"] and len(page["items"]) == 3
    assert all(s["is_mock"] and s["country"] and s["collection_date"] for s in page["items"])

    # 재수집 → 서열 해시 기준 전부 중복 처리
    again = wait(client, client.post(f"/api/runs/{run['id']}/ncbi-collect", json={"max_results": 12}).json()["job_id"])
    assert again["result_json"]["ingested"] == 0 and again["result_json"]["duplicates"] == 12

    arts = client.get(f"/api/runs/{run['id']}/artifacts").json()
    assert {"GENPEPT_RAW", "FASTA", "METADATA_CSV"} <= {a["type"] for a in arts}
    assert len({a["sha256"] for a in arts if a["type"] == "FASTA"}) >= 1


def test_unmapped_host_report_and_manual_override(client, run):
    report = client.get(f"/api/runs/{run['id']}/host-report").json()
    duck = next(r for r in report if r["host_key"] == "duck")
    assert report[0]["rule"] == "unmapped" and duck["rule"] == "unmapped"

    res = client.put(f"/api/runs/{run['id']}/host-overrides",
                     json={"host_raw": "Duck", "category": "Avian-Domestic", "comment": "농장 오리"}).json()
    assert res["updated_sequences"] == duck["count"]
    dist = client.get(f"/api/runs/{run['id']}/host-distribution").json()
    assert dist["unmapped_count"] == 0 and len(dist["categories"]) == 17
    approvals = client.get(f"/api/runs/{run['id']}/approvals").json()
    assert any(a["approval_type"] == "HOST_MAPPING" and a["object_id"] == "duck" for a in approvals)

    bad = client.put(f"/api/runs/{run['id']}/host-overrides", json={"host_raw": "duck", "category": "Waterfowl"})
    assert bad.status_code == 422


def test_gisaid_upload_staging_validation_and_commit(client, run, wait):
    content = (
        ">Sample/Korea/1/2024|EPI_ISL_9001|2024-02-01|domestic duck\n" + REF_SEQ + "\n"
        ">Sample/Korea/2/2024|EPI_ISL_9002|2024-02-02|Human\n" + REF_SEQ[:-1] + "W\n"
        ">nuc|EPI_ISL_9003|2024-02-03|chicken\n" + "ACGT" * 20 + "\n"
    )
    report = upload_and_validate(client, wait, run["id"], "../../../evil.fasta", content)
    assert report["original_name"] == "evil.fasta"  # 경로 성분 제거 (SEC-04)
    assert report["valid_rows"] == 2 and report["total_rows"] == 3
    assert any(not row["valid"] for row in report["preview_items"])

    blocked = client.post(f"/api/runs/{run['id']}/upload-sessions", json={"original_name": "x.exe", "size_bytes": 2})
    assert blocked.status_code == 415

    committed = commit_validated(client, wait, run["id"], report["upload_id"])
    assert committed["imported_count"] == 2 and committed["skipped_invalid"] == 1 and committed["restricted"]
    page = client.get(f"/api/runs/{run['id']}/sequences", params={"source": "GISAID"}).json()
    assert page["total"] == 2 and all(s["restricted"] for s in page["items"])


def test_alignment_propagates_restricted_and_blocks_download(client, run, wait):
    mafft = client.post(f"/api/runs/{run['id']}/alignment", json={"engine": "mafft"})
    assert mafft.status_code in (200, 400), mafft.text
    if mafft.status_code == 200:
        # 설치된 엔진의 기존 작업이 종료된 뒤 다음 작업을 제출한다.
        completed = wait(client, mafft.json()["job_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error_message")

    accepted = client.post(f"/api/runs/{run['id']}/alignment", json={"engine": "builtin"}).json()
    job = wait(client, accepted["job_id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["result_json"]["restricted"] is True

    result = client.get(f"/api/runs/{run['id']}/alignment-result").json()
    assert result["engine"] == "builtin-star" and result["total_sequences"] == run["ncbi_unique"] + 2
    expected_acc = load_default_profiles()[0]["cvv_config_json"]["accession"]
    assert result["reference_meta"]["accession"] == expected_acc
    assert all(len(a["aligned_sequence"]) == result["msa_length"] for a in result["alignments"])
    assert all(0 < a["identity_to_cvv"] <= 100 for a in result["alignments"])

    msa = next(a for a in client.get(f"/api/runs/{run['id']}/artifacts").json() if a["type"] == "MSA")
    assert msa["restricted"]
    assert client.get(f"/api/artifacts/{msa['id']}/download").status_code == 403

    export = client.get(f"/api/runs/{run['id']}/sequences/export", params={"format": "fasta"})
    assert export.status_code == 200 and export.headers["x-excluded-restricted"] == "2"
    assert "EPI_ISL" not in export.text and export.text.count(">") == run["ncbi_unique"]


def test_alignment_with_sequence_reference(client, run, wait):
    first = client.get(f"/api/runs/{run['id']}/sequences", params={"limit": 1}).json()["items"][0]
    job = wait(client, client.post(f"/api/runs/{run['id']}/alignment", json={
        "reference": {"type": "sequence", "sequence_id": first["id"]}, "sources": ["NCBI"], "engine": "builtin",
    }).json()["job_id"])
    assert job["status"] == "SUCCEEDED"
    assert job["result_json"]["reference"]["sequence_id"] == first["id"]
    assert job["result_json"]["restricted"] is False


def test_structure_search_chain_validation_and_extraction(client, run, wait):
    job = wait(client, client.post(f"/api/runs/{run['id']}/structure-search", json={}).json()["job_id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    candidates = client.get(f"/api/runs/{run['id']}/pdb-candidates").json()
    assert len(candidates) == 2
    cand = candidates[0]
    chains = cand["metadata_json"]["chains"]
    assert chains and all(c["atoms"] > 0 for c in chains)
    assert cand["metadata_json"]["organisms"] and cand["metadata_json"]["best_chain"]
    assert client.get(f"/api/structures/{cand['id']}/file").status_code == 200

    bad = client.post(f"/api/runs/{run['id']}/structures/select",
                      json={"structure_id": cand["id"], "chain_id": "Z", "comment": "x"})
    assert bad.status_code == 400 and "CHAIN_NOT_FOUND" in bad.json()["detail"]

    chain = cand["metadata_json"]["best_chain"]
    sel = client.post(f"/api/runs/{run['id']}/structures/select",
                      json={"structure_id": cand["id"], "chain_id": chain, "comment": "최고 커버리지 체인"}).json()
    ext = wait(client, sel["job_id"])
    assert ext["status"] == "SUCCEEDED", ext.get("error_message")
    assert ext["result_json"]["atoms"] > 100

    rep = client.get(f"/api/runs/{run['id']}/representative-structure").json()
    assert rep["structure"]["chain_id"] == chain and rep["structure"]["metadata_json"]["extracted"]["atoms"] > 100
    art_id = ext["result_json"]["artifact_ids"][0]
    dl = client.get(f"/api/artifacts/{art_id}/download")
    assert dl.status_code == 200 and dl.headers["x-artifact-sha256"] == ext["result_json"]["sha256"]

    summary = client.get(f"/api/runs/{run['id']}/summary").json()
    assert summary["status"] == "STEP2_COMPLETED"
    assert summary["structures"]["representative"]["extracted"] is True
    assert summary["sequences"]["restricted"] == 2


def test_failed_job_can_be_retried(client, wait, monkeypatch, tmp_path):
    from config import settings
    # 등록 프로파일은 기본 fixture를 사용할 수 있으므로 전체 fixture 부재를 주입한다.
    monkeypatch.setattr(settings, "FIXTURE_DIR", tmp_path)
    profile = client.post("/api/pathogen-profiles", json={
        "name": "Test profile", "code": "TESTP", "target_protein": "X",
        "collection_rules_json": {"organism": "Gallus gallus"},
        "cvv_config_json": {"name": "ref", "sequence": REF_SEQ},
    }).json()
    project = client.post("/api/projects", json={"name": "retry", "pathogen_profile_id": profile["id"]}).json()
    run = client.post(f"/api/projects/{project['id']}/runs", json={}).json()

    failed = wait(client, client.post(f"/api/runs/{run['id']}/ncbi-collect", json={}).json()["job_id"])
    assert failed["status"] == "FAILED" and failed["error_class"] == "MOCK_FIXTURE_MISSING"
    assert client.get(f"/api/runs/{run['id']}/sequences").json()["total"] == 0  # 대체할 fixture도 없는 경우 명시적 실패

    retried = client.post(f"/api/jobs/{failed['id']}/retry").json()
    second = wait(client, retried["job_id"])
    assert second["retry_of"] == failed["id"] and second["params_json"]["query"] == failed["params_json"]["query"]
    assert client.post(f"/api/jobs/{second['id']}/cancel").status_code == 400


def test_stale_jobs_require_execution_confirmation(client, run):
    with SessionLocal() as db:
        db.add(Job(id="J-STALE-0001", run_id=run["id"], job_type="STALE_CHECK_TEST", status="RUNNING", queued_at=utcnow()))
        db.commit()
    assert job_engine.recover_stale_jobs() >= 1
    job = client.get("/api/jobs/J-STALE-0001").json()
    assert job["status"] == "RUNNING" and job["error_class"] is None and job["ended_at"] is None
    assert "EXECUTION_CHECK_REQUIRED" in job["logs"]


def test_legacy_unverified_chains_are_not_selectable(client, run):
    """v1.0 데이터의 하드코딩 체인 목록(['A','B','C'])은 검증된 체인으로 취급하지 않는다."""
    from models import Structure
    with SessionLocal() as db:
        legacy = Structure(run_id=run["id"], pdb_id="9ZZZ", is_representative=False,
                           metadata_json={"chains": ["A", "B", "C"], "organism": "Gallus gallus"})
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    listed = next(s for s in client.get(f"/api/runs/{run['id']}/pdb-candidates").json() if s["id"] == legacy_id)
    assert listed["metadata_json"]["chains"] == []
    assert listed["metadata_json"]["legacy_unverified_chains"] == ["A", "B", "C"]
    res = client.post(f"/api/runs/{run['id']}/structures/select", json={"structure_id": legacy_id, "chain_id": "A"})
    assert res.status_code == 409
