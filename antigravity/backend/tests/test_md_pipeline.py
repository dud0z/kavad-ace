"""공개 PDB와 Mock MD만 사용한 API·외부 파일 교환·좌표 대응 회귀 테스트."""
import hashlib
import io
import json
import runpy
import subprocess
import sys
import threading
import uuid
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from adapters.md_simulator import MockMdSimulator, _read_ca_residues
from config import settings
from database import SessionLocal
from models import AnalysisRun, Artifact, EpitopePrediction, Job, PathogenProfile, Project, ResultBatch, Structure
from routers import md_pipeline
from services.external_md_io import inspect_pdb, validate_log
from services.runs import clear_latest_md_for_source, update_run_params
from storage import job_artifact_dir, register_artifact, sha256_file

PUBLIC_PDB = sorted((settings.FIXTURE_DIR / "colabfold").glob("*/*_predicted_rank_001.pdb"))[0]


def seed_run(content=None, with_structure=True):
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).first()
        assert profile is not None
        project = Project(name="MD 파일 교환 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={"label": "보존할 설정"})
        db.add(run)
        db.flush()
        if with_structure:
            job = Job(id="MD-TEST-" + uuid.uuid4().hex, run_id=run.id, job_type="STRUCTURE_PREDICT", status="SUCCEEDED", progress=100)
            db.add(job)
            db.flush()
            path = job_artifact_dir(run.id, job.id) / "prediction.pdb"
            path.write_bytes(content if content is not None else PUBLIC_PDB.read_bytes())
            artifact = register_artifact(db, job.id, "PREDICTED_STRUCTURE_PDB", path, mime_type="chemical/x-pdb")
            structure = Structure(run_id=run.id, source="COLABFOLD", pdb_id="MD-PUBLIC", artifact_id=artifact.id,
                                  artifact_path=str(path), file_format="pdb", is_mock=True)
            db.add(structure)
            db.flush()
            job.result_json = {"structure_id": structure.id, "pdb_artifact_id": artifact.id}
            update_run_params(db, run, latest_prediction_job=job.id, predicted_structure_id=structure.id)
        db.commit()
        return run.id


@pytest.fixture
def md_run(client):
    return seed_run()


def export_package(client, run_id, **params):
    response = client.post(f"/api/runs/{run_id}/external-md/export", json={"duration_ns": 0.01, **params})
    assert response.status_code == 200, response.text
    metadata = response.json()
    download = client.get(f"/api/artifacts/{metadata['artifact_id']}/download")
    assert download.status_code == 200
    return metadata, download.content


def external_result(package, tmp_path):
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        input_path = tmp_path / "input.pdb"
        input_path.write_bytes(archive.read("input.pdb"))
    parameters = manifest["recommended_parameters"]
    result = MockMdSimulator().simulate(input_path, tmp_path / "md-output",
                                        steps=round(parameters["duration_ns"] * 500_000), temperature_k=parameters["temperature_k"])
    summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
    log = result.log_csv_path.read_bytes()
    summary.update(exchange_id=manifest["exchange_id"], pdb_sha256=manifest["pdb_sha256"],
                   num_residues=manifest["num_residues"], chain_id=manifest["chain_id"],
                   log_sha256=hashlib.sha256(log).hexdigest())
    return summary, log


def upload_result(client, run_id, exchange_id, summary, log=None):
    content = summary if isinstance(summary, bytes) else json.dumps(summary, ensure_ascii=False).encode()
    files = {"summary_file": ("../../md_summary.json", content, "application/json")}
    if log is not None:
        files["log_file"] = ("../../md_state_log.csv", log, "text/csv")
    return client.post(f"/api/runs/{run_id}/external-md/import", data={"exchange_id": exchange_id}, files=files)


def simulate(client, wait, run_id, **params):
    response = client.post(f"/api/runs/{run_id}/md-simulate", json={"duration_ns": 0.01, **params})
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    result = client.get(f"/api/runs/{run_id}/md-result")
    assert result.status_code == 200
    return job, result.json()


def test_mock_md_job_result_artifacts_and_summary(client, wait, md_run):
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None
    before = client.get(f"/api/runs/{md_run}/summary").json()
    assert before["md"] is None
    job, result = simulate(client, wait, md_run, temperature_k=305.0)
    assert job["job_type"] == "MD_SIMULATION"
    assert result["job_id"] == job["id"] and result["status"] == "SUCCEEDED"
    assert result["is_mock"] is True and result["is_placeholder"] is True
    assert result["duration_ns"] == 0.01 and result["temperature_k"] == 305.0
    assert result["rmsd_series"][-1]["time_ps"] == 10.0
    assert result["created_at"].endswith("Z")
    assert result["num_residues"] == inspect_pdb(PUBLIC_PDB.read_bytes())["num_residues"]
    assert len(result["rmsf_per_residue"]) == result["num_residues"]
    summary = client.get(f"/api/runs/{md_run}/summary").json()
    assert summary["md"]["job_id"] == job["id"]
    for key in ("duration_ns", "mean_rmsd_angstrom", "mean_rmsf_angstrom", "is_mock", "is_placeholder"):
        assert summary["md"][key] == result[key]
    assert summary["data_version"] != before["data_version"]
    with SessionLocal() as db:
        run = db.get(AnalysisRun, md_run)
        assert run is not None and run.parameters_json["label"] == "보존할 설정"
        assert run.parameters_json["latest_md_job"] == job["id"]
        artifacts = db.query(Artifact).filter_by(job_id=job["id"]).all()
        assert {artifact.type for artifact in artifacts} == {"MD_SUMMARY_JSON", "MD_STATE_LOG_CSV"}
        assert all(Path(artifact.path).is_relative_to(settings.ARTIFACT_DIR) for artifact in artifacts)
    for artifact_id in result["artifact_ids"]:
        assert client.get(f"/api/artifacts/{artifact_id}/download").status_code == 200


def test_default_request_runs_one_ns(client, wait, md_run):
    response = client.post(f"/api/runs/{md_run}/md-simulate")
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    result = client.get(f"/api/runs/{md_run}/md-result").json()
    assert result["duration_ns"] == 1.0
    assert result["temperature_k"] == 300.0 and result["timestep_fs"] == 2.0
    assert result["structure_source"] == "predicted"


def test_md_running_progress_cancel_preserves_previous_result(client, wait, md_run, monkeypatch):
    _, previous = simulate(client, wait, md_run)
    entered, release = threading.Event(), threading.Event()

    def controlled_simulation(input_path, directory, **kwargs):
        # 계산 시간에 의존하지 않고 실제 API·워커·취소 확인 경계를 검증한다.
        (directory / "partial.log").write_text("미완료 출력", encoding="utf-8")
        kwargs["progress_callback"](55, "분자동역학(MD) 계산", 2000)
        entered.set()
        assert release.wait(15), "테스트에서 계산 구간을 해제하지 않았습니다."
        kwargs["cancel_callback"]()
        raise AssertionError("취소 후 계산을 계속하면 안 됩니다.")

    monkeypatch.setattr(md_pipeline, "get_md_simulator", lambda: Mock(mode="mock", simulate=controlled_simulation))
    response = client.post(f"/api/runs/{md_run}/md-simulate", json={"duration_ns": 0.01})
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    try:
        assert entered.wait(15)
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "RUNNING" and 15 < job["progress"] < 90
        progress = job["result_json"]["md_progress"]
        assert progress["completed_steps"] == 2000 and progress["total_steps"] == 5000
        assert progress["simulated_ns"] == 0.004 and progress["duration_ns"] == 0.01
        assert "2,000/5,000" in job["logs"]
        response = client.post(f"/api/jobs/{job_id}/cancel")
        assert response.status_code == 200 and response.json()["status"] == "CANCEL_REQUESTED"
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    finally:
        release.set()
    job = wait(client, job_id)
    assert job["status"] == "CANCELLED" and job["ended_at"]
    assert job["error_class"] is None
    assert client.get(f"/api/runs/{md_run}/md-result").json()["job_id"] == previous["job_id"]
    with SessionLocal() as db:
        assert db.query(Artifact).filter_by(job_id=job_id).count() == 0
    assert not (settings.ARTIFACT_DIR / f"run_{md_run}" / job_id).exists()


def test_md_queued_cancel_returns_actual_terminal_status(client, wait, md_run, monkeypatch):
    from tasks import execute_job
    monkeypatch.setattr(execute_job, "apply_async", Mock())
    response = client.post(f"/api/runs/{md_run}/md-simulate", json={"duration_ns": 0.01})
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    response = client.post(f"/api/jobs/{job_id}/cancel")
    assert response.status_code == 200 and response.json()["status"] == "CANCELLED"
    assert wait(client, job_id)["status"] == "CANCELLED"
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None


def test_completed_md_cannot_be_cancelled_or_lose_result(client, wait, md_run):
    job, result = simulate(client, wait, md_run)
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 400
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "SUCCEEDED"
    assert client.get(f"/api/runs/{md_run}/md-result").json()["job_id"] == result["job_id"]


@pytest.mark.parametrize("payload", [
    {"duration_ns": 0.009}, {"duration_ns": 100.01}, {"duration_ns": True},
    {"temperature_k": 0}, {"temperature_k": -1}, {"temperature_k": True},
    {"structure_source": "missing"},
])
def test_request_bounds_do_not_enqueue_jobs(client, md_run, payload):
    for suffix in ("md-simulate", "external-md/export"):
        assert client.post(f"/api/runs/{md_run}/{suffix}", json=payload).status_code == 422
    with SessionLocal() as db:
        assert db.query(Job).filter_by(run_id=md_run, job_type="MD_SIMULATION").count() == 0


@pytest.mark.parametrize("number", ["NaN", "Infinity", "1e309"])
def test_nonfinite_request_numbers_return_validation_error(client, md_run, number):
    for field in ("duration_ns", "temperature_k"):
        for suffix in ("md-simulate", "external-md/export"):
            response = client.post(f"/api/runs/{md_run}/{suffix}", content=f'{{"{field}":{number}}}',
                                   headers={"Content-Type": "application/json"})
            assert response.status_code == 422, response.text
    with SessionLocal() as db:
        assert db.query(Job).filter_by(run_id=md_run, job_type="MD_SIMULATION").count() == 0


def test_missing_structure_and_run(client):
    run_id = seed_run(with_structure=False)
    assert client.get(f"/api/runs/{run_id}/external-md").json()["available"] is False
    for suffix in ("md-simulate", "external-md/export"):
        assert client.post(f"/api/runs/{run_id}/{suffix}", json={}).status_code == 422
    assert client.get("/api/runs/2147483647/md-result").status_code == 404


def test_external_package_roundtrip_and_idempotency(client, md_run, tmp_path):
    metadata, package = export_package(client, md_run, temperature_k=310.0)
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        assert set(archive.namelist()) == {"input.pdb", "manifest.json", "run_openmm.py", "사용안내.txt"}
        assert archive.read("input.pdb") == PUBLIC_PDB.read_bytes()
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["exchange_id"] == metadata["exchange_id"] and manifest["run_id"] == md_run
        assert manifest["pdb_sha256"] == hashlib.sha256(archive.read("input.pdb")).hexdigest()
        assert manifest["num_residues"] == len(manifest["residue_coordinates"])
        assert manifest["recommended_parameters"]["temperature_k"] == 310.0
        script = archive.read("run_openmm.py").decode()
        compile(script, "run_openmm.py", "exec")
        assert "MockMdSimulator" not in script and "from config" not in script
    info = client.get(f"/api/runs/{md_run}/external-md").json()
    assert info["available"] is True and info["default_source"] == "predicted"
    assert info["exports"][0]["exchange_id"] == metadata["exchange_id"]
    assert {source["id"] for source in info["sources"]} == {"predicted", "representative"}
    summary, log = external_result(package, tmp_path)
    imported = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert imported.status_code == 200, imported.text
    first = imported.json()
    assert first["already_imported"] is False
    repeat = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert repeat.status_code == 200 and repeat.json()["already_imported"] is True
    assert repeat.json()["job_id"] == first["job_id"]
    result = client.get(f"/api/runs/{md_run}/md-result").json()
    assert result["rmsd_series"] == summary["rmsd_series"]
    assert result["rmsf_per_residue"] == summary["rmsf_per_residue"]
    assert result["is_mock"] is True and result["is_placeholder"] is True
    assert result["summary_artifact_id"] and result["log_csv_artifact_id"]
    with SessionLocal() as db:
        job = db.get(Job, first["job_id"])
        assert job is not None and job.job_type == "EXTERNAL_MD_IMPORT"
        assert db.query(Job).filter_by(run_id=md_run, job_type="EXTERNAL_MD_IMPORT").count() == 1
        assert db.query(Artifact).filter_by(job_id=job.id).count() == 2
    assert client.get(f"/api/runs/{md_run}/summary").json()["md"]["job_id"] == first["job_id"]


def test_packaged_runner_is_standalone_and_binds_output(monkeypatch, client, md_run, tmp_path):
    metadata, package = export_package(client, md_run)
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        for name in ("input.pdb", "manifest.json", "run_openmm.py"):
            (tmp_path / name).write_bytes(archive.read(name))
    script = tmp_path / "run_openmm.py"
    help_result = subprocess.run([sys.executable, str(script), "--help"], cwd=tmp_path, capture_output=True, timeout=20)
    assert help_result.returncode == 0, help_result.stderr
    assert b"--input" in help_result.stdout and b"--ns" in help_result.stdout
    namespace = runpy.run_path(str(script))
    # 외부 CLI의 입출력만 검증한다. 실제 MD 계산 대신 명시적으로 Mock 대역을 주입한다.
    monkeypatch.setitem(namespace["main"].__globals__, "RealMdSimulator", MockMdSimulator)
    output = tmp_path / "results"
    namespace["main"](["--input", str(tmp_path / "input.pdb"), "--ns", "0.02", "--out-dir", str(output)])
    summary = json.loads((output / "md_summary.json").read_text(encoding="utf-8"))
    assert summary["duration_ns"] == 0.02
    assert summary["exchange_id"] == metadata["exchange_id"]
    response = upload_result(client, md_run, metadata["exchange_id"], summary, (output / "md_state_log.csv").read_bytes())
    assert response.status_code == 200, response.text
    # 실행 전에 해시를 검사하므로 바뀐 입력은 엔진 생성까지 진행하지 않는다.
    engine = Mock(side_effect=AssertionError("변경된 입력으로 엔진이 실행되었습니다."))
    monkeypatch.setitem(namespace["main"].__globals__, "RealMdSimulator", engine)
    (tmp_path / "input.pdb").write_bytes(PUBLIC_PDB.read_bytes() + b"\n")
    with pytest.raises(SystemExit) as error:
        namespace["main"](["--input", str(tmp_path / "input.pdb")])
    assert error.value.code == 2
    engine.assert_not_called()


@pytest.mark.parametrize("change", [
    "hash", "exchange", "count", "chain", "number", "insertion", "residue", "duplicate", "missing",
    "nan", "infinity", "negative", "time-order", "end-time", "mean", "steps", "mode", "real-placeholder", "bool",
])
def test_tampered_summary_is_rejected_without_writes(client, md_run, tmp_path, change):
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    row = summary["rmsf_per_residue"][0]
    if change == "hash":
        summary["pdb_sha256"] = "0" * 64
    elif change == "exchange":
        summary["exchange_id"] = "another-exchange"
    elif change == "count":
        summary["num_residues"] += 1
    elif change == "chain":
        row["chain"] = "Z"
    elif change == "number":
        row["residue_number"] += 9999
    elif change == "insertion":
        row["insertion_code"] = "Z"
    elif change == "residue":
        row["residue"] = "?"
    elif change == "duplicate":
        summary["rmsf_per_residue"][1] = dict(row)
    elif change == "missing":
        summary["rmsf_per_residue"].pop()
    elif change in ("nan", "infinity", "negative"):
        row["rmsf_angstrom"] = {"nan": float("nan"), "infinity": float("inf"), "negative": -1}[change]
    elif change == "time-order":
        summary["rmsd_series"][1]["time_ps"] = 0
    elif change == "end-time":
        summary["rmsd_series"][-1]["time_ps"] += 1
    elif change == "mean":
        summary["mean_rmsd_angstrom"] += 10
    elif change == "steps":
        summary["steps"] += 1
    elif change == "mode":
        summary["mode"] = "unknown"
    elif change == "real-placeholder":
        summary.update(mode="real", is_placeholder=True)
    elif change == "bool":
        summary["temperature_k"] = True
    response = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert response.status_code == 422, response.text
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None
    with SessionLocal() as db:
        assert db.query(Job).filter_by(run_id=md_run, job_type="EXTERNAL_MD_IMPORT").count() == 0


@pytest.mark.parametrize("content", [b"{}", b"[]", b"invalid-json", b'{"number": 1e309}', b'{"number": NaN}'])
def test_invalid_json_is_rejected(client, md_run, content):
    metadata, _ = export_package(client, md_run)
    assert upload_result(client, md_run, metadata["exchange_id"], content).status_code == 422


@pytest.mark.parametrize("change", ["hash", "nan", "time", "missing-row", "empty"])
def test_invalid_state_log_is_rejected(client, md_run, tmp_path, change):
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    lines = log.decode().splitlines()
    if change == "hash":
        log += b"\n"
    else:
        summary.pop("log_sha256")
        if change == "nan":
            cells = lines[1].split(",")
            cells[2] = "NaN"
            lines[1] = ",".join(cells)
        elif change == "time":
            cells = lines[1].split(",")
            cells[1] = "99"
            lines[1] = ",".join(cells)
        elif change == "missing-row":
            lines.pop()
        log = b"" if change == "empty" else "\n".join(lines).encode()
    assert upload_result(client, md_run, metadata["exchange_id"], summary, log).status_code == 422


def test_openmm_csv_header_is_supported():
    content = b'#"Step","Time (ps)","Potential Energy (kJ/mole)","Temperature (K)"\n0,0,-10,300\n5000,10,-11,301\n'
    validate_log(content, {"steps": 5000, "timestep_fs": 2.0, "rmsd_series": [{"time_ps": 0}, {"time_ps": 10}]})


def test_optional_log_and_reimport_does_not_replace_newer_result(client, md_run, tmp_path):
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    first = upload_result(client, md_run, metadata["exchange_id"], summary)
    assert first.status_code == 200, first.text
    assert first.json()["log_csv_artifact_id"] is None
    second = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert second.status_code == 200 and second.json()["job_id"] != first.json()["job_id"]
    again = upload_result(client, md_run, metadata["exchange_id"], summary)
    assert again.json()["already_imported"] is True
    assert client.get(f"/api/runs/{md_run}/md-result").json()["job_id"] == second.json()["job_id"]


def test_export_snapshot_survives_source_change_and_cross_run_is_rejected(client, md_run, tmp_path):
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    other_run = seed_run()
    assert upload_result(client, other_run, metadata["exchange_id"], summary, log).status_code == 422
    with SessionLocal() as db:
        structure = db.query(Structure).filter_by(run_id=md_run).one()
        assert structure.artifact_path is not None
        Path(structure.artifact_path).write_bytes(b"changed")
    assert upload_result(client, md_run, metadata["exchange_id"], summary, log).status_code == 200


def test_active_job_blocks_new_simulation_and_import(client, md_run, tmp_path):
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    with SessionLocal() as db:
        db.add(Job(id="MD-ACTIVE-" + uuid.uuid4().hex, run_id=md_run, job_type="TEST", status="RUNNING"))
        db.commit()
    assert client.post(f"/api/runs/{md_run}/md-simulate", json={}).status_code == 409
    assert upload_result(client, md_run, metadata["exchange_id"], summary, log).status_code == 409


def test_real_dependency_failure_remains_failed(monkeypatch, client, wait, md_run):
    monkeypatch.setattr(md_pipeline, "get_md_simulator", Mock(side_effect=RuntimeError("real 모드 MD 의존성이 없습니다.")))
    response = client.post(f"/api/runs/{md_run}/md-simulate", json={"duration_ns": 0.01})
    assert response.status_code == 200
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "FAILED" and job["error_class"] == "MD_TOOL_UNAVAILABLE"
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None
    assert client.get(f"/api/runs/{md_run}/summary").json()["md"]["status"] == "FAILED"


def test_representative_uses_approved_extracted_artifact(client, wait, md_run):
    assert client.post(f"/api/runs/{md_run}/md-simulate", json={"structure_source": "representative"}).status_code == 422
    with SessionLocal() as db:
        structure = db.query(Structure).filter_by(run_id=md_run).one()
        chain = inspect_pdb(PUBLIC_PDB.read_bytes())["chain_id"]
        extraction = Job(id="MD-CHAIN-" + uuid.uuid4().hex, run_id=md_run, job_type="CHAIN_EXTRACT", status="SUCCEEDED")
        db.add(extraction)
        db.flush()
        path = job_artifact_dir(md_run, extraction.id) / "chain.pdb"
        path.write_bytes(PUBLIC_PDB.read_bytes())
        artifact = register_artifact(db, extraction.id, "PDB_CHAIN", path)
        structure.is_representative = True
        structure.chain_id = chain
        structure.metadata_json = {"extracted": {"chain_id": chain, "artifact_id": artifact.id, "format": "pdb", "job_id": extraction.id}}
        # 원본 구조 파일과 구분하여 승인·추출된 파일을 사용하는지 확인한다.
        structure.artifact_path = str(settings.STORAGE_DIR / "missing-original.pdb")
        db.commit()
        extracted_artifact_id = artifact.id
    metadata, _ = export_package(client, md_run, structure_source="representative")
    assert metadata["input_artifact_id"] == extracted_artifact_id
    _, result = simulate(client, wait, md_run, structure_source="representative")
    assert result["structure_source"] == "representative"


def test_integrated_rmsf_requires_exact_chain_number_and_insertion(client, wait):
    lines = [line for line in PUBLIC_PDB.read_text().splitlines() if line.startswith("ATOM  ") and line[12:16].strip() == "CA"][:3]
    coordinates = [("A", 10, ""), ("A", 10, "A"), ("B", -2, "")]
    content = "\n".join(line[:21] + chain + f"{number:4d}" + (insertion or " ") + line[27:]
                        for line, (chain, number, insertion) in zip(lines, coordinates)) + "\nEND\n"
    run_id = seed_run(content.encode())
    _, result = simulate(client, wait, run_id)
    expected = {(row["chain"], row["residue_number"], row["insertion_code"]): row["rmsf_angstrom"] for row in result["rmsf_per_residue"]}
    with SessionLocal() as db:
        batch = ResultBatch(run_id=run_id, epitope_type="B_CELL", is_current=True, provenance_json={})
        db.add(batch)
        db.flush()
        for chain, number, insertion in [*coordinates, ("", 10, ""), ("Z", 10, ""), ("A", 10, "B"), ("A", 999, "")]:
            db.add(EpitopePrediction(run_id=run_id, batch_id=batch.id, epitope_type="B_CELL", method="UI_TEST",
                                    residue_number=number, residue_code_1="X", score=0.1, is_epitope=False,
                                    metadata_json={"chain": chain, "insertion_code": insertion}))
        db.commit()
    response = client.get(f"/api/runs/{run_id}/epitopes")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 7
    for row in rows:
        assert row["rmsf"] == expected.get((row["chain_id"] or "", row["pos"], row["insertion_code"] or ""))


@pytest.mark.parametrize("coordinates,t_chain,t_insertion,t_aa,expected_chain,inferred", [
    ([("A", "", "G")], "", "", "G", "A", True),
    ([("A", "", "G"), ("B", "", "G")], "", "", "G", None, False),
    ([("A", "", "G"), ("", "", "G")], "", "", "G", None, False),
    ([("A", "B", "G")], "", "", "G", None, False),
    ([("A", "", "G")], "", "B", "G", None, False),
    ([("A", "", "G")], "B", "", "G", "B", False),
    ([("A", "", "G")], "", "", "P", None, False),
])
def test_tcell_unique_chain_projection_preserves_original_metadata(
    client, coordinates, t_chain, t_insertion, t_aa, expected_chain, inferred,
):
    run_id = seed_run(with_structure=False)
    with SessionLocal() as db:
        b_batch = ResultBatch(run_id=run_id, epitope_type="B_CELL", is_current=True, provenance_json={})
        t_batch = ResultBatch(run_id=run_id, epitope_type="T_CELL", is_current=True, provenance_json={})
        db.add_all([b_batch, t_batch])
        db.flush()
        for chain, insertion, aa in coordinates:
            db.add(EpitopePrediction(run_id=run_id, batch_id=b_batch.id, epitope_type="B_CELL", method="UI_TEST",
                                    residue_number=42, residue_code_1=aa, score=0.5, is_epitope=True,
                                    metadata_json={"chain": chain, "insertion_code": insertion}))
        metadata = {"peptide": "UI_ONLY", "percentile_rank": 0.0, "allele": "HLA-A*02:01"}
        if t_chain or t_insertion:
            metadata.update(chain=t_chain, insertion_code=t_insertion)
        t = EpitopePrediction(run_id=run_id, batch_id=t_batch.id, epitope_type="T_CELL", method="UI_TEST",
                              residue_number=42, residue_code_1=t_aa, score=25.0, is_epitope=True,
                              metadata_json=metadata)
        db.add(t)
        db.commit()
        t_id = t.id
    response = client.get(f"/api/runs/{run_id}/epitopes")
    assert response.status_code == 200, response.text
    rows = response.json()
    t_rows = [row for row in rows if row["tcell_best_affinity"] is not None]
    assert len(t_rows) == 1
    row = t_rows[0]
    assert row["chain_id"] == expected_chain
    assert row["tcell_chain_inferred"] is inferred
    assert row["tcell_peptide"] == "UI_ONLY" and row["tcell_percentile_rank"] == 0.0
    if inferred:
        assert len(rows) == len(coordinates)
        assert row["is_bcell_epitope"] and row["is_tcell_epitope"]
    with SessionLocal() as db:
        stored = db.get(EpitopePrediction, t_id)
        assert stored is not None and stored.metadata_json == metadata


def test_tcell_projection_uses_plddt_coordinates_without_bcell(client, wait):
    run_id = seed_run(with_structure=False)
    predict_public_structure(client, wait, run_id)
    first = _read_ca_residues(PUBLIC_PDB)[0]
    with SessionLocal() as db:
        batch = ResultBatch(run_id=run_id, epitope_type="T_CELL", is_current=True, provenance_json={})
        db.add(batch)
        db.flush()
        db.add(EpitopePrediction(run_id=run_id, batch_id=batch.id, epitope_type="T_CELL", method="UI_TEST",
                                residue_number=first["residue_number"], residue_code_1=first["residue"],
                                score=100.0, is_epitope=False, metadata_json={}))
        db.commit()
    rows = client.get(f"/api/runs/{run_id}/epitopes").json()
    assert len(rows) == len(_read_ca_residues(PUBLIC_PDB))
    row = next(row for row in rows if row["tcell_best_affinity"] is not None)
    assert row["chain_id"] == first["chain"] and row["plddt"] is not None
    assert row["tcell_chain_inferred"] is True and row["tcell_peptide"] is None


def test_foreign_result_pointer_and_corrupted_artifact_are_not_exposed(client, wait, md_run):
    job, result = simulate(client, wait, md_run)
    other_run = seed_run()
    with SessionLocal() as db:
        run = db.get(AnalysisRun, other_run)
        assert run is not None
        update_run_params(db, run, latest_md_job=job["id"])
        db.commit()
    assert client.get(f"/api/runs/{other_run}/md-result").json() is None
    with SessionLocal() as db:
        artifact = db.get(Artifact, result["summary_artifact_id"])
        assert artifact is not None
        Path(artifact.path).write_text("{}", encoding="utf-8")
    assert client.get(f"/api/runs/{md_run}/md-result").status_code == 409


def predict_public_structure(client, wait, run_id):
    sequence = "".join(row["residue"] for row in _read_ca_residues(PUBLIC_PDB))
    response = client.post(f"/api/runs/{run_id}/structure-predict",
                           json={"sequence_source": "custom", "custom_sequence": sequence})
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    return job


def extract_public_chain(client, wait, run_id):
    chain = _read_ca_residues(PUBLIC_PDB)[0]["chain"]
    with SessionLocal() as db:
        structure = db.query(Structure).filter_by(run_id=run_id).order_by(Structure.id).first()
        assert structure is not None
        structure.metadata_json = {**(structure.metadata_json or {}), "chains": [{"id": chain}]}
        db.commit()
        structure_id = structure.id
    response = client.post(f"/api/runs/{run_id}/structures/select", json={"structure_id": structure_id, "chain_id": chain})
    assert response.status_code == 200, response.text
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "SUCCEEDED", job
    return job


def import_public_structure(client, run_id):
    sequence = "".join(row["residue"] for row in _read_ca_residues(PUBLIC_PDB))
    exported = client.post(f"/api/runs/{run_id}/external-structure/export",
                           json={"sequence_source": "custom", "custom_sequence": sequence})
    assert exported.status_code == 200, exported.text
    scores = {"plddt": [float(line[60:66]) for line in PUBLIC_PDB.read_text().splitlines()
                         if line.startswith("ATOM  ") and line[12:16].strip() == "CA"]}
    data = {"exchange_id": exported.json()["exchange_id"]}
    files = {"pdb_file": ("structure.pdb", PUBLIC_PDB.read_bytes()), "scores_file": ("scores.json", json.dumps(scores))}
    response = client.post(f"/api/runs/{run_id}/external-structure/import", data=data, files=files)
    assert response.status_code == 200, response.text
    return data, files


@pytest.mark.parametrize("legacy_scores", [False, True])
def test_prediction_md_and_discotope_merge_on_pdb_coordinates(client, wait, legacy_scores):
    run_id = seed_run(with_structure=False)
    prediction_job = predict_public_structure(client, wait, run_id)
    expected = _read_ca_residues(PUBLIC_PDB)
    with SessionLocal() as db:
        artifact = db.get(Artifact, prediction_job["result_json"]["scores_artifact_id"])
        assert artifact is not None
        path = Path(artifact.path)
        scores = json.loads(path.read_text(encoding="utf-8"))
        coordinates = [{**row, "plddt": float(score)} for row, score in zip(expected, scores["plddt"])]
        assert scores["plddt_coordinates"] == coordinates
        assert sha256_file(path) == artifact.sha256
        if legacy_scores:
            # 좌표가 저장되지 않았던 구버전 산출물을 재현한다.
            scores.pop("plddt_coordinates")
            path.write_text(json.dumps(scores), encoding="utf-8")
            artifact.sha256 = sha256_file(path)
            artifact.size_bytes = path.stat().st_size
            db.commit()
        original_bytes = path.read_bytes()
    _, md = simulate(client, wait, run_id)
    response = client.get(f"/api/runs/{run_id}/predicted-structure")
    assert response.status_code == 200, response.text
    assert response.json()["plddt_coordinates"] == coordinates
    assert len(coordinates) == len(expected)
    assert {row["chain"] for row in coordinates} == {row["chain"] for row in expected}
    rmsf = {(row["chain"], row["residue_number"], row["insertion_code"]): row["rmsf_angstrom"] for row in md["rmsf_per_residue"]}
    for after_upload in (False, True):
        if after_upload:
            # pLDDT 열이 없는 CSV에서도 예측 구조의 점수가 유지되어야 한다.
            csv_text = "residue_number,residue,score,chain,insertion_code\n" + "\n".join(
                f"{row['residue_number']},{row['residue']},0.1,{row['chain']},{row['insertion_code']}" for row in expected
            )
            upload = client.post(f"/api/runs/{run_id}/uploads/discotope", files={"file": ("public.csv", csv_text)})
            assert upload.status_code == 200, upload.text
            committed = client.post(f"/api/runs/{run_id}/uploads/discotope/{upload.json()['upload_id']}/commit", json={})
            assert committed.status_code == 200, committed.text
        response = client.get(f"/api/runs/{run_id}/epitopes")
        assert response.status_code == 200, response.text
        rows = response.json()
        by_key = {(row["chain_id"] or "", row["pos"], row["insertion_code"] or ""): row for row in rows}
        assert len(rows) == len(by_key) == len(expected)
        for coordinate in coordinates:
            key = (coordinate["chain"], coordinate["residue_number"], coordinate["insertion_code"])
            row = by_key[key]
            assert isinstance(row["plddt"], float) and row["plddt"] == coordinate["plddt"]
            assert isinstance(row["rmsf"], float) and row["rmsf"] == rmsf[key]
            assert row["residue"] == coordinate["residue"]
    assert path.read_bytes() == original_bytes


@pytest.mark.parametrize("problem", [None, "length", "missing-pdb", "invalid-pdb"])
def test_legacy_coordinates_use_exact_pdb_identifiers_or_remain_unmapped(client, wait, problem):
    lines = [line for line in PUBLIC_PDB.read_text().splitlines() if line.startswith("ATOM  ") and line[12:16].strip() == "CA"][:3]
    keys = [("A", 10, ""), ("A", 10, "A"), ("B", -2, "")]
    content = "\n".join(line[:21] + chain + f"{number:4d}" + (insertion or " ") + line[27:]
                        for line, (chain, number, insertion) in zip(lines, keys)) + "\nEND\n"
    run_id = seed_run(content.encode())
    _, md = simulate(client, wait, run_id)
    with SessionLocal() as db:
        run = db.get(AnalysisRun, run_id)
        assert run is not None
        job = db.get(Job, run.parameters_json["latest_prediction_job"])
        assert job is not None
        structure = db.get(Structure, job.result_json["structure_id"])
        assert structure is not None and structure.artifact_path
        pdb_path = Path(structure.artifact_path)
        expected = _read_ca_residues(pdb_path)
        scores = [70.0, 80.0, 90.0] if problem != "length" else [70.0]
        path = job_artifact_dir(run_id, job.id) / "legacy_scores.json"
        path.write_text(json.dumps({"plddt": scores}), encoding="utf-8")
        artifact = register_artifact(db, job.id, "PREDICTED_SCORES_JSON", path)
        job.result_json = {**job.result_json, "scores_artifact_id": artifact.id}
        db.commit()
        if problem == "missing-pdb":
            pdb_path.unlink()
        elif problem == "invalid-pdb":
            pdb_path.write_text("invalid", encoding="utf-8")
    prediction = client.get(f"/api/runs/{run_id}/predicted-structure")
    assert prediction.status_code == 200, prediction.text
    rows = client.get(f"/api/runs/{run_id}/epitopes").json()
    if problem:
        assert prediction.json()["plddt_coordinates"] == []
        assert all(row["rmsf"] is None and row["chain_id"] is None and row["residue"] == "-" for row in rows)
    else:
        assert prediction.json()["plddt_coordinates"] == [{**row, "plddt": score} for row, score in zip(expected, scores)]
        values = {(row["chain_id"], row["pos"], row["insertion_code"] or ""): row for row in rows}
        assert len(values) == len(rows) == 3
        for key, score, fluctuation in zip(keys, scores, md["rmsf_per_residue"]):
            assert values[key]["plddt"] == score and values[key]["rmsf"] == fluctuation["rmsf_angstrom"]


@pytest.mark.parametrize("source", ["predicted", "representative"])
@pytest.mark.parametrize("change", ["predict", "import", "extract"])
def test_structure_changes_clear_only_matching_md_and_keep_history(client, wait, md_run, source, change):
    if source == "representative":
        extract_public_chain(client, wait, md_run)
    job, md = simulate(client, wait, md_run, structure_source=source)
    with SessionLocal() as db:
        artifacts = [(row.id, row.path, row.sha256) for row in db.query(Artifact).filter_by(job_id=job["id"]).all()]
    if change == "predict":
        predict_public_structure(client, wait, md_run)
    elif change == "import":
        data, files = import_public_structure(client, md_run)
    else:
        extract_public_chain(client, wait, md_run)
    cleared = source == ("representative" if change == "extract" else "predicted")
    current = client.get(f"/api/runs/{md_run}/md-result").json()
    summary = client.get(f"/api/runs/{md_run}/summary").json()["md"]
    if cleared:
        assert current is None and summary is None
    else:
        assert current == md and summary["job_id"] == job["id"]
    with SessionLocal() as db:
        run = db.get(AnalysisRun, md_run)
        assert run is not None and run.parameters_json["label"] == "보존할 설정"
        assert run.parameters_json["latest_md_job"] == (None if cleared else job["id"])
        stored_job = db.get(Job, job["id"])
        assert stored_job is not None and stored_job.status == "SUCCEEDED"
        assert db.query(Artifact).filter_by(job_id=job["id"]).count() == len(artifacts)
        for artifact_id, path, digest in artifacts:
            assert db.get(Artifact, artifact_id) is not None and sha256_file(Path(path)) == digest
    if change == "import":
        # 동일 구조 재업로드는 새로운 구조 변경이 아니므로 이후 MD를 해제하지 않는다.
        new_job, _ = simulate(client, wait, md_run)
        repeated = client.post(f"/api/runs/{md_run}/external-structure/import", data=data, files=files)
        assert repeated.status_code == 200 and repeated.json()["already_imported"]
        assert client.get(f"/api/runs/{md_run}/md-result").json()["job_id"] == new_job["id"]


def test_md_export_snapshot_import_after_prediction_replacement(client, wait, md_run, tmp_path):
    simulate(client, wait, md_run)
    metadata, package = export_package(client, md_run)
    summary, log = external_result(package, tmp_path)
    predict_public_structure(client, wait, md_run)
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None
    imported = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert imported.status_code == 200, imported.text
    assert client.get(f"/api/runs/{md_run}/md-result").json()["job_id"] == imported.json()["job_id"]
    # 외부 MD 가져오기 Job 역시 다음 구조 갱신에서 포인터만 해제한다.
    predict_public_structure(client, wait, md_run)
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None
    repeated = upload_result(client, md_run, metadata["exchange_id"], summary, log)
    assert repeated.status_code == 200 and repeated.json()["already_imported"]
    assert client.get(f"/api/runs/{md_run}/md-result").json() is None


@pytest.mark.parametrize("metadata_field", ["params_json", "result_json"])
@pytest.mark.parametrize("job_type", ["MD_SIMULATION", "EXTERNAL_MD_IMPORT"])
def test_md_source_is_read_from_job_metadata(client, md_run, metadata_field, job_type):
    with SessionLocal() as db:
        run = db.get(AnalysisRun, md_run)
        assert run is not None
        job = Job(id="MD-SOURCE-" + uuid.uuid4().hex, run_id=md_run, job_type=job_type, status="SUCCEEDED",
                  **{metadata_field: {"structure_source": "predicted"}})
        db.add(job)
        db.flush()
        update_run_params(db, run, latest_md_job=job.id)
        clear_latest_md_for_source(db, run, "representative")
        assert run.parameters_json["latest_md_job"] == job.id
        clear_latest_md_for_source(db, run, "predicted")
        assert run.parameters_json["latest_md_job"] is None
        assert db.get(Job, job.id) is job
