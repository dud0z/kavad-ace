"""전용 DB에서 조회 경로와 저장 파일을 확인한다. 인증·계정은 변경하지 않는다."""
import hashlib
import json
import os
import sys
from pathlib import Path

from seed import DATASET, PROFILE_CODE, require_mockup_environment


def main():
    require_mockup_environment(os.environ)
    sys.path.insert(0, "/app/backend")
    from database import SessionLocal
    from models import AnalysisRun, Artifact, Job, PathogenProfile, Project, Structure
    from routers.projects import get_run_summary
    from routers.sequence_pipeline import get_alignment_result, list_sequences
    from routers.structure_pipeline import get_structure_file, list_pdb_candidates
    from schemas import RunSummary

    with SessionLocal() as db:
        runs = db.query(AnalysisRun).join(Project).join(PathogenProfile).filter(PathogenProfile.code == PROFILE_CODE).all()
        seeded = [run for run in runs if (run.parameters_json or {}).get("mockup_test", {}).get("dataset") == DATASET]
        assert len(seeded) == 1, "검토 회차가 누락되었거나 중복되었습니다."
        run = seeded[0]
        summary = RunSummary.model_validate(get_run_summary(run.id, db))
        sequences = list_sequences(run.id, source=None, host=None, q=None, unmapped_only=False, offset=0, limit=25, db=db)
        assert sequences.total == 1 and sequences.items[0].source == "RCSB" and sequences.items[0].length == 76
        assert summary.sequences["restricted"] == 0 and summary.sequences["mock"] == 1
        candidates = list_pdb_candidates(run.id, db)
        assert len(candidates) == 1 and candidates[0].pdb_id == "1UBQ" and candidates[0].resolution == 1.8
        assert candidates[0].metadata_json["chains"][0]["id"] == "A"
        assert Path(get_structure_file(candidates[0].id, db).path).is_file()
        alignment = get_alignment_result(run.id, job_id=None, db=db)
        assert alignment["msa_length"] == 76 and alignment["consensus_identity_to_reference"] == 100
        assert len(alignment["alignments"]) == 1 and alignment["contains_restricted"] is False
        assert db.query(Structure).filter(Structure.run_id == run.id, Structure.source == "PREDICTED").count() == 0
        artifacts = db.query(Artifact).join(Job).filter(Job.run_id == run.id).all()
        assert len(artifacts) == 6
        for artifact in artifacts:
            assert Path(artifact.path).is_file() and artifact.restricted is False
            assert hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest() == artifact.sha256
        print(json.dumps({"passed": True, "project_id": run.project_id, "run_id": run.id,
                          "sequences": sequences.total, "structures": len(candidates), "artifacts": len(artifacts),
                          "alignment_columns": alignment["msa_length"], "source_preserved": "RCSB",
                          "url": f"http://localhost:5180/work?project={run.project_id}&run={run.id}"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
