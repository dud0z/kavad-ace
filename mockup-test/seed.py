"""mockup-test 전용 공개 레코드를 적재한다. 운영 이미지에는 포함하지 않는다."""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

PROJECT = "kavad-mockup-test"
PROFILE_CODE = "MOCKUP-TEST-1UBQ"
DATASET = "RCSB-1UBQ-v1"
DATA_DIR = Path(__file__).parent / "data" / "1ubq"


def require_mockup_environment(environment):
    """호스트에서 컨테이너·볼륨을 검증한 명시적 mock 실행만 허용한다."""
    expected = {"KAVAD_MOCKUP_TEST_PROJECT": PROJECT, "ADAPTER_MODE": "mock",
                "PGHOST": "postgres", "KAVAD_STORAGE_DIR": "/app/storage"}
    if any(environment.get(key) != value for key, value in expected.items()):
        raise RuntimeError("전용 PowerShell 명령으로 검증한 mockup-test mock 환경에서만 적재할 수 있습니다.")
    if environment.get("DATABASE_URL"):
        raise RuntimeError("DB 주소를 별도로 덮어쓴 환경에서는 적재할 수 없습니다.")


def read_dataset(directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["pdb_id"] != "1UBQ" or set(manifest["files"]) != {"entry.json", "entity.json", "1ubq.pdb"}:
        raise RuntimeError("지원하는 공개 데이터셋 구성이 아닙니다.")
    for name, source in manifest["files"].items():
        content = (directory / name).read_bytes()
        if len(content) != source["size_bytes"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
            raise RuntimeError(f"공개 데이터 원본 무결성 검사 실패: {name}")
    entry = json.loads((directory / "entry.json").read_text(encoding="utf-8"))
    entity = json.loads((directory / "entity.json").read_text(encoding="utf-8"))
    sequence = "".join(entity["entity_poly"]["pdbx_seq_one_letter_code_can"].split())
    if entry["rcsb_id"] != "1UBQ" or len(sequence) != 76:
        raise RuntimeError("1UBQ 원본 메타데이터와 서열 길이가 일치하지 않습니다.")
    return manifest, entry, entity, sequence


def seed(owner_name):
    require_mockup_environment(os.environ)
    manifest, entry, entity, sequence = read_dataset(DATA_DIR)
    sys.path.insert(0, "/app/backend")
    from adapters.alignment_engine import AlignInput, align
    from adapters.rcsb_adapter import parse_entry
    from adapters.structure_tools import inspect_chains
    from database import SessionLocal, ensure_schema
    from models import (
        AnalysisRun,
        AppUser,
        Artifact,
        AuditEvent,
        Job,
        JobLog,
        PathogenProfile,
        Project,
        Sequence,
        Structure,
        utcnow,
    )
    from services.runs import build_profile_snapshot
    from storage import job_artifact_dir, register_artifact

    ensure_schema()
    source_path = DATA_DIR / "1ubq.pdb"
    chains = inspect_chains(source_path, "pdb")
    if len(chains) != 1 or chains[0]["id"] != "A" or chains[0]["sequence"] != sequence:
        raise RuntimeError("공개 구조 파일과 RCSB 서열이 일치하지 않습니다.")
    with SessionLocal() as db:
        owner = db.query(AppUser).filter_by(username=owner_name, active=True).first()
        if not owner or owner.role != "admin":
            raise RuntimeError("지정한 활성 관리자 계정이 없습니다. 먼저 mockup-test 관리자 계정을 생성하세요.")
        profile = db.query(PathogenProfile).filter_by(code=PROFILE_CODE).first()
        if profile:
            existing = db.query(AnalysisRun).join(Project).filter(Project.pathogen_profile_id == profile.id).all()
            for run in existing:
                if (run.parameters_json or {}).get("mockup_test", {}).get("dataset") == DATASET:
                    artifacts = db.query(Artifact).join(Job).filter(Job.run_id == run.id).all()
                    for artifact in artifacts:
                        if not Path(artifact.path).is_file() or hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest() != artifact.sha256:
                            raise RuntimeError("기존 검토 데이터의 파일이 없거나 변경되었습니다. 자동으로 덮어쓰지 않습니다.")
                    return {"created": False, "project_id": run.project_id, "run_id": run.id,
                            "dataset": DATASET, "artifacts": len(artifacts)}
            raise RuntimeError("동일한 전용 프로파일이 이미 있습니다. 기존 내용을 덮어쓰지 않습니다.")
        profile = PathogenProfile(
            code=PROFILE_CODE, name="목업 테스트 전용 · 사람 유비퀴틴 (1UBQ)", version="1.0.0",
            target_protein="Ubiquitin · 공개 레코드 목업 테스트",
            collection_rules_json={"organism": "Homo sapiens", "protein_name": "ubiquitin"},
            structure_rules_json={"query": "1UBQ", "methods": ["X-RAY DIFFRACTION"]},
            cvv_config_json={"name": "공개 1UBQ 체인 A · 목업 테스트 기준", "accession": "PDB:1UBQ:A",
                             "sequence": sequence, "source_url": manifest["entry_url"],
                             "note": "공개 레코드 자기 비교를 위한 기준입니다. 백신 후보나 적합성 판정이 아닙니다."},
            hla_json={"alleles": []}, host_categories_json={}, clustering_json={})
        db.add(profile)
        db.flush()
        project = Project(name="[목업 테스트 전용] 공개 유비퀴틴 · 1UBQ", pathogen_profile_id=profile.id,
                          owner_user_id=owner.id, owner_name=owner.username,
                          description="RCSB PDB 1UBQ 공개 원본의 서열·정렬·3D 구조·산출물 목업 테스트용. 구조 예측·에피토프 결과는 포함하지 않습니다.")
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json=build_profile_snapshot(profile),
                          parameters_json={"mockup_test": {"dataset": DATASET, "source_url": manifest["entry_url"]}},
                          status="STEP1_COMPLETED")
        db.add(run)
        db.flush()
        now = utcnow()
        import_job = Job(id=f"MOCKUP-TEST-1UBQ-{run.id}", run_id=run.id, job_type="MOCKUP_TEST_IMPORT",
                         status="SUCCEEDED", progress=100, worker="공개 fixture 적재 명령",
                         queued_at=now, started_at=now, ended_at=now,
                         params_json={"dataset": DATASET}, result_json={"source": manifest["entry_url"], "is_mock": True})
        db.add(import_job)
        db.flush()
        directory = job_artifact_dir(run.id, import_job.id)
        for name in ("entry.json", "entity.json", "1ubq.pdb", "manifest.json"):
            shutil.copyfile(DATA_DIR / name, directory / name)
        structure_artifact = register_artifact(db, import_job.id, "STRUCTURE_FILE", directory / "1ubq.pdb", mime_type="chemical/x-pdb")
        for name in ("entry.json", "entity.json", "manifest.json"):
            register_artifact(db, import_job.id, "PUBLIC_SOURCE_JSON", directory / name, mime_type="application/json")
        fasta = directory / "1ubq_A.fasta"
        fasta.write_text(f">PDB:1UBQ:A RCSB PDB / Homo sapiens / Ubiquitin\n{sequence}\n", encoding="utf-8")
        register_artifact(db, import_job.id, "FASTA", fasta)
        seq = Sequence(run_id=run.id, source="RCSB", accession="PDB:1UBQ:A", sequence=sequence,
                       sequence_hash=hashlib.sha256(sequence.encode()).hexdigest(), host_raw="Homo sapiens",
                       host_normalized="Human", host_match="standard", restricted=False, is_mock=True,
                       origin_job_id=import_job.id, metadata_json={"source_url": manifest["entry_url"], "mockup_test": True})
        db.add(seq)
        db.flush()
        metadata = parse_entry({**entry, "polymer_entities": [entity]})
        metadata.update(chains=[{key: value for key, value in chains[0].items() if key != "sequence"}],
                        source_url=manifest["entry_url"], mockup_test=True)
        db.add(Structure(run_id=run.id, source="RCSB", pdb_id="1UBQ", title=metadata["title"],
                         resolution=metadata["resolution"], experimental_method=metadata["experimental_method"],
                         is_mock=True, is_representative=False, file_format="pdb",
                         artifact_id=structure_artifact.id, artifact_path=str(directory / "1ubq.pdb"), metadata_json=metadata))
        # 동일한 공개 레코드 한 건을 자기 자신과 비교한다. 변형·신규 서열을 만들지 않는다.
        alignment = align([AlignInput(str(seq.id), "PDB:1UBQ:A | Human", sequence, False)],
                          "PDB:1UBQ:A", sequence, "builtin")
        align_job = Job(id=f"MOCKUP-TEST-ALIGN-{run.id}", run_id=run.id, job_type="ALIGNMENT",
                        status="SUCCEEDED", progress=100, worker="공개 fixture 적재 명령",
                        queued_at=now, started_at=now, ended_at=utcnow(), params_json={"mockup_test": True},
                        result_json={"engine": alignment["engine"], "total_sequences": 1, "is_mock": True})
        db.add(align_job)
        db.flush()
        alignment.update(reference_meta={"type": "profile", "accession": "PDB:1UBQ:A", "restricted": False},
                         job_id=align_job.id, selected_ids=[seq.id], available_sequences=1)
        result_path = job_artifact_dir(run.id, align_job.id) / "alignment_result.json"
        result_path.write_text(json.dumps(alignment, ensure_ascii=False), encoding="utf-8")
        register_artifact(db, align_job.id, "ALIGNMENT_JSON", result_path, mime_type="application/json")
        run.parameters_json = {**run.parameters_json, "latest_alignment_job": align_job.id}
        db.add_all([JobLog(job_id=import_job.id, message="RCSB PDB 1UBQ 공개 원본 3개 파일의 SHA-256 검증 및 적재 완료. 외부 예측 도구를 실행하지 않았습니다.\n"),
                    JobLog(job_id=align_job.id, message="사람 유비퀴틴 공개 레코드 1건을 동일한 참조와 내장 정렬기로 비교했습니다.\n"),
                    AuditEvent(user_id=owner.id, username=owner.username, method="CLI", route="mockup-test/seed-1ubq",
                               target_json={"project_id": project.id, "run_id": run.id, "dataset": DATASET},
                               status_code=201, request_id="mockup-test-seed")])
        db.commit()
        return {"created": True, "project_id": project.id, "run_id": run.id, "dataset": DATASET,
                "sequence_count": 1, "structure_count": 1, "artifacts": 6}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="mockup-test 전용 공개 1UBQ 화면 데이터 적재")
    parser.add_argument("--owner", default="uiadmin")
    arguments = parser.parse_args()
    print(json.dumps(seed(arguments.owner), ensure_ascii=False))
