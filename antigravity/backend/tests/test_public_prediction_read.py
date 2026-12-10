"""공개 결과 조회의 미확인 지표와 명시적 구조 좌표를 검증한다."""
import hashlib
import json
from uuid import uuid4

import pytest

from database import SessionLocal
from models import AnalysisRun, Artifact, Job, PathogenProfile, Project
from storage import job_artifact_dir


@pytest.fixture
def public_result(client):
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name="공개 결과 조회 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={})
        db.add(run)
        db.flush()
        job = Job(id="PUBLIC-READ-" + uuid4().hex[:12], run_id=run.id, job_type="STRUCTURE_PREDICT", status="SUCCEEDED")
        db.add(job)
        db.flush()
        path = job_artifact_dir(run.id, job.id) / "public_scores.json"
        path.write_text(json.dumps({"plddt": [71, 92], "plddt_coordinates": [
            {"chain": "B", "residue_number": 42, "insertion_code": "C", "plddt": 71},
            {"chain": "A", "residue_number": 1, "insertion_code": "", "plddt": 92},
        ]}), encoding="utf-8")
        artifact = Artifact(job_id=job.id, type="PREDICTION_SCORES", name=path.name, path=str(path),
                            sha256=hashlib.sha256(path.read_bytes()).hexdigest(), restricted=False)
        db.add(artifact)
        db.flush()
        job.result_json = {"mean_plddt": 81.5, "num_residues": 2, "ptm": None, "max_pae": None,
                           "prediction_method": "AlphaFold2", "source_url": "https://example.org/public-result",
                           "scores_artifact_id": artifact.id}
        run.parameters_json = {"latest_prediction_job": job.id}
        db.commit()
        return run.id


def test_public_prediction_preserves_missing_metrics(client, public_result):
    response = client.get(f"/api/runs/{public_result}/predicted-structure")
    assert response.status_code == 200
    result = response.json()
    assert result["ptm"] is None and result["max_pae"] is None
    assert result["prediction_method"] == "AlphaFold2" and result["source_url"] == "https://example.org/public-result"
    assert result["plddt_scores"] == [71, 92]
    assert [(row["chain"], row["residue_number"], row["insertion_code"], row["plddt"]) for row in result["plddt_coordinates"]] == [
        ("B", 42, "C", 71),
        ("A", 1, "", 92),
    ]


def test_explicit_confidence_coordinates_are_not_replaced_with_sequence_positions(client, public_result):
    response = client.get(f"/api/runs/{public_result}/epitopes")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 2
    assert {(row["chain_id"], row["pos"], row["insertion_code"], row["plddt"]) for row in rows} == {
        ("A", 1, None, 92), ("B", 42, "C", 71),
    }
