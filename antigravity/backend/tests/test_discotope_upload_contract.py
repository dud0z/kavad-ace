"""일반 CSV의 미리보기와 명시적 트랜잭션 확정 계약을 격리 DB에서 검증한다."""
import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import settings
from database import SessionLocal
from main import app
from auth import hash_password
from models import AppUser, EpitopePrediction, UploadFile


CSV = b"res_id,residue,score,chain,rsa\n3,A,0.1,A,0.4\n8,G,0.2,A,0.5\n"


@pytest.fixture
def upload_client():
    # 파일 처리 경로에는 Celery 워커가 필요하지 않다.
    with TestClient(app, raise_server_exceptions=False) as client:
        with SessionLocal() as db:
            user = db.query(AppUser).filter_by(username="csv-test-admin").first()
            if user is None:
                db.add(AppUser(username="csv-test-admin", password_hash=hash_password("csv-test-password"), role="admin"))
                db.commit()
        session = client.post("/api/auth/login", json={"username": "csv-test-admin", "password": "csv-test-password"})
        assert session.status_code == 200
        client.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        yield client


def make_run(client):
    profile = client.get("/api/pathogen-profiles").json()[0]
    project = client.post("/api/projects", json={"name": "CSV 확정 계약", "pathogen_profile_id": profile["id"]}).json()
    return client.post(f"/api/projects/{project['id']}/runs", json={"label": "upload"}).json()["id"]


def stage(client, run_id, content=CSV, name="output.csv"):
    return client.post(f"/api/runs/{run_id}/uploads/discotope", files={"file": (name, content, "text/csv")})


def commit(client, run_id, upload_id, replace=False):
    return client.post(f"/api/runs/{run_id}/uploads/discotope/{upload_id}/commit", json={"replace_existing": replace})


def test_preview_commit_preserves_original_and_requires_explicit_replacement(upload_client):
    client = upload_client
    run_id = make_run(client)
    response = stage(client, run_id)
    assert response.status_code == 200
    preview = response.json()
    assert preview["validation_status"] == "VALIDATED"
    assert preview["sha256"] == hashlib.sha256(CSV).hexdigest()
    assert client.get(f"/api/runs/{run_id}/epitopes").json() == []
    assert client.post(f"/api/uploads/{preview['upload_id']}/commit").status_code == 409
    other_run = make_run(client)
    assert commit(client, other_run, preview["upload_id"]).status_code == 404
    assert commit(client, run_id, preview["upload_id"]).status_code == 200
    assert commit(client, run_id, preview["upload_id"]).status_code == 409
    with SessionLocal() as db:
        upload = db.get(UploadFile, preview["upload_id"])
        assert upload is not None
        original_path = Path(upload.saved_path)
        assert original_path.read_bytes() == CSV
        assert upload.committed_at is not None
        rows = db.query(EpitopePrediction).filter_by(run_id=run_id).all()
        assert len(rows) == 2
        assert all(row.metadata_json["upload_id"] == preview["upload_id"] for row in rows)
    # 미확정 파일이 생겨도 기존 결과와 원본은 유지된다.
    replacement = stage(client, run_id, CSV.replace(b"0.1", b"0.3")).json()
    assert replacement["existing_residues"] == 2
    assert commit(client, run_id, replacement["upload_id"]).status_code == 409
    assert client.get(f"/api/runs/{run_id}/epitopes").json()[0]["bcell_score"] == 0.1
    assert commit(client, run_id, replacement["upload_id"], replace=True).status_code == 200
    assert client.get(f"/api/runs/{run_id}/epitopes").json()[0]["bcell_score"] == 0.3
    assert original_path.read_bytes() == CSV


def test_modified_file_is_rejected_without_changing_results(upload_client):
    client = upload_client
    run_id = make_run(client)
    report = stage(client, run_id).json()
    with SessionLocal() as db:
        upload = db.get(UploadFile, report["upload_id"])
        assert upload is not None
        path = Path(upload.saved_path)
    path.write_bytes(CSV + b" ")
    assert commit(client, run_id, report["upload_id"]).status_code == 409
    assert client.get(f"/api/runs/{run_id}/epitopes").json() == []


@pytest.mark.parametrize("name,content,expected", [
    ("data.exe", CSV, 415), ("../data.csv", CSV, 422),
    ("empty.csv", b"res_id,residue,score\n", 422),
    ("invalid.csv", b"res_id,residue,score\n3,A,unknown\n", 422),
    ("nan.csv", b"res_id,residue,score\n3,A,nan\n", 422),
    ("columns.csv", b"res_id,residue,score\n3,A,0.1,extra\n", 422),
    ("duplicate.csv", CSV + b"3,A,0.2,A,0.5\n", 422),
])
def test_invalid_files_do_not_create_pending_upload(upload_client, name, content, expected):
    run_id = make_run(upload_client)
    assert stage(upload_client, run_id, content, name).status_code == expected
    with SessionLocal() as db:
        assert db.query(UploadFile).filter_by(run_id=run_id).count() == 0


def test_upload_size_limit(upload_client, monkeypatch):
    run_id = make_run(upload_client)
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 0)
    assert stage(upload_client, run_id).status_code == 413


def test_commit_failure_rolls_back_results_and_upload(upload_client, monkeypatch):
    client = upload_client
    run_id = make_run(client)
    first = stage(client, run_id).json()
    assert commit(client, run_id, first["upload_id"]).status_code == 200
    replacement = CSV.replace(b"0.1", b"0.3")
    report = stage(client, run_id, replacement).json()
    from sqlalchemy.orm import Session

    def fail_commit(_self):
        raise RuntimeError("격리 테스트 DB 확정 실패")

    monkeypatch.setattr(Session, "commit", fail_commit)
    response = commit(client, run_id, report["upload_id"], replace=True)
    assert response.status_code == 500
    with SessionLocal() as db:
        upload = db.get(UploadFile, report["upload_id"])
        assert upload is not None
        assert upload.validation_status == "VALIDATED"
        assert Path(upload.saved_path).read_bytes() == replacement
        rows = db.query(EpitopePrediction).filter_by(run_id=run_id).all()
        assert len(rows) == 2
        assert rows[0].score == 0.1
        assert all(row.metadata_json["upload_id"] == first["upload_id"] for row in rows)
