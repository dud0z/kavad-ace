"""기존 Job·Artifact를 통한 MD 결과 조회. 다른 회차의 포인터를 사용하지 않는다."""
from sqlalchemy.orm import Session

from models import AnalysisRun, Artifact, Job
from services.external_md_io import METRIC_FIELDS, artifact_path, read_json

MD_RESULT_JOB_TYPES = ("MD_SIMULATION", "EXTERNAL_MD_IMPORT")


def md_result(db: Session, run: AnalysisRun) -> dict | None:
    job_id = (run.parameters_json or {}).get("latest_md_job")
    job = db.get(Job, job_id) if job_id else None
    if job is None or job.run_id != run.id or job.job_type not in MD_RESULT_JOB_TYPES or job.status != "SUCCEEDED":
        return None
    artifacts = {artifact.type: artifact for artifact in db.query(Artifact).filter_by(job_id=job.id).all()}
    summary_artifact = artifacts.get("MD_SUMMARY_JSON")
    if summary_artifact is None:
        return None
    summary = read_json(artifact_path(db, run.id, summary_artifact).read_bytes())
    log_artifact = artifacts.get("MD_STATE_LOG_CSV")
    metadata = job.result_json or {}
    return {
        **{key: summary[key] for key in METRIC_FIELDS},
        "rmsd_series": summary["rmsd_series"], "rmsf_per_residue": summary["rmsf_per_residue"],
        "mode": summary["mode"], "is_mock": summary["mode"] == "mock",
        "is_placeholder": summary.get("is_placeholder", False),
        "num_residues": len(summary["rmsf_per_residue"]),
        "job_id": job.id, "status": job.status, "created_at": (job.ended_at or job.queued_at).isoformat() + "Z",
        "structure_source": metadata.get("structure_source"), "structure_id": metadata.get("structure_id"),
        "pdb_sha256": metadata.get("pdb_sha256"), "exchange_id": metadata.get("exchange_id"),
        "summary_artifact_id": summary_artifact.id,
        "log_csv_artifact_id": log_artifact.id if log_artifact else None,
        "artifact_ids": [summary_artifact.id] + ([log_artifact.id] if log_artifact else []),
        "execution": summary.get("execution"),
        "protocol": summary.get("protocol"), "stage_steps": summary.get("stage_steps"),
        "protocol_applied": summary.get("protocol_applied"), "production_ensemble": summary.get("production_ensemble"),
    }
