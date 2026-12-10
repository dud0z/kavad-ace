from pathlib import Path
from typing import List

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from job_engine import job_engine
from models import Artifact, Job, JobLog
from schemas import ArtifactResponse, JobAccepted, JobDetailResponse, JobResponse, JobRetryRequest, ToolSnapshotResponse
from services.runs import get_run_or_404
from services.job_presentation import job_state_view
from services.tool_versions import read_versions
from storage import is_within, sha256_file

router = APIRouter(prefix="", tags=["Jobs & Artifacts"])


@router.get("/runs/{run_id}/jobs", response_model=List[JobResponse])
def get_run_jobs(run_id: int, db: Session = Depends(get_db)):
    # 목록에는 로그를 싣지 않는다 (상세/로그 엔드포인트 사용)
    jobs = db.query(Job).filter(Job.run_id == run_id).order_by(Job.queued_at.desc()).all()
    return [JobResponse.model_validate(job).model_copy(update=job_state_view(db, job)) for job in jobs]


@router.get("/jobs/{job_id}", response_model=JobDetailResponse)
def get_job_status(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return JobDetailResponse.model_validate(job).model_copy(update=job_state_view(db, job))


@router.get("/jobs/{job_id}/tool-versions", response_model=ToolSnapshotResponse)
def get_job_tool_versions(job_id: str, db: Session = Depends(get_db)):
    if db.get(Job, job_id) is None:
        raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다.")
    return read_versions(db, "job_start", job_id)


@router.get("/jobs/{job_id}/logs")
def get_job_logs(job_id: str, after_id: int | None = None, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    query = db.query(JobLog).filter(JobLog.job_id == job_id)
    if after_id is not None:
        query = query.filter(JobLog.id > after_id)
    rows = query.order_by(JobLog.id).limit(1000).all() if after_id is not None else query.order_by(JobLog.id).all()
    return {"job_id": job.id, "status": job_state_view(db, job)["status"], "progress": job.progress,
            "logs": "".join(row.message for row in rows), "next_cursor": rows[-1].id if rows else after_id}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db)):
    if not job_engine.cancel(db, job_id):
        raise HTTPException(status_code=400, detail="Job could not be cancelled or has already completed.")
    return {"status": job_engine.status(job_id), "message": f"작업 {job_id}의 취소 요청을 처리했습니다."}


@router.post("/jobs/{job_id}/retry", response_model=JobAccepted)
def retry_job(job_id: str, db: Session = Depends(get_db), payload: JobRetryRequest | None = Body(default=None)):
    """실패·취소된 원본 이력을 남기고 선택한 고정 RAM 등급으로 새 작업을 만든다."""
    try:
        job = job_engine.retry(db, job_id, payload.ram_grade if payload else None)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JobAccepted(job_id=job.id, status=job.status, run_id=job.run_id, job_type=job.job_type)


@router.get("/runs/{run_id}/artifacts", response_model=List[ArtifactResponse])
def list_run_artifacts(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    rows = (db.query(Artifact, Job.job_type).join(Job, Artifact.job_id == Job.id)
            .filter(Job.run_id == run_id).order_by(Artifact.created_at.desc(), Artifact.id.desc()).all())
    return [ArtifactResponse.model_validate(art).model_copy(update={"job_type": job_type}) for art, job_type in rows]


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: int, db: Session = Depends(get_db)):
    art = db.get(Artifact, artifact_id)
    if not art:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    # SEC-05: restricted(GISAID 유래) 산출물은 반출 차단. (인증/RBAC 도입 후 권한자 예외 처리 예정)
    if art.restricted is not False:
        raise HTTPException(status_code=403,
                            detail="Restricted(GISAID 유래) 산출물은 다운로드할 수 없습니다 (SEC-05).")
    path = Path(art.path)
    if not path.exists() or not is_within(path, settings.STORAGE_DIR):
        raise HTTPException(status_code=404, detail="Artifact file is missing.")
    # Rule 2: 저장 당시 SHA-256과 일치하는지 검증 후 제공
    if art.integrity_status != "VERIFIED":
        raise HTTPException(status_code=409, detail="구 산출물의 원본 무결성이 확인되지 않았습니다.")
    if sha256_file(path) != art.sha256:
        raise HTTPException(status_code=409, detail="Artifact integrity check failed (SHA-256 mismatch).")
    return FileResponse(path=str(path), filename=art.name, media_type=art.mime_type,
                        headers={"X-Artifact-SHA256": art.sha256})
