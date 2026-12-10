"""MD 비동기 실행과 외부 GPU 실행 결과의 파일 교환 API."""
import hashlib
import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from adapters.md_simulator import get_md_simulator
from adapters.md_protocol import PROTOCOL_FIELDS, PROTOCOL_DEFAULTS, MAX_MD_FRAMES, protocol_plan
from config import settings
from database import SessionLocal, get_db
from job_engine import JobCancelled, JobContext, JobError, job_engine
from models import AnalysisRun, Artifact, Job, Structure, utcnow
from schemas import JobAccepted, MdSimulationRequest
from services.external_md_io import (
    MAX_FILE_BYTES, METRIC_FIELDS, artifact_path, export_manifest, inspect_pdb,
    list_structure_sources, read_json, resolve_structure, validate_log, validate_summary,
)
from services.md_package import write_package
from services.md_results import md_result
from services.md_runtime import MdTiming, inspect_md_workers
from services.job_execution import active_job_clause
from services.runs import get_run_or_404, update_run_params
from storage import is_within, job_artifact_dir, register_artifact

router = APIRouter(tags=["분자동역학(MD)·외부 GPU 파일 교환"])


async def _validate_json_body(request: Request) -> None:
    # NaN/Inf 원본값이 스키마 오류 응답에 실려 JSON 직렬화 오류로 바뀌지 않게 한다.
    content = await request.body()
    if content:
        try:
            read_json(content)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


def _no_active_job(db: Session, run_id: int) -> None:
    if db.query(Job.id).filter(Job.run_id == run_id, active_job_clause()).first():
        raise HTTPException(409, "진행 중인 작업이 끝난 뒤 MD 실행·결과 가져오기를 요청해주세요.")


def _source(db: Session, run: AnalysisRun, source: str) -> dict:
    try:
        return resolve_structure(db, run, source)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _register_result(db: Session, job: Job, directory: Path, summary: dict, has_log: bool) -> dict:
    summary_artifact = register_artifact(db, job.id, "MD_SUMMARY_JSON", directory / "md_summary.json", mime_type="application/json")
    log_artifact = register_artifact(db, job.id, "MD_STATE_LOG_CSV", directory / "md_state_log.csv", mime_type="text/csv") if has_log else None
    result = {
        **{key: summary[key] for key in METRIC_FIELDS},
        **{key: summary.get(key) for key in ("structure_source", "structure_id", "pdb_sha256", "exchange_id")},
        "num_residues": len(summary["rmsf_per_residue"]),
        "mode": summary["mode"], "is_mock": summary["mode"] == "mock", "is_placeholder": summary["is_placeholder"],
        "summary_artifact_id": summary_artifact.id,
        "log_csv_artifact_id": log_artifact.id if log_artifact else None,
        "artifact_ids": [summary_artifact.id] + ([log_artifact.id] if log_artifact else []),
        "execution": summary.get("execution"),
        "protocol": summary.get("protocol"),
    }
    job.result_json = result
    return result


def _remove_failed_output(directory: Path) -> None:
    if is_within(directory, settings.ARTIFACT_DIR) and directory.resolve() != settings.ARTIFACT_DIR.resolve():
        shutil.rmtree(directory, ignore_errors=True)


