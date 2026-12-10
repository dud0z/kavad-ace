"""저장된 결과 표시만 검증한다. 서열 생성이나 외부 분석을 실행하지 않는다."""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event

from database import SessionLocal
from models import AnalysisRun, EpitopePrediction, Job, PathogenProfile, Project, ResultBatch, Structure
from services.dashboard import results_dashboard


@pytest.fixture
def scenario(client):
    name = "대시보드-" + uuid4().hex[:10]
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name=name, pathogen_profile_id=profile.id, owner_name="공동 연구자")
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={
            "name": "생성 당시 프로파일", "code": "DISPLAY", "version": "0.1", "target_protein": "공개 데이터",
        })
        db.add(run)
        db.commit()
        return {"name": name, "project_id": project.id, "run_id": run.id, "profile_id": profile.id}


def batch(db, run_id, kind, coordinates=(), *, at=None, current=True, placeholder=False, method="파일 파서"):
    item = ResultBatch(run_id=run_id, epitope_type=kind, is_current=current,
                       created_at=at or datetime(2026, 10, 30), provenance_json={"is_placeholder": placeholder})
    db.add(item)
    db.flush()
    for pos, chain, insertion, hit in coordinates:
        db.add(EpitopePrediction(run_id=run_id, batch_id=item.id, epitope_type=kind, method=method,
                                residue_number=pos, residue_code_1="-", score=0, is_epitope=hit,
                                metadata_json={"chain": chain, "insertion_code": insertion, "is_placeholder": placeholder}))
    return item


