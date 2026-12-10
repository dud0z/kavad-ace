import hashlib
from typing import Any, Dict

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from config import settings
from services.job_presentation import visible_job_counts
from models import (
    AnalysisRun, Approval, Artifact, Job, PathogenProfile, ResultBatch, Sequence, Structure
)
from services.result_projection import epitope_counts


def version_tuple(version) -> tuple:
    try:
        return tuple(int(x) for x in str(version or "0").split("."))
    except ValueError:
        return (0,)


def get_run_or_404(db: Session, run_id: int) -> AnalysisRun:
    run = db.get(AnalysisRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Analysis run not found.")
    return run


def build_profile_snapshot(profile: PathogenProfile, params: dict | None = None) -> Dict[str, Any]:
    """Rule 2: Run 생성 시점의 프로파일 불변 스냅샷."""
    snapshot = {
        "profile_id": profile.id,
        "name": profile.name,
        "code": profile.code,
        "version": profile.version,
        "target_protein": profile.target_protein,
        "collection_rules": profile.collection_rules_json or {},
        "structure_rules": profile.structure_rules_json or {},
        "host_categories": profile.host_categories_json or {},
        "cvv_config": profile.cvv_config_json or {},
        "hla": profile.hla_json or {},
        "clustering": profile.clustering_json or {},
    }
    if profile.code == "CUSTOM":
        params = params or {}
        snapshot["is_custom"] = True
        snapshot["target_protein"] = params.get("target_protein") or profile.target_protein
        for parameter, field in (("custom_collection_rules", "collection_rules"),
                                 ("custom_structure_rules", "structure_rules"), ("custom_cvv", "cvv_config")):
            if parameter in params:
                snapshot[field] = params[parameter]
    return snapshot


PROJECT_TARGET_PREFIX = "대상 단백질: "


def project_target_protein(description: str | None) -> str | None:
    """DDL 변경 없이 프로젝트 설명 첫 줄에 저장한 자유 설정 기본값을 읽는다."""
    first = (description or "").split("\n", 1)[0]
    return first.removeprefix(PROJECT_TARGET_PREFIX).strip() or None if first.startswith(PROJECT_TARGET_PREFIX) else None


def update_run_params(db: Session, run: AnalysisRun, **values: Any) -> None:
    params = dict(run.parameters_json or {})
    params.update(values)
    run.parameters_json = params


def clear_latest_md_for_source(db: Session, run: AnalysisRun, structure_source: str) -> None:
    """갱신되는 구조 소스의 MD 포인터만 해제하고 작업·산출물 이력은 보존한다."""
    job_id = (run.parameters_json or {}).get("latest_md_job")
    job = db.get(Job, job_id) if job_id else None
    if not job or job.run_id != run.id or job.job_type not in ("MD_SIMULATION", "EXTERNAL_MD_IMPORT"):
        return
    source = (job.result_json or {}).get("structure_source") or (job.params_json or {}).get("structure_source")
    if source == structure_source:
        update_run_params(db, run, latest_md_job=None)


def run_summary(db: Session, run: AnalysisRun) -> Dict[str, Any]:
    snap = run.profile_snapshot_json or {}
    seq_q = db.query(Sequence).filter(Sequence.run_id == run.id)
    seq_total = seq_q.count()
    by_source = dict(db.query(Sequence.source, func.count()).filter(Sequence.run_id == run.id)
                     .group_by(Sequence.source).all())
    restricted = seq_q.filter(Sequence.restricted.is_not(False)).count()
    mock = seq_q.filter(Sequence.is_mock.is_(True)).count()
    unmapped = seq_q.filter(Sequence.host_match.in_(("unmapped", "empty"))).count()

    jobs = db.query(Job).filter(Job.run_id == run.id).all()
    job_counts = visible_job_counts(db, run.id)

    alignment = None
    align_jobs = sorted((j for j in jobs if j.job_type == "ALIGNMENT"), key=lambda j: j.queued_at, reverse=True)
    if align_jobs:
        latest = align_jobs[0]
        res = latest.result_json or {}
        alignment = {"job_id": latest.id, "status": latest.status, "engine": res.get("engine"),
                     "total_sequences": res.get("total_sequences"),
                     # 조회 가능한 정렬 결과 산출물이 있는 Job (v1.0 데이터에는 없음)
                     "result_job_id": (run.parameters_json or {}).get("latest_alignment_job")}

    structures = db.query(Structure).filter(Structure.run_id == run.id).all()
    rep = next((s for s in structures if s.is_representative), None)
    rep_info = None
    if rep:
        extracted = (rep.metadata_json or {}).get("extracted")
        rep_info = {"structure_id": rep.id, "pdb_id": rep.pdb_id, "chain_id": rep.chain_id,
                    "extracted": bool(extracted and extracted.get("chain_id") == rep.chain_id)}

    artifact_count = db.query(Artifact).join(Job).filter(Job.run_id == run.id).count()
    approval_count = db.query(Approval).filter(Approval.run_id == run.id).count()

    # 화면 갱신 트리거: 데이터에 영향을 주는 값이 바뀌면 달라진다
    batch_ids = db.query(ResultBatch.id).filter_by(run_id=run.id, is_current=True).order_by(ResultBatch.id).all()
    stamp = "|".join(str(x) for x in [
        run.status, seq_total, unmapped, len(structures), approval_count, artifact_count,
        sorted((j.id, j.status, j.progress) for j in jobs),
        (run.parameters_json or {}).get("host_overrides"),
        (run.parameters_json or {}).get("latest_md_job"),
        batch_ids,
    ])
    current = run.project.profile
    outdated = bool(snap.get("code") != "CUSTOM" and current
                    and version_tuple(current.version) > version_tuple(snap.get("version")))
    pred_jobs = sorted((j for j in jobs if j.job_type in ("STRUCTURE_PREDICT", "EXTERNAL_STRUCTURE_IMPORT")), key=lambda j: j.queued_at, reverse=True)
    prediction_info = None
    if pred_jobs:
        latest_pred = pred_jobs[0]
        res = latest_pred.result_json or {}
        prediction_info = {
            "job_id": latest_pred.id,
            "status": latest_pred.status,
            "mean_plddt": res.get("mean_plddt"),
            "num_residues": res.get("num_residues"),
        }

    # 구조가 바뀌어 해제된 과거 결과를 대시보드의 현재 결과로 다시 노출하지 않는다.
    md_pointer = (run.parameters_json or {}).get("latest_md_job")
    md_jobs = sorted((job for job in jobs if job.job_type in ("MD_SIMULATION", "EXTERNAL_MD_IMPORT")
                      and (job.status != "SUCCEEDED" or job.id == md_pointer)),
                     key=lambda job: job.queued_at, reverse=True)
    md_info = None
    if md_jobs:
        latest_md = md_jobs[0]
        md_result = latest_md.result_json or {}
        md_info = {
            "job_id": latest_md.id, "status": latest_md.status,
            "result_job_id": (run.parameters_json or {}).get("latest_md_job"),
            "duration_ns": md_result.get("duration_ns", (latest_md.params_json or {}).get("duration_ns")),
            **{key: md_result.get(key) for key in ("mean_rmsd_angstrom", "final_rmsd_angstrom", "mean_rmsf_angstrom",
                                                  "is_mock", "is_placeholder", "summary_artifact_id", "log_csv_artifact_id")},
        }

    from services.result_batches import current_predictions
    epitopes_info = epitope_counts(current_predictions(db, run.id).all())

    return {
        "run_id": run.id,
        "status": run.status,
        "adapter_mode": settings.ADAPTER_MODE,
        "profile": {"code": snap.get("code"), "name": snap.get("name"), "version": snap.get("version"),
                    "is_custom": snap.get("code") == "CUSTOM",
                    "target_protein": snap.get("target_protein"),
                    "cvv_name": (snap.get("cvv_config") or {}).get("name"),
                    "cvv_accession": (snap.get("cvv_config") or {}).get("accession"),
                    "latest_version": current.version if current else None,
                    "outdated": outdated},
        "sequences": {"total": seq_total, "ncbi": by_source.get("NCBI", 0), "gisaid": by_source.get("GISAID", 0),
                      "restricted": restricted, "mock": mock},
        "unmapped_hosts": unmapped,
        "alignment": alignment,
        "structures": {"candidates": len(structures), "representative": rep_info},
        "jobs": job_counts,
        "artifacts": artifact_count,
        "prediction": prediction_info,
        "epitopes": epitopes_info,
        "md": md_info,
        "data_version": hashlib.sha1(stamp.encode("utf-8")).hexdigest()[:12],
    }
