"""공식 공개 예측 파일을 mockup-test에만 적재한다. 예측 도구는 실행하지 않는다."""
import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import is_aa
from seed import require_mockup_environment

DIRECTORY = Path(__file__).parent / "data" / "7lkh"
PROFILE_CODE = "MOCKUP-TEST-7LKH"
DATASET = "PUBLIC-7LKH-PREDICTIONS-v1"
THRESHOLD = 0.25


def residues(path):
    model = PDBParser(QUIET=True).get_structure("public", path)[0]
    return [{"chain": "A", "residue_number": row.id[1], "insertion_code": row.id[2].strip(),
             "residue": protein_letters_3to1_extended.get(row.resname, "X"), "plddt": float(row["CA"].bfactor)}
            for row in model["A"] if is_aa(row, standard=False)]


def read_predictions(directory=DIRECTORY):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    expected = {"entry.json", "entity.json", "7lkh.pdb", "7lkh_A_discotope3.csv", "7lkh_A_alphafold.pdb", "LICENSE"}
    if manifest["pdb_id"] != "7LKH" or set(manifest["files"]) != expected:
        raise RuntimeError("지원하는 공개 예측 fixture 구성이 아닙니다.")
    for name, source in manifest["files"].items():
        content = (directory / name).read_bytes()
        if len(content) != source["size_bytes"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
            raise RuntimeError(f"공개 예측 파일 무결성 검사 실패: {name}")
    entity = json.loads((directory / "entity.json").read_text(encoding="utf-8"))
    if [row["scientific_name"] for row in entity["rcsb_entity_source_organism"]] != ["Gallus gallus"]:
        raise RuntimeError("지정한 닭 SCAP 공개 레코드가 아닙니다.")
    solved = residues(directory / "7lkh.pdb")
    predicted = residues(directory / "7lkh_A_alphafold.pdb")
    if len(solved) != 286 or [r["residue"] for r in solved] != [r["residue"] for r in predicted]:
        raise RuntimeError("실험 구조와 공개 예측 구조의 잔기가 일대일로 일치하지 않습니다.")
    lookup = {(row["residue_number"], row["insertion_code"]): index for index, row in enumerate(solved)}
    with (directory / "7lkh_A_discotope3.csv").open(encoding="utf-8", newline="") as stream:
        original_rows = list(csv.DictReader(stream))
    records, mapping = [], []
    seen = set()
    for original in original_rows:
        key = (int(original["res_id"]), "")
        if original["pdb"] != "7lkh_A" or key not in lookup or key in seen:
            raise RuntimeError("공개 CSV의 체인·잔기 번호가 일치하지 않거나 중복됐습니다.")
        seen.add(key)
        index = lookup[key]
        target = predicted[index]
        if original["residue"] != target["residue"]:
            raise RuntimeError("공개 CSV와 구조 파일의 잔기 코드가 일치하지 않습니다.")
        score = float(original["DiscoTope-3.0_score"])
        records.append({**target, "score": score, "rsa": float(original["rsa"]),
                        "is_epitope": score >= THRESHOLD, "source_residue_number": key[0],
                        "source_plddt_placeholder": float(original["pLDDTs"])})
        mapping.append({"source_chain": "A", "source_residue_number": key[0], "source_insertion_code": "",
                        "target_chain": "A", "target_residue_number": target["residue_number"],
                        "target_insertion_code": target["insertion_code"], "residue": target["residue"]})
    if len(records) != len(predicted):
        raise RuntimeError("공개 CSV와 구조의 잔기 수가 다릅니다.")
    return manifest, predicted, records, mapping


def seed_predictions(owner_name):
    require_mockup_environment(os.environ)
    manifest, predicted, records, mapping = read_predictions()
    sys.path.insert(0, "/app/backend")
    from database import SessionLocal, ensure_schema
    from models import (
        AnalysisRun,
        AppUser,
        Artifact,
        AuditEvent,
        EpitopePrediction,
        Job,
        JobLog,
        PathogenProfile,
        Project,
        Sequence,
        Structure,
        utcnow,
    )
    from services.result_batches import new_batch
    from services.runs import build_profile_snapshot
    from storage import job_artifact_dir, register_artifact

    ensure_schema()
    with SessionLocal() as db:
        owner = db.query(AppUser).filter_by(username=owner_name, active=True, role="admin").first()
        if owner is None:
            raise RuntimeError("지정한 활성 관리자 계정이 없습니다.")
        profile = db.query(PathogenProfile).filter_by(code=PROFILE_CODE).first()
        if profile:
            runs = db.query(AnalysisRun).join(Project).filter(Project.pathogen_profile_id == profile.id).all()
            for run in runs:
                if (run.parameters_json or {}).get("mockup_test", {}).get("dataset") == DATASET:
                    artifacts = db.query(Artifact).join(Job).filter(Job.run_id == run.id).all()
                    for artifact in artifacts:
                        if not Path(artifact.path).is_file() or hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest() != artifact.sha256:
                            raise RuntimeError("기존 공개 결과 파일이 변경되어 자동으로 덮어쓰지 않습니다.")
                    return {"created": False, "project_id": run.project_id, "run_id": run.id, "artifacts": len(artifacts)}
            raise RuntimeError("기존 공개 예측 프로파일을 덮어쓰지 않습니다.")
        source_url = manifest["repository_url"]
        sequence = "".join(row["residue"] for row in predicted)
        profile = PathogenProfile(code=PROFILE_CODE, name="목업 테스트 전용 · 닭 SCAP 공개 예측 (7LKH)", version="1.0.0",
                                  target_protein="닭 SCAP · 공개 예측 결과",
                                  collection_rules_json={"organism": "Gallus gallus"}, structure_rules_json={"query": "7LKH"},
                                  cvv_config_json={"name": "공개 예측 파일의 체인 A", "accession": "PDB:7LKH:A",
                                                   "sequence": sequence, "source_url": source_url,
                                                   "note": "공개 예측용 구조 레코드의 목업 테스트 기준입니다."},
                                  hla_json={"alleles": []}, host_categories_json={}, clustering_json={})
        db.add(profile)
        db.flush()
        project = Project(name="[목업 테스트 전용] 공개 예측 결과 · 닭 SCAP 7LKH", pathogen_profile_id=profile.id,
                          owner_user_id=owner.id, owner_name=owner.username,
                          description="AlphaFold2·DiscoTope 공식 공개 결과 파일을 읽어 표시합니다. 원본 실험 구조의 번호와 예측 구조의 번호는 검증된 매핑 파일로 구분합니다. T-cell 결과는 제공되지 않습니다.")
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json=build_profile_snapshot(profile),
                          parameters_json={"mockup_test": {"dataset": DATASET, "source_url": source_url}}, status="STEP4_COMPLETED")
        db.add(run)
        db.flush()
        now = utcnow()
        prediction_job = Job(id=f"MOCKUP-TEST-AF2-{run.id}", run_id=run.id, job_type="STRUCTURE_PREDICT",
                             status="SUCCEEDED", progress=100, worker="공개 예측 fixture 적재",
                             queued_at=now, started_at=now, ended_at=now, params_json={"operation": "public_fixture_import"})
        bcell_job = Job(id=f"MOCKUP-TEST-DT3-{run.id}", run_id=run.id, job_type="MOCKUP_TEST_IMPORT",
                        status="SUCCEEDED", progress=100, worker="공개 예측 fixture 적재",
                        queued_at=now, started_at=now, ended_at=now,
                        params_json={"operation": "public_fixture_import"}, result_json={"source_url": source_url})
        db.add_all([prediction_job, bcell_job])
        db.flush()
        directory = job_artifact_dir(run.id, prediction_job.id)
        for name in [*manifest["files"], "manifest.json"]:
            shutil.copyfile(DIRECTORY / name, directory / name)
        pdb_art = register_artifact(db, prediction_job.id, "PREDICTED_STRUCTURE", directory / "7lkh_A_alphafold.pdb", mime_type="chemical/x-pdb")
        for name in ("entry.json", "entity.json", "7lkh.pdb", "LICENSE", "manifest.json"):
            register_artifact(db, bcell_job.id, "PUBLIC_SOURCE", directory / name)
        csv_art = register_artifact(db, bcell_job.id, "DISCOTOPE_CSV", directory / "7lkh_A_discotope3.csv", mime_type="text/csv")
        score_file = directory / "public_alphafold_scores.json"
        score_file.write_text(json.dumps({"plddt": [r["plddt"] for r in predicted], "plddt_coordinates": predicted,
                                          "prediction_method": "AlphaFold2", "source_url": source_url,
                                          "ptm": None, "max_pae": None}, ensure_ascii=False), encoding="utf-8")
        score_art = register_artifact(db, prediction_job.id, "PREDICTION_SCORES", score_file, mime_type="application/json")
        map_file = directory / "source_to_prediction_residues.json"
        map_file.write_text(json.dumps({"basis": "공식 공개 파일의 잔기 코드가 순서대로 모두 일치함을 검증",
                                        "source": "7lkh.pdb / chain A", "target": "7lkh_A_alphafold.pdb / chain A",
                                        "rows": mapping}, ensure_ascii=False), encoding="utf-8")
        register_artifact(db, bcell_job.id, "RESIDUE_MAPPING", map_file, mime_type="application/json")
        structure = Structure(run_id=run.id, source="PUBLIC_AF2", pdb_id="7LKH", title="닭 SCAP · 공개 AlphaFold2 예측 구조",
                              experimental_method="AlphaFold2 (공개 결과)", is_mock=True, file_format="pdb", artifact_id=pdb_art.id,
                              artifact_path=str(directory / "7lkh_A_alphafold.pdb"),
                              metadata_json={"chains": [{"id": "A", "residues": len(predicted)}], "source_url": source_url,
                                             "organisms": ["Gallus gallus"], "prediction_method": "AlphaFold2"})
        db.add(structure)
        db.flush()
        prediction_job.result_json = {"prediction_method": "AlphaFold2", "source_url": source_url,
                                      "structure_id": structure.id, "num_residues": len(predicted),
                                      "mean_plddt": sum(row["plddt"] for row in predicted) / len(predicted),
                                      "ptm": None, "max_pae": None, "pdb_artifact_id": pdb_art.id,
                                      "scores_artifact_id": score_art.id, "operation": "public_fixture_import"}
        run.parameters_json = {**run.parameters_json, "latest_prediction_job": prediction_job.id}
        batch = new_batch(db, run.id, "B_CELL", job_id=bcell_job.id, artifact_id=csv_art.id,
                          provenance_json={"source_url": source_url, "sha256": csv_art.sha256,
                                           "threshold": THRESHOLD, "threshold_source": "기존 UI 기본값 · 원본 CSV는 점수만 제공",
                                           "coordinate_mapping": str(map_file), "is_mock": True})
        for row in records:
            db.add(EpitopePrediction(run_id=run.id, batch_id=batch.id, epitope_type="B_CELL", method="DiscoTope-3.0",
                                    residue_number=row["residue_number"], residue_code_1=row["residue"], score=row["score"],
                                    is_epitope=row["is_epitope"],
                                    metadata_json={"chain": row["chain"], "insertion_code": row["insertion_code"],
                                                   "rsa": row["rsa"], "plddt": row["plddt"], "source_url": source_url,
                                                   "source_residue_number": row["source_residue_number"],
                                                   "source_plddt_placeholder": row["source_plddt_placeholder"], "threshold": THRESHOLD}))
        db.add(Sequence(run_id=run.id, source="RCSB", accession="PDB:7LKH:A", sequence=sequence,
                        sequence_hash=hashlib.sha256(sequence.encode()).hexdigest(), host_raw="Gallus gallus",
                        host_normalized="Chicken", host_match="standard", restricted=False, is_mock=True,
                        metadata_json={"source_url": source_url, "note": "공개 예측 입력 파일의 체인 A"}))
        db.add_all([JobLog(job_id=prediction_job.id, message="공식 공개 AlphaFold2 구조 파일을 적재했습니다. pTM·PAE는 원본에 없어 미확인입니다. 예측 엔진은 실행하지 않았습니다.\n"),
                    JobLog(job_id=bcell_job.id, message="공식 공개 DiscoTope CSV의 원본 점수를 보존했습니다. 모든 잔기의 일대일 매핑을 검증해 공개 예측 구조 좌표로 표시합니다. T-cell 결과는 없습니다.\n"),
                    AuditEvent(user_id=owner.id, username=owner.username, method="CLI", route="mockup-test/seed-public-predictions",
                               target_json={"project_id": project.id, "run_id": run.id, "dataset": DATASET}, status_code=201,
                               request_id="mockup-test-public-predictions")])
        db.commit()
        return {"created": True, "project_id": project.id, "run_id": run.id, "prediction_residues": len(predicted),
                "bcell_rows": len(records), "artifacts": 9}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="mockup-test 전용 공개 예측 결과 fixture 적재")
    parser.add_argument("--owner", default="uiadmin")
    args = parser.parse_args()
    print(json.dumps(seed_predictions(args.owner), ensure_ascii=False))
