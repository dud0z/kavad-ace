"""공개 닭 SCAP 파일만 사용한 외부 파일 교환·검증 테스트. 엔진을 실행하지 않는다."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from Bio.PDB import PDBParser
from Bio.Data.PDBData import protein_letters_3to1
from Bio.PDB.Polypeptide import is_aa

from config import settings
from database import SessionLocal
from models import AnalysisRun, Artifact, Job, PathogenProfile, Project, ResultBatch
from services.external_structure_io import BENCHMARKS, MAX_FILE_BYTES, validate_result

PUBLIC_PDB = Path(__file__).resolve().parents[3] / "mockup-test/data/7lkh/7lkh_A_alphafold.pdb"


def public_pair():
    pdb_bytes = PUBLIC_PDB.read_bytes()
    residues = [row for row in PDBParser(QUIET=True).get_structure("public", str(PUBLIC_PDB))[0]["A"] if is_aa(row, standard=True)]
    sequence = "".join(protein_letters_3to1[row.resname] for row in residues)
    # 테스트 JSON은 공개 PDB의 실제 B-factor를 그대로 옮긴 파서 입력이다.
    scores = {"plddt": [float(row["CA"].bfactor) for row in residues]}
    return sequence, pdb_bytes, scores


@pytest.fixture
def public_run(client):
    sequence, _, _ = public_pair()
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name="외부 파일 교환 테스트", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"cvv_config": {"accession": "PDB:7LKH:A", "sequence": sequence}}, parameters_json={})
        db.add(run)
        db.commit()
        return run.id


def test_export_import_roundtrip_and_idempotency(client, public_run):
    assert client.get(f"/api/runs/{public_run}/external-structure").json()["available"]
    exported = client.post(f"/api/runs/{public_run}/external-structure/export").json()
    downloaded = client.get(f"/api/artifacts/{exported['artifact_id']}/download")
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert set(archive.namelist()) == {"query.fasta", "manifest.json", "사용안내.txt"}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["run_id"] == public_run and manifest["exchange_id"] == exported["exchange_id"]
        assert b"PDB_7LKH_A" in archive.read("query.fasta")
    with SessionLocal() as db:
        batch = ResultBatch(run_id=public_run, epitope_type="B_CELL", is_current=True, provenance_json={})
        db.add(batch)
        db.commit()
        batch_id = batch.id
    _, pdb_bytes, scores = public_pair()
    def upload(exchange_id):
        return client.post(f"/api/runs/{public_run}/external-structure/import", data={"exchange_id": exchange_id},
                           files={"pdb_file": ("../../model.pdb", pdb_bytes), "scores_file": ("scores.json", json.dumps(scores))})
    result = upload(exported["exchange_id"])
    assert result.status_code == 200, result.text
    assert not result.json()["already_imported"] and result.json()["num_residues"] == 286
    repeat = upload(exported["exchange_id"])
    assert repeat.status_code == 200 and repeat.json()["already_imported"]
    assert upload("another-run-export").status_code == 422
    prediction = client.get(f"/api/runs/{public_run}/predicted-structure").json()
    assert prediction["ptm"] is None and prediction["max_pae"] is None
    assert prediction["prediction_method"] == "ColabFold · 외부 결과" and not prediction["is_mock"]
    assert len(prediction["plddt_scores"]) == 286
    assert client.get(f"/api/runs/{public_run}/summary").json()["prediction"]["job_id"] == result.json()["job_id"]
    with SessionLocal() as db:
        stored_batch = db.get(ResultBatch, batch_id)
        assert stored_batch is not None and not stored_batch.is_current
        assert db.query(Job).filter_by(run_id=public_run, job_type="STRUCTURE_PREDICT").count() == 0
        assert db.query(Job).filter_by(run_id=public_run, job_type="EXTERNAL_STRUCTURE_IMPORT").count() == 1
        for artifact in db.query(Artifact).join(Job).filter(Job.run_id == public_run).all():
            assert Path(artifact.path).is_relative_to(settings.ARTIFACT_DIR)


def test_all_profiles_and_sources_supported_and_active_job_rejected(client, public_run):
    exported = client.post(f"/api/runs/{public_run}/external-structure/export").json()
    with SessionLocal() as db:
        db.add(Job(id="io-active-test", run_id=public_run, job_type="TEST", status="RUNNING"))
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name="지원 범위 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        # 기본 시드 프로파일 스냅샷과 빈 스냅샷 회차 생성
        profile_run = AnalysisRun(
            project_id=project.id,
            profile_snapshot_json={
                "code": profile.code,
                "name": profile.name,
                "cvv_config": profile.cvv_config_json or {},
            },
            parameters_json={},
        )
        empty_run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
        db.add_all([profile_run, empty_run])
        db.commit()
        profile_run_id = profile_run.id
        empty_run_id = empty_run.id

    # 기본 시드 프로파일에서도 CVV 내보내기가 정상 동작해야 한다.
    prof_info = client.get(f"/api/runs/{profile_run_id}/external-structure").json()
    assert prof_info["available"] and prof_info["default_source"] == "profile_cvv"
    prof_exp = client.post(
        f"/api/runs/{profile_run_id}/external-structure/export",
        json={"sequence_source": "profile_cvv"},
    )
    assert prof_exp.status_code == 200, prof_exp.text

    # 직접 입력(custom) 서열 내보내기도 동작해야 한다.
    custom_exp = client.post(
        f"/api/runs/{empty_run_id}/external-structure/export",
        json={"sequence_source": "custom", "custom_sequence": "ACDEFGHIKLMNPQRSTVWY", "custom_label": "직접입력테스트"},
    )
    assert custom_exp.status_code == 200, custom_exp.text
    assert custom_exp.json()["num_residues"] == 20

    # 기준 서열이 없는 빈 회차에서 profile_cvv를 요청하면 422를 반환한다.
    assert client.post(f"/api/runs/{empty_run_id}/external-structure/export", json={"sequence_source": "profile_cvv"}).status_code == 422

    _, pdb_bytes, scores = public_pair()
    result = client.post(f"/api/runs/{public_run}/external-structure/import", data={"exchange_id": exported["exchange_id"]},
                         files={"pdb_file": ("model.pdb", pdb_bytes), "scores_file": ("scores.json", json.dumps(scores))})
    assert result.status_code == 409


@pytest.mark.parametrize("kind", ["input_hash", "length", "mismatched_model", "nan", "oversize", "invalid_ptm", "invalid_pae"])
def test_parser_rejects_invalid_pairs(kind):
    _, pdb_bytes, scores = public_pair()
    expected = BENCHMARKS["PDB:7LKH:A"][1]
    if kind == "input_hash":
        expected = "0" * 64
    elif kind == "length":
        scores["plddt"].pop()
    elif kind == "mismatched_model":
        scores["plddt"][0] = 100
    elif kind == "nan":
        scores["plddt"][0] = float("nan")
    elif kind == "oversize":
        pdb_bytes += b" " * MAX_FILE_BYTES
    elif kind == "invalid_ptm":
        scores["ptm"] = True
    elif kind == "invalid_pae":
        scores["pae"] = [[0]]
    with pytest.raises(ValueError):
        validate_result(pdb_bytes, json.dumps(scores).encode(), expected)