def dashboard(client, scenario, **params):
    response = client.get("/api/dashboard/results", params={"q": scenario["name"], **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_coordinate_counts_match_detail_and_summary(client, scenario):
    run_id = scenario["run_id"]
    with SessionLocal() as db:
        batch(db, run_id, "B_CELL", [(42, "A", "", True), (42, "B", "C", True), (9, "A", "", False)])
        batch(db, run_id, "T_CELL", [(42, "B", "", True), (42, "B", "C", True)])
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    summary = client.get(f"/api/runs/{run_id}/summary").json()["epitopes"]
    detail = client.get(f"/api/runs/{run_id}/epitopes").json()
    assert row["state"] == "both"
    assert row["profile_version"] == "0.1"
    assert row["bcell_count"] == summary["bcell_count"] == sum(r["is_bcell_epitope"] for r in detail) == 2
    assert row["tcell_count"] == summary["tcell_count"] == sum(r["is_tcell_epitope"] for r in detail) == 2
    assert row["both_count"] == summary["both_count"] == sum(r["is_bcell_epitope"] and r["is_tcell_epitope"] for r in detail) == 1
    assert row["updated_at"].endswith("+00:00")


def test_new_empty_run_does_not_hide_existing_results_and_jobs_stay_separate(client, scenario):
    with SessionLocal() as db:
        batch(db, scenario["run_id"], "B_CELL", [(1, "A", "", False)])
        newer = AnalysisRun(project_id=scenario["project_id"], profile_snapshot_json={})
        db.add(newer)
        db.flush()
        db.add(Job(id="DASH-" + uuid4().hex, run_id=newer.id, job_type="DISPLAY", status="RUNNING"))
        newer_id = newer.id
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["run_id"] == scenario["run_id"] and row["latest_run_id"] == newer_id
    assert row["state"] == "partial" and row["bcell_count"] == 0
    assert row["tcell_count"] is None and row["both_count"] is None
    assert row["active_runs"] == [{"run_id": newer_id, "jobs": 1}]


def test_result_registration_time_selects_run_without_combining_runs(client, scenario):
    with SessionLocal() as db:
        batch(db, scenario["run_id"], "B_CELL", [(1, "A", "", True)], at=datetime(2026, 11, 2))
        newer = AnalysisRun(project_id=scenario["project_id"], profile_snapshot_json={})
        db.add(newer)
        db.flush()
        batch(db, newer.id, "T_CELL", [(1, "A", "", True)], at=datetime(2026, 11, 1))
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["run_id"] == scenario["run_id"] and row["tcell_count"] is None


def test_zero_missing_placeholder_and_sample_are_distinct(client, scenario, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "ADAPTER_MODE", "real")
    assert dashboard(client, scenario)["items"][0]["state"] == "none"
    with SessionLocal() as db:
        batch(db, scenario["run_id"], "B_CELL", [(1, "A", "", False)])
        batch(db, scenario["run_id"], "T_CELL", [(1, "A", "", True)], placeholder=True, method="MHCFlurry(fixture)")
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["bcell_count"] == 0 and row["tcell_count"] is None and row["both_count"] is None
    assert "sample" in row["sources"] and "placeholder" in row["sources"]
    detail = client.get(f'/api/runs/{scenario["run_id"]}/epitopes').json()
    assert all(not r["is_tcell_epitope"] for r in detail)
    assert any(r["tcell_is_placeholder"] for r in detail)


def test_replaced_batch_changes_version_and_only_current_rows_count(client, scenario):
    with SessionLocal() as db:
        old = batch(db, scenario["run_id"], "B_CELL", [(1, "A", "", True)])
        old_id = old.id
        db.commit()
    version = client.get(f'/api/runs/{scenario["run_id"]}/summary').json()["data_version"]
    with SessionLocal() as db:
        previous = db.get(ResultBatch, old_id)
        assert previous is not None
        previous.is_current = False
        db.flush()
        batch(db, scenario["run_id"], "B_CELL", [(1, "A", "", False)])
        db.commit()
    summary = client.get(f'/api/runs/{scenario["run_id"]}/summary').json()
    assert summary["data_version"] != version
    assert dashboard(client, scenario)["items"][0]["bcell_count"] == 0


def test_structure_result_survives_failed_retry(client, scenario):
    with SessionLocal() as db:
        structure = Structure(run_id=scenario["run_id"], source="COLABFOLD", pdb_id="DISPLAY", is_mock=True)
        db.add(structure)
        db.flush()
        job = Job(id="DASH-" + uuid4().hex, run_id=scenario["run_id"], job_type="STRUCTURE_PREDICT", status="SUCCEEDED",
                  result_json={"structure_id": structure.id})
        db.add(job)
        db.flush()
        run = db.get(AnalysisRun, scenario["run_id"])
        assert run is not None
        run.parameters_json = {"latest_prediction_job": job.id}
        db.add(Job(id="DASH-" + uuid4().hex, run_id=scenario["run_id"], job_type="STRUCTURE_PREDICT", status="FAILED"))
        structure_id = structure.id
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["structure"] == {"id": structure_id, "tab": "step3"}
    assert row["sources"] == ["sample"]


def test_dashboard_includes_current_md_without_per_run_queries(client, scenario):
    with SessionLocal() as db:
        run = db.get(AnalysisRun, scenario["run_id"])
        assert run is not None
        md = Job(id="DASH-MD-" + uuid4().hex, run_id=run.id, job_type="MD_SIMULATION", status="SUCCEEDED",
                 ended_at=datetime(2026, 11, 5), result_json={"mean_rmsd_angstrom": 0.0, "mean_rmsf_angstrom": 0.5,
                    "duration_ns": 1.0, "is_mock": True, "is_placeholder": True})
        db.add(md)
        db.flush()
        run.parameters_json = {"latest_md_job": md.id}
        db.commit()
        job_id = md.id
    row = dashboard(client, scenario)["items"][0]
    assert row["run_id"] == scenario["run_id"] and row["state"] == "partial"
    assert row["md"]["job_id"] == job_id and row["md"]["mean_rmsd_angstrom"] == 0.0
    assert row["updated_at"].startswith("2026-11-05")
    assert row["sources"] == ["placeholder", "sample"]
    with SessionLocal() as db:
        run = db.get(AnalysisRun, scenario["run_id"])
        assert run is not None
        run.parameters_json = {"latest_md_job": None}
        db.commit()
    assert dashboard(client, scenario)["items"][0]["md"] is None


@pytest.mark.parametrize("invalid", ["foreign", "failed", "wrong-type"])
def test_dashboard_excludes_invalid_md_pointer(client, scenario, invalid):
    with SessionLocal() as db:
        run = db.get(AnalysisRun, scenario["run_id"])
        assert run is not None
        batch(db, run.id, "B_CELL")
        other = AnalysisRun(project_id=run.project_id, profile_snapshot_json={})
        db.add(other)
        db.flush()
        md = Job(id="DASH-MD-" + uuid4().hex, run_id=other.id if invalid == "foreign" else run.id,
                 job_type="DISPLAY" if invalid == "wrong-type" else "MD_SIMULATION",
                 status="FAILED" if invalid == "failed" else "SUCCEEDED", result_json={"mean_rmsd_angstrom": 1})
        db.add(md)
        db.flush()
        run.parameters_json = {"latest_md_job": md.id}
        db.commit()
    assert dashboard(client, scenario)["items"][0]["md"] is None


def test_filters_pagination_and_bounded_queries(client, scenario):
    with SessionLocal() as db:
        for index in range(14):
            project = Project(name=scenario["name"] + f"-{index:02d}", pathogen_profile_id=scenario["profile_id"])
            db.add(project)
            db.flush()
            run = AnalysisRun(project_id=project.id, profile_snapshot_json={})
            db.add(run)
            db.flush()
            batch(db, run.id, "B_CELL", [(index, "A", "", True)], at=datetime(2026, 10, 30) + timedelta(days=index))
        db.commit()
        statements = []
        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)
        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            data = results_dashboard(db, query=scenario["name"], state="partial", limit=10)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(statements) <= 8
        assert data["total"] == 14 and len(data["items"]) == 10
    result = dashboard(client, scenario, state="partial", offset=10, limit=10, profile_id=scenario["profile_id"])
    assert len(result["items"]) == 4
    assert result["counts"]["with_results"] == 14
    assert dashboard(client, scenario, state="none")["total"] == 1
    assert client.get("/api/dashboard/results", params={"state": "invalid"}).status_code == 422
    assert client.get("/api/dashboard/results", params={"limit": 1000}).status_code == 422


@pytest.mark.parametrize("source,predicted,expected_source", [
    ("RCSB", False, "external"), ("COLABFOLD", True, "computed"), ("EXTERNAL_PUBLIC", True, "external"),
])
def test_structure_link_matches_saved_detail_selection(client, scenario, source, predicted, expected_source):
    with SessionLocal() as db:
        structure = Structure(run_id=scenario["run_id"], source=source, pdb_id="DISPLAY", is_mock=False,
                              is_representative=not predicted)
        db.add(structure)
        db.flush()
        if source == "EXTERNAL_PUBLIC":
            job = Job(id="DASH-" + uuid4().hex, run_id=scenario["run_id"], job_type="EXTERNAL_STRUCTURE_IMPORT", status="SUCCEEDED",
                      result_json={"structure_id": structure.id})
            db.add(job)
            db.flush()
            run = db.get(AnalysisRun, scenario["run_id"])
            assert run is not None
            run.parameters_json = {"latest_prediction_job": job.id}
        structure_id = structure.id
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["structure"] == {"id": structure_id, "tab": "step3" if predicted else "step2"}
    assert row["sources"] == [expected_source]
    if predicted:
        assert client.get(f'/api/runs/{scenario["run_id"]}/predicted-structure').json()["structure_id"] == structure_id


def test_empty_placeholder_batch_is_not_a_confirmed_zero(client, scenario):
    with SessionLocal() as db:
        batch(db, scenario["run_id"], "T_CELL", placeholder=True)
        db.commit()
    row = dashboard(client, scenario)["items"][0]
    assert row["tcell_registered"] and row["tcell_count"] is None
    assert row["sources"] == ["placeholder"]
