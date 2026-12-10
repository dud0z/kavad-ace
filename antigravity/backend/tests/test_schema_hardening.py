"""보호 경계와 정상 공개 자료 흐름을 함께 검사한다."""
import hashlib
import uuid
from types import SimpleNamespace
from typing import cast
import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from config import settings
from database import SessionLocal, engine
from job_engine import job_engine
from models import AnalysisRun, Artifact, EpitopePrediction, Job, JobLog, Project, Sequence, SequenceOccurrence
from routers.jobs import download_artifact
from services.result_batches import current_predictions, new_batch
from services.sequences import ingest_records


@pytest.fixture
def run(client):
    project = client.post("/api/projects", json={"name": "스키마 검증-" + uuid.uuid4().hex[:8], "pathogen_profile_id": 1}).json()
    return client.post(f"/api/projects/{project['id']}/runs", json={}).json()


def test_unknown_artifact_restriction_fails_closed():
    db = SimpleNamespace(get=lambda *_: SimpleNamespace(restricted=None))
    with pytest.raises(HTTPException) as error:
        download_artifact(1, cast(Session, db))
    assert error.value.status_code == 403


def test_public_and_restricted_downloads(client, run):
    path = settings.ARTIFACT_DIR / "schema-control.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("공개 파일 검증", encoding="utf-8")
    with SessionLocal() as db:
        job = Job(id=f"SCHEMA-{run['id']}", run_id=run["id"], job_type="TEST", status="SUCCEEDED")
        db.add(job)
        db.flush()
        ids = []
        for restricted in (False, True):
            artifact = Artifact(job_id=job.id, type="TEST", name=path.name, path=str(path),
                                sha256=hashlib.sha256(path.read_bytes()).hexdigest(), restricted=restricted)
            db.add(artifact)
            db.flush()
            ids.append(artifact.id)
        db.commit()
    assert client.get(f"/api/artifacts/{ids[0]}/download").status_code == 200
    assert client.get(f"/api/artifacts/{ids[1]}/download").status_code == 403
    with engine.begin() as connection:
        with pytest.raises(IntegrityError):
            connection.execute(text("UPDATE artifact SET restricted=NULL WHERE id=:id"), {"id": ids[0]})


def test_snapshot_sql_update_rejected_but_status_update_allowed(client, run):
    with engine.begin() as connection:
        with pytest.raises(IntegrityError):
            connection.execute(text("UPDATE analysis_run SET profile_snapshot_json='{}' WHERE id=:id"), {"id": run["id"]})
    with SessionLocal() as db:
        stored = db.get(AnalysisRun, run["id"])
        assert stored is not None
        stored.status = "STEP1_COMPLETED"
        db.commit()


def test_sequence_dedup_preserves_all_source_occurrences(client, run):
    record = {"accession": "PUBLIC-A", "sequence": "VIEWER", "sequence_hash": hashlib.sha256(b"VIEWER").hexdigest()}
    with SessionLocal() as db:
        stored = db.get(AnalysisRun, run["id"])
        assert stored is not None
        ingest_records(db, stored, [record], source="NCBI", restricted=False)
        ingest_records(db, stored, [{**record, "accession": "OTHER-SOURCE"}], source="GISAID", restricted=True)
        db.commit()
        sequences = db.query(Sequence).filter_by(run_id=stored.id).all()
        assert len(sequences) == 1 and sequences[0].restricted is True
        assert db.query(SequenceOccurrence).filter_by(sequence_id=sequences[0].id).count() == 2


def test_result_history_preserved_current_view_not_duplicated(client, run):
    with SessionLocal() as db:
        ids = []
        for _ in range(2):
            batch = new_batch(db, run["id"], "B_CELL")
            ids.append(batch.id)
            db.add(EpitopePrediction(run_id=run["id"], batch_id=batch.id, epitope_type="B_CELL", method="파일 파싱", residue_number=1, residue_code_1="X", score=0))
            db.commit()
        assert db.query(EpitopePrediction).filter_by(run_id=run["id"]).count() == 2
        assert current_predictions(db, run["id"]).count() == 1
    assert len(client.get(f"/api/runs/{run['id']}/epitopes").json()) == 1
    history = client.get(f"/api/runs/{run['id']}/result-batches").json()
    assert len(history) == 2
    assert len(client.get(f"/api/runs/{run['id']}/result-batches/{ids[0]}/rows").json()) == 1


def test_job_logs_append_and_list_does_not_read_log_body(client, run):
    job_id = f"LOG-{run['id']}"
    with SessionLocal() as db:
        db.add(Job(id=job_id, run_id=run["id"], job_type="TEST", status="RUNNING", logs="기존 로그\n"))
        db.commit()
    job_engine.append_log(job_id, "추가 로그")
    statements = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = client.get(f"/api/runs/{run['id']}/jobs")
        assert response.status_code == 200
        assert all("job_log" not in statement for statement in statements)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    first = client.get(f"/api/jobs/{job_id}/logs?after_id=0").json()
    assert "기존 로그" in first["logs"] and "추가 로그" in first["logs"]
    assert client.get(f"/api/jobs/{job_id}/logs?after_id={first['next_cursor']}").json()["logs"] == ""
    with SessionLocal() as db:
        assert db.query(JobLog).filter_by(job_id=job_id).count() == 2


def test_actor_stable_id_retains_name_snapshot(client, run):
    with SessionLocal() as db:
        project = db.get(Project, run["project_id"])
        assert project is not None and project.owner_user_id is not None and project.owner_name == "test-admin"