@router.post("/runs/{run_id}/md-simulate", response_model=JobAccepted, dependencies=[Depends(_validate_json_body)])
def trigger_md_simulation(
    run_id: int, req: MdSimulationRequest = Body(default_factory=MdSimulationRequest), db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    db.refresh(run, with_for_update=True)
    _no_active_job(db, run_id)
    source = _source(db, run, req.structure_source)
    params = {**{key: value for key, value in source.items() if key != "pdb_bytes"}, **req.model_dump(),
              "timestep_fs": req.protocol["timestep_fs"], **protocol_plan(req.protocol, req.duration_ns)}
    job = job_engine.enqueue(db, run_id, "MD_SIMULATION", params)
    return JobAccepted(job_id=job.id, run_id=run_id, job_type=job.job_type, status=job.status)


@job_engine.register("MD_SIMULATION")
async def _md_simulation_job(ctx: JobContext) -> None:
    ctx.progress(5, "MD 입력 구조의 무결성 확인")
    try:
        with SessionLocal() as db:
            artifact = db.get(Artifact, ctx.params["input_artifact_id"])
            content = artifact_path(db, ctx.run_id, artifact).read_bytes()
        inspected = inspect_pdb(content)
        if inspected["pdb_sha256"] != ctx.params["pdb_sha256"] or inspected["residue_coordinates"] != ctx.params["residue_coordinates"]:
            raise ValueError("큐에 등록된 이후 MD 입력 구조가 변경되었습니다.")
    except ValueError as exc:
        raise JobError("MD_INPUT_INVALID", str(exc)) from exc
    try:
        simulator = get_md_simulator()
    except RuntimeError as exc:
        raise JobError("MD_TOOL_UNAVAILABLE", str(exc)) from exc
    directory = job_artifact_dir(ctx.run_id, ctx.job_id)
    input_path = directory / "input.pdb"
    input_path.write_bytes(content)
    ctx.progress(15, f"분자동역학(MD) 시작 (모드: {simulator.mode})")
    last_reported = 0.0
    last_stage = ""
    timing = MdTiming()
    protocol = ctx.params.get("protocol")
    timestep_fs = ctx.params.get("timestep_fs", 2.0)
    plan = protocol_plan(protocol, ctx.params["duration_ns"]) if protocol else {"nvt_steps": 0, "npt_steps": 0, "steps": ctx.params["steps"], "total_steps": ctx.params["steps"]}

    def report_progress(percent: int, stage: str, completed_steps: Optional[int]) -> None:
        nonlocal last_reported, last_stage, timing
        ctx.check_cancelled()
        now = time.monotonic()
        estimate = {"status": "mock" if simulator.mode == "mock" else "preparing", "estimated_finish_at": None}
        stage_total = {"NVT 평형화": plan["nvt_steps"], "NPT 평형화": plan["npt_steps"]}.get(stage, plan["steps"])
        offset = {"NVT 평형화": 0, "NPT 평형화": plan["nvt_steps"]}.get(stage, plan["nvt_steps"] + plan["npt_steps"])
        if stage != last_stage:
            timing = MdTiming()
        if simulator.mode == "real" and completed_steps is not None:
            estimate = timing.observe(offset + completed_steps, plan["total_steps"]) if stage in ("NVT 평형화", "NPT 평형화", "분자동역학(MD) 계산") and completed_steps < stage_total else {"status": "postprocessing", "estimated_finish_at": None}
        # 취소 확인은 매 구간 수행하되 같은 단계의 DB·로그 기록은 초당 한 번으로 제한한다.
        if stage == last_stage and now - last_reported < 1 and percent < 100:
            return
        last_reported, last_stage = now, stage
        message = stage if completed_steps is None else f"{stage} · {completed_steps:,}/{stage_total:,} 스텝"
        ctx.progress(15 + int(percent * 0.7), message)
        ctx.set_result(md_progress={
            "stage": stage, "completed_steps": completed_steps, "total_steps": stage_total,
            "simulated_ns": completed_steps * timestep_fs / 1_000_000 if completed_steps is not None else None,
            "duration_ns": stage_total * timestep_fs / 1_000_000, "updated_at": utcnow().isoformat() + "Z",
            "all_stage_steps": plan["total_steps"],
            "mode": simulator.mode, "estimate": estimate,
        })

    try:
        result = await ctx.run_blocking(
            simulator.simulate, input_path, directory, steps=ctx.params["steps"], timestep_fs=timestep_fs,
            protocol=protocol,
            temperature_k=ctx.params["temperature_k"], log_callback=ctx.log,
            progress_callback=report_progress, cancel_callback=ctx.check_cancelled,
            compute_platform=ctx.params.get("compute_platform", "auto"),
            execution_callback=lambda execution: ctx.set_result(md_execution=execution),
        )
        summary = read_json(result.summary_path.read_bytes())
        summary.update({key: ctx.params[key] for key in ("structure_source", "structure_id", "pdb_sha256", "num_residues", "chain_id")})
        serialized = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
        validated = validate_summary(serialized.encode(), ctx.params, external=False)
        validate_log(result.log_csv_path.read_bytes(), validated)
        result.summary_path.write_text(serialized + "\n", encoding="utf-8")
    except JobCancelled:
        _remove_failed_output(directory)
        raise
    except Exception as exc:
        raise JobError("MD_FAILED", f"MD 실행 또는 결과 검증 실패: {exc}") from exc
    try:
        ctx.progress(90, "MD 산출물 등록")
        with SessionLocal() as db:
            run = db.query(AnalysisRun).filter_by(id=ctx.run_id).with_for_update().one()
            db.query(Structure).filter_by(id=ctx.params["structure_id"], run_id=ctx.run_id).with_for_update().one_or_none()
            db.query(Artifact).filter_by(id=ctx.params["input_artifact_id"]).with_for_update().one_or_none()
            try:
                current_source = resolve_structure(db, run, ctx.params["structure_source"])
            except ValueError as exc:
                raise JobError("MD_INPUT_INVALID", str(exc)) from exc
            if any(current_source[key] != ctx.params[key] for key in
                   ("input_artifact_id", "structure_id", "pdb_sha256", "residue_coordinates")):
                raise JobError("MD_INPUT_INVALID", "계산 중 MD 입력 구조가 변경되었습니다. 현재 구조로 다시 실행하세요.")
            job = ctx.lock_active(db)
            previous_result = dict(job.result_json or {})
            result_json = _register_result(db, job, directory, validated, has_log=True)
            job.result_json = {**previous_result, **result_json}
            update_run_params(db, run, latest_md_job=ctx.job_id)
            # 완료와 취소가 경합해도 취소된 결과가 최신 포인터를 덮어쓰지 않게 함께 확정한다.
            ctx.complete(db, result_json, "MD 계산 및 잔기별 RMSF 저장 완료.")
    except JobCancelled:
        _remove_failed_output(directory)
        raise


@router.get("/runs/{run_id}/md-result")
def get_md_result(run_id: int, db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    try:
        return md_result(db, run)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/runs/{run_id}/md-runtime")
def get_md_runtime(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    return inspect_md_workers()


@router.get("/runs/{run_id}/md-protocol")
def get_md_protocol(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    return {"fields": PROTOCOL_FIELDS, "defaults": PROTOCOL_DEFAULTS, "max_frames": MAX_MD_FRAMES}


@router.get("/runs/{run_id}/external-md")
def external_md_info(run_id: int, db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    sources = list_structure_sources(db, run)
    jobs = db.query(Job).filter_by(run_id=run_id, job_type="EXTERNAL_MD_EXPORT", status="SUCCEEDED").order_by(Job.queued_at.desc()).limit(20).all()
    exports = [{key: value for key, value in (job.result_json or {}).items() if key != "residue_coordinates"} for job in jobs]
    return {"available": any(source["available"] for source in sources), "sources": sources,
            "default_source": next((source["id"] for source in sources if source["available"]), None),
            "exports": exports, "latest_export": exports[0] if exports else None}


@router.post("/runs/{run_id}/external-md/export", dependencies=[Depends(_validate_json_body)])
def export_md_input(
    run_id: int, req: MdSimulationRequest = Body(default_factory=MdSimulationRequest), db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    source = _source(db, run, req.structure_source)
    job_id = "MD-EXPORT-" + uuid.uuid4().hex
    now = utcnow()
    manifest = {"format": "kavad-external-md-v1", "exchange_id": job_id, "run_id": run_id,
                **{key: value for key, value in source.items() if key != "pdb_bytes"},
                "created_at": now.isoformat() + "Z",
                "recommended_parameters": {"duration_ns": req.duration_ns, "temperature_k": req.temperature_k,
                                           "timestep_fs": req.protocol["timestep_fs"], "report_interval": req.protocol["report_interval"],
                                           "protocol": req.protocol, "compute_platform": req.compute_platform}}
    directory = job_artifact_dir(run_id, job_id)
    try:
        path = directory / "openmm-md-package.zip"
        write_package(path, source["pdb_bytes"], manifest)
        job = Job(id=job_id, run_id=run_id, job_type="EXTERNAL_MD_EXPORT", status="SUCCEEDED", progress=100,
                  queued_at=now, started_at=now, ended_at=now, params_json=req.model_dump(), result_json={})
        db.add(job)
        db.flush()
        artifact = register_artifact(db, job_id, "EXTERNAL_MD_PACKAGE_ZIP", path, mime_type="application/zip")
        job.result_json = {**manifest, "artifact_id": artifact.id}
        db.commit()
        return job.result_json
    except Exception:
        db.rollback()
        _remove_failed_output(directory)
        raise


@router.post("/runs/{run_id}/external-md/import")
def import_md_result(
    run_id: int, exchange_id: str = Form(..., max_length=50), summary_file: UploadFile = File(...),
    log_file: Optional[UploadFile] = File(None), db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    db.refresh(run, with_for_update=True)
    exchange = db.get(Job, exchange_id)
    if exchange is None or exchange.run_id != run_id or exchange.job_type != "EXTERNAL_MD_EXPORT" or exchange.status != "SUCCEEDED":
        raise HTTPException(422, "이 분석에서 생성한 MD 내보내기 기록을 선택해주세요.")
    try:
        if not (summary_file.filename or "").lower().endswith(".json") or (log_file and not (log_file.filename or "").lower().endswith(".csv")):
            raise ValueError("MD 요약 JSON과 선택적 상태 로그 CSV를 선택해주세요.")
        manifest = export_manifest(db, run_id, exchange)
        summary_bytes = summary_file.file.read(MAX_FILE_BYTES + 1)
        log_bytes = log_file.file.read(MAX_FILE_BYTES + 1) if log_file else None
        summary = validate_summary(summary_bytes, manifest)
        if log_bytes is not None:
            validate_log(log_bytes, summary)
            summary["log_csv_path"] = "md_state_log.csv"
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    # 파일별 해시와 선택적 로그 유무를 분리하여 동일 업로드를 식별한다.
    digest = hashlib.sha256(json.dumps([exchange_id, hashlib.sha256(summary_bytes).hexdigest(),
                                      hashlib.sha256(log_bytes).hexdigest() if log_bytes is not None else None]).encode()).hexdigest()
    job_id = "MD-IMPORT-" + digest[:32]
    previous = db.get(Job, job_id)
    if previous:
        if previous.run_id != run_id or previous.job_type != "EXTERNAL_MD_IMPORT" or previous.status != "SUCCEEDED":
            raise HTTPException(409, "기존 MD 가져오기 기록을 확인할 수 없습니다.")
        return {"job_id": previous.id, "already_imported": True, **previous.result_json}
    _no_active_job(db, run_id)
    directory = job_artifact_dir(run_id, job_id)
    try:
        (directory / "md_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if log_bytes is not None:
            (directory / "md_state_log.csv").write_bytes(log_bytes)
        now = utcnow()
        job = Job(id=job_id, run_id=run_id, job_type="EXTERNAL_MD_IMPORT", status="SUCCEEDED", progress=100,
                  queued_at=now, started_at=now, ended_at=now,
                  params_json={"exchange_id": exchange_id, "pdb_sha256": manifest["pdb_sha256"],
                               "summary_sha256": hashlib.sha256(summary_bytes).hexdigest(),
                               "log_sha256": hashlib.sha256(log_bytes).hexdigest() if log_bytes is not None else None}, result_json={})
        db.add(job)
        db.flush()
        metrics = _register_result(db, job, directory, summary, has_log=log_bytes is not None)
        update_run_params(db, run, latest_md_job=job.id)
        db.commit()
        return {"job_id": job_id, "already_imported": False, **metrics}
    except Exception:
        db.rollback()
        _remove_failed_output(directory)
        raise
