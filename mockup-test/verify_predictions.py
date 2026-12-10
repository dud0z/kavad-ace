"""적재된 공개 예측의 조회 계약·좌표·출처를 검증한다."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from seed import require_mockup_environment
from seed_predictions import DATASET, PROFILE_CODE, read_predictions


def verify(export_path=None):
    require_mockup_environment(os.environ)
    _, predicted, records, _ = read_predictions()
    sys.path.insert(0, "/app/backend")
    from database import SessionLocal
    from models import AnalysisRun, Artifact, Job, PathogenProfile, Project
    from routers.prediction_pipeline import (
        get_integrated_epitopes,
        get_predicted_structure,
    )
    from routers.projects import get_run_summary
    from schemas import RunResponse

    with SessionLocal() as db:
        runs = db.query(AnalysisRun).join(Project).join(PathogenProfile).filter(PathogenProfile.code == PROFILE_CODE).all()
        matches = [run for run in runs if (run.parameters_json or {}).get("mockup_test", {}).get("dataset") == DATASET]
        assert len(matches) == 1, "공개 예측 검토 회차가 없거나 중복되었습니다."
        run = matches[0]
        summary = get_run_summary(run.id, db)
        result = get_predicted_structure(run.id, db)
        assert result is not None and result.prediction_method == "AlphaFold2" and result.source_url
        assert result.ptm is None and result.max_pae is None
        assert result.plddt_scores == [row["plddt"] for row in predicted]
        assert result.num_residues == len(predicted) == 286
        rows = get_integrated_epitopes(run.id, db)
        assert len(rows) == len(records) == 286
        original = {row["residue_number"]: row for row in records}
        for row in rows:
            source = original[row.pos]
            assert row.chain_id == "A" and row.insertion_code is None
            assert row.residue == source["residue"] and row.bcell_score == source["score"]
            assert row.plddt == source["plddt"] and row.tcell_best_affinity is None
        artifacts = db.query(Artifact).join(Job).filter(Job.run_id == run.id).all()
        assert len(artifacts) == 9
        for artifact in artifacts:
            assert hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest() == artifact.sha256
        if export_path:
            Path(export_path).write_text(json.dumps({"run": RunResponse.model_validate(run).model_dump(mode="json"),
                                                     "summary": summary, "prediction": result.model_dump(mode="json"),
                                                     "epitopes": [row.model_dump(mode="json") for row in rows]}, ensure_ascii=False), encoding="utf-8")
        return {"passed": True, "project_id": run.project_id, "run_id": run.id,
                "prediction_residues": result.num_residues, "integrated_rows": len(rows),
                "missing_ptm_pae_preserved": True, "tcell_values_absent": True, "artifacts": len(artifacts)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="mockup-test 공개 예측 조회 검증")
    parser.add_argument("--export")
    args = parser.parse_args()
    print(json.dumps(verify(args.export), ensure_ascii=False))
