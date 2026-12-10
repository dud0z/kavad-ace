from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from adapters.ncbi_adapter import build_query
from models import AnalysisRun, Approval, PathogenProfile, Project
from schemas import (
    ApprovalResponse, ProjectCreate, ProjectResponse, RunCreate, RunResponse, RunSummary, ToolSnapshotResponse
)
from services.runs import PROJECT_TARGET_PREFIX, build_profile_snapshot, get_run_or_404, project_target_protein, run_summary
from routers.profiles import CUSTOM_PROFILE_CODE, ensure_custom_profile
from services.tool_versions import capture_versions, read_versions

router = APIRouter(prefix="", tags=["Projects & Runs"])


@router.get("/projects", response_model=List[ProjectResponse])
def list_projects(db: Session = Depends(get_db)):
    return db.query(Project).order_by(Project.created_at.desc()).all()


@router.post("/projects", response_model=ProjectResponse)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    profile = (ensure_custom_profile(db) if payload.pathogen_profile_id is None else
               db.query(PathogenProfile).filter_by(id=payload.pathogen_profile_id).with_for_update().first())
    if not profile:
        raise HTTPException(status_code=404, detail="Pathogen profile not found.")
    if not profile.active and profile.code != CUSTOM_PROFILE_CODE:
        raise HTTPException(status_code=409, detail="비활성화된 프로파일로 새 프로젝트를 만들 수 없습니다.")
    description = payload.description
    if payload.target_protein is not None:
        target = " ".join(payload.target_protein.split())
        if not target:
            raise HTTPException(status_code=422, detail="대상 단백질명을 입력해 주세요.")
        description = f"{PROJECT_TARGET_PREFIX}{target}" + (f"\n{description}" if description else "")
    project = Project(
        name=payload.name.strip(),
        pathogen_profile_id=profile.id,
        description=description,
        owner_name=payload.owner_name,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/projects/{project_id}", response_model=ProjectResponse)
def get_project(project_id: int, db: Session = Depends(get_db)):
    proj = db.get(Project, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found.")
    return proj


@router.get("/projects/{project_id}/runs", response_model=List[RunResponse])
def list_runs(project_id: int, db: Session = Depends(get_db)):
    return db.query(AnalysisRun).filter(AnalysisRun.project_id == project_id).order_by(AnalysisRun.id.desc()).all()


@router.post("/projects/{project_id}/runs", response_model=RunResponse)
def create_run(project_id: int, payload: RunCreate, db: Session = Depends(get_db)):
    proj = db.get(Project, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found.")
    params = dict(payload.parameters or {})
    if proj.profile.code == CUSTOM_PROFILE_CODE and not params.get("target_protein"):
        target = project_target_protein(proj.description)
        if target:
            params["target_protein"] = target
    if params.get("custom_collection_rules"):
        try:
            build_query(params["custom_collection_rules"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.label:
        params["label"] = payload.label.strip()
    run = AnalysisRun(
        project_id=project_id,
        profile_snapshot_json=build_profile_snapshot(proj.profile, params),  # 생성 시점에만 사용자 기본값을 반영한다.
        parameters_json=params,
        status="INITIALIZED",
    )
    db.add(run)
    db.flush()
    capture_versions(db, "run_creation", run.id)
    db.commit()
    db.refresh(run)
    return run


@router.get("/runs/{run_id}", response_model=RunResponse)
def get_run(run_id: int, db: Session = Depends(get_db)):
    return get_run_or_404(db, run_id)


@router.get("/runs/{run_id}/tool-versions", response_model=ToolSnapshotResponse)
def get_run_tool_versions(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    return read_versions(db, "run_creation", run_id)


@router.get("/runs/{run_id}/summary", response_model=RunSummary)
def get_run_summary(run_id: int, db: Session = Depends(get_db)):
    return run_summary(db, get_run_or_404(db, run_id))


@router.get("/runs/{run_id}/approvals", response_model=List[ApprovalResponse])
def get_run_approvals(run_id: int, db: Session = Depends(get_db)):
    return db.query(Approval).filter(Approval.run_id == run_id).order_by(Approval.created_at.desc()).all()
