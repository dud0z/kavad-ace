import json
import math
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from adapters.discotope_parser import parse_discotope_csv
from adapters.discotope_predictor import get_discotope_predictor, validate_discotope_threshold
from adapters.md_simulator import _read_ca_residues
from adapters.mhc_predictor import check_sequence_budget, get_mhc_predictor, validate_mhc_workload
from adapters.structure_predictor import get_structure_predictor
from config import settings
from database import SessionLocal, get_db
from job_engine import JobCancelled, JobContext, JobError, job_engine
from models import AnalysisRun, Artifact, EpitopePrediction, Job, ResultBatch, Structure, UploadFile as UploadFileModel, utcnow
from services.external_md_io import artifact_path, inspect_pdb, resolve_structure
from services.result_batches import current_predictions, new_batch
from services.result_projection import is_placeholder, prediction_index
from services.md_results import md_result
from schemas import (
    BCellPredictRequest, DiscoTopeCommitRequest, DiscoTopeUploadReport, IntegratedEpitopeRow,
    JobAccepted, PredictedStructureResponse, StructurePredictRequest, TCellPredictRequest,
)
from services.runs import clear_latest_md_for_source, get_run_or_404, update_run_params
from storage import is_within, job_artifact_dir, register_artifact, sanitize_filename, sha256_file

router = APIRouter(prefix="", tags=["Step 3 & 4: Prediction & Epitope Pipeline"])


def _accepted(job: Job) -> JobAccepted:
    return JobAccepted(job_id=job.id, status=job.status, run_id=job.run_id, job_type=job.job_type)


def _normalized_target(sequence: str) -> str:
    """프로파일·직접 입력 등 모든 원본을 복사하기 전에 같은 예산을 확인한다."""
    try:
        check_sequence_budget(sequence)
    except JobError as exc:
        raise HTTPException(status_code=422, detail=f"[{exc.code}] {exc.message}") from exc
    return sequence.strip().upper()


def _resolve_sequence(db: Session, run: AnalysisRun, source: str, custom_seq: Optional[str]) -> tuple[str, str]:
    """분석 대상 서열 확인 (서열 문자열, 설명 레이블 반환)."""
    if source == "custom":
        sequence = _normalized_target(custom_seq or "")
        if len(sequence) < 10:
            raise HTTPException(status_code=422, detail="직접 입력 서열이 너무 짧거나 비어 있습니다.")
        return sequence, "사용자 직접 입력"

    snap = run.profile_snapshot_json or {}
    cvv_config = snap.get("cvv_config") or {}

    if source == "profile_cvv":
        seq = cvv_config.get("sequence")
        if not seq:
            raise HTTPException(status_code=422, detail="프로파일에 등록된 기준(CVV) 서열이 없습니다.")
        return _normalized_target(seq), f"프로파일 CVV ({cvv_config.get('accession', 'Reference')})"

    if source == "representative_chain":
        rep = db.query(Structure).filter(Structure.run_id == run.id, Structure.is_representative.is_(True)).first()
        if rep and rep.artifact_path and Path(rep.artifact_path).exists():
            # 추출된 체인의 서열 확인
            from Bio.PDB import PDBParser, Polypeptide
            try:
                parser = PDBParser(QUIET=True)
                struct = parser.get_structure("rep", rep.artifact_path)
                ppb = Polypeptide.PPBuilder()
                pps = ppb.build_peptides(struct)
                if pps:
                    seq = "".join(str(p.get_sequence()) for p in pps)
                    return _normalized_target(seq), f"대표구조 {rep.pdb_id} 체인 {rep.chain_id}"
            except HTTPException:
                # 예산 초과를 다른 입력으로 조용히 대체하지 않는다.
                raise
            except Exception:
                pass
        # 체인 추출이 안 된 경우 CVV로 대체
        seq = cvv_config.get("sequence")
        if seq:
            return _normalized_target(seq), f"기준 CVV 대체 ({cvv_config.get('accession', 'Reference')})"
        raise HTTPException(status_code=422, detail="대표구조 체인 및 기준 서열을 찾을 수 없습니다.")

    # consensus
    latest_align_job_id = (run.parameters_json or {}).get("latest_alignment_job")
    if latest_align_job_id:
        job = db.get(Job, latest_align_job_id)
        if job and job.result_json and job.result_json.get("consensus"):
            return _normalized_target(job.result_json["consensus"]).replace("-", ""), "MSA 합의(Consensus) 서열"

    # fallback to CVV
    seq = cvv_config.get("sequence")
    if seq:
        return _normalized_target(seq), f"프로파일 CVV ({cvv_config.get('accession', 'Reference')})"
    raise HTTPException(status_code=422, detail="유효한 대상 서열을 찾을 수 없습니다.")


# ============================================================
# Step 3: 구조 예측 (ColabFold)
# ============================================================

def _plddt_coordinates(pdb_path: Path, scores: list) -> list[dict]:
    """PDB와 점수가 1:1로 대응할 때만 원본 잔기 식별자를 결합한다."""
    try:
        residues = _read_ca_residues(pdb_path)
        if len(residues) != len(scores):
            return []
        values = [float(score) for score in scores]
        if not all(math.isfinite(value) for value in values):
            return []
        return [{**residue, "plddt": value} for residue, value in zip(residues, values)]
    except (OSError, ValueError, TypeError, OverflowError):
        return []


@job_engine.register("STRUCTURE_PREDICT")
async def _structure_predict_job(ctx: JobContext) -> None:
    run_id = ctx.run_id
    seq = ctx.params["sequence"]
    label = ctx.params.get("sequence_label", "target")
    num_models = int(ctx.params.get("num_models", 3))
    num_recycles = int(ctx.params.get("num_recycles", 3))

    ctx.progress(10, f"구조 예측 준비: 대상 서열 {len(seq)} aa ({label})")
    out_dir = job_artifact_dir(run_id, ctx.job_id)
    try:
        predictor = get_structure_predictor()
    except RuntimeError as exc:
        raise JobError("PREDICT_TOOL_UNAVAILABLE", str(exc))

    ctx.progress(25, f"ColabFold 예측 실행 중 (모드: {predictor.mode}, 모델 {num_models}개)...")

    def _do_predict():
        return predictor.predict(
            sequence=seq,
            job_name=f"run_{run_id}_job_{ctx.job_id}",
            out_dir=out_dir,
            num_models=num_models,
            num_recycles=num_recycles,
            log_callback=ctx.log,
        )

    try:
        pred_result = await ctx.run_blocking(_do_predict)
    except JobCancelled:
        raise
    except Exception as exc:
        raise JobError("PREDICT_FAILED", f"구조 예측 실패: {exc}")

    coordinates = _plddt_coordinates(pred_result.pdb_path, pred_result.plddt_list)
    if coordinates:
        # 체크섬 등록 전에 저장한다. 조회 시에는 기존 산출물을 수정하지 않는다.
        scores_data = json.loads(pred_result.scores_path.read_text(encoding="utf-8"))
        scores_data["plddt_coordinates"] = coordinates
        pred_result.scores_path.write_text(
            json.dumps(scores_data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
        )

    ctx.progress(80, "산출물 검증 및 pLDDT 점수 파싱 완료.")

    sess = SessionLocal()
    try:
        r = sess.query(AnalysisRun).filter_by(id=run_id).with_for_update().one_or_none()
        if r is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        ctx.lock_active(sess)
        # Artifact 등록
        pdb_art = register_artifact(sess, ctx.job_id, "PREDICTED_STRUCTURE_PDB", pred_result.pdb_path, mime_type="chemical/x-pdb")
        scores_art = register_artifact(sess, ctx.job_id, "PREDICTED_SCORES_JSON", pred_result.scores_path, mime_type="application/json")

        # Structure 테이블에 COLABFOLD 레코드 등록
        struct = Structure(
            run_id=run_id,
            source="COLABFOLD",
            pdb_id=f"PRED-{run_id}",
            title=f"ColabFold predicted structure ({label})",
            chain_id="A",
            is_representative=False,
            artifact_path=str(pred_result.pdb_path),
            artifact_id=pdb_art.id,
            file_format="pdb",
            is_mock=pred_result.mode == "mock",
            metadata_json={
                "mean_plddt": pred_result.mean_plddt,
                "num_residues": len(pred_result.plddt_list),
                "ptm": pred_result.ptm,
                "max_pae": pred_result.max_pae,
                "job_id": ctx.job_id,
            },
        )
        sess.add(struct)
        sess.flush()

        clear_latest_md_for_source(sess, r, "predicted")
        update_run_params(sess, r, latest_prediction_job=ctx.job_id, predicted_structure_id=struct.id)
        if r.status in ("INITIALIZED", "STEP1_COMPLETED", "STEP2_COMPLETED"):
            r.status = "STEP3_COMPLETED"
        ctx.complete(sess, {
            "structure_id": struct.id, "mean_plddt": pred_result.mean_plddt,
            "num_residues": len(pred_result.plddt_list), "ptm": pred_result.ptm, "max_pae": pred_result.max_pae,
            "pdb_artifact_id": pdb_art.id, "scores_artifact_id": scores_art.id,
        }, f"구조 예측 완료 (평균 pLDDT: {pred_result.mean_plddt:.1f}).")
    finally:
        sess.close()


@router.post("/runs/{run_id}/structure-predict", response_model=JobAccepted)
def trigger_structure_prediction(
    run_id: int,
    req: StructurePredictRequest = StructurePredictRequest(),
    db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    seq, label = _resolve_sequence(db, run, req.sequence_source, req.custom_sequence)

    params = {
        "sequence": seq,
        "sequence_label": label,
        "source": req.sequence_source,
        "num_models": req.num_models,
        "num_recycles": req.num_recycles,
    }
    return _accepted(job_engine.enqueue(db, run_id, "STRUCTURE_PREDICT", params))


@router.get("/runs/{run_id}/predicted-structure", response_model=Optional[PredictedStructureResponse])
def get_predicted_structure(run_id: int, db: Session = Depends(get_db)) -> Optional[PredictedStructureResponse]:
    run = get_run_or_404(db, run_id)
    pred_job_id = (run.parameters_json or {}).get("latest_prediction_job")
    if not pred_job_id:
        # DB에서 최신 COLABFOLD 구조 조회
        struct = db.query(Structure).filter(Structure.run_id == run_id, Structure.source == "COLABFOLD").order_by(Structure.id.desc()).first()
        if not struct:
            return None
        meta = struct.metadata_json or {}
        return PredictedStructureResponse(
            structure_id=struct.id,
            is_mock=bool(struct.is_mock),
            mean_plddt=meta.get("mean_plddt", 0.0),
            ptm=meta.get("ptm"),
            max_pae=meta.get("max_pae"),
            prediction_method=meta.get("prediction_method"),
            source_url=meta.get("source_url"),
            num_residues=meta.get("num_residues", 0),
            plddt_scores=[],
            pdb_artifact_id=struct.artifact_id,
            created_at=struct.created_at.isoformat() + "Z",
        )

    job = db.get(Job, pred_job_id)
    if not job or job.run_id != run_id or job.status != "SUCCEEDED" or not job.result_json:
        return None

    res = job.result_json
    struct_id = res.get("structure_id")
    plddt_scores = []
    plddt_coordinates: List[Any] = []
    scores_art_id = res.get("scores_artifact_id")
    if scores_art_id:
        art = db.get(Artifact, scores_art_id)
        if art and art.job_id == job.id and Path(art.path).exists():
            try:
                data = json.loads(Path(art.path).read_text(encoding="utf-8"))
                plddt_scores = data.get("plddt", [])
                plddt_coordinates = data.get("plddt_coordinates") or []
            except Exception:
                pass

    pred_struct = db.get(Structure, struct_id) if struct_id else None
    if pred_struct and pred_struct.run_id != run_id:
        pred_struct = None
    if not plddt_coordinates and plddt_scores:
        pdb_art_id = res.get("pdb_artifact_id") or (pred_struct.artifact_id if pred_struct else None)
        pdb_art = db.get(Artifact, pdb_art_id) if pdb_art_id else None
        pdb_path = pdb_art.path if pdb_art and pdb_art.job_id == job.id else None
        if not pdb_path and pred_struct:
            pdb_path = pred_struct.artifact_path
        if pdb_path:
            plddt_coordinates = _plddt_coordinates(Path(pdb_path), plddt_scores)
    return PredictedStructureResponse(
        structure_id=struct_id,
        is_mock=bool(pred_struct.is_mock) if pred_struct else False,
        mean_plddt=res.get("mean_plddt", 0.0),
        ptm=res.get("ptm"),
        max_pae=res.get("max_pae"),
        prediction_method=res.get("prediction_method"),
        source_url=res.get("source_url"),
        num_residues=res.get("num_residues", len(plddt_scores)),
        plddt_scores=plddt_scores,
        plddt_coordinates=plddt_coordinates,
        pdb_artifact_id=res.get("pdb_artifact_id"),
        scores_artifact_id=scores_art_id,
        created_at=job.ended_at.isoformat() + "Z" if job.ended_at else None,
    )


# ============================================================
# Step 4: 에피토프 분석 (DiscoTope & T-cell MHC)
# ============================================================

@router.post("/runs/{run_id}/uploads/discotope", response_model=DiscoTopeUploadReport)
async def upload_discotope_results(
    run_id: int,
    file: UploadFile = File(...),
    # 호출자(UI)가 항상 명시적으로 보낸다. 적정 컷오프는 DiscoTope 출력 종류와
    # 분석 목적에 따라 달라지는 연구자 판단 사항이므로 여기서 권고값을 정하지 않는다.
    threshold: float = Form(0.25),
    db: Session = Depends(get_db),
):
    get_run_or_404(db, run_id)
    filename = file.filename or ""
    if not filename or len(filename) > 255 or any(ord(c) < 32 for c in filename) or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=422, detail="경로와 제어문자가 없는 파일명을 사용하세요 (최대 255자).")
    safe_name = sanitize_filename(filename)
    if Path(safe_name).suffix.lower() != ".csv":
        raise HTTPException(status_code=415, detail="DiscoTope 업로드는 CSV 파일만 허용합니다.")
    if not math.isfinite(threshold):
        raise HTTPException(status_code=422, detail="임계값은 유한한 숫자여야 합니다.")
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    content = bytearray()
    while chunk := await file.read(1024 * 1024):
        content.extend(chunk)
        if len(content) > limit:
            raise HTTPException(status_code=413, detail=f"업로드 제한({settings.MAX_UPLOAD_MB} MB)을 초과했습니다.")

    try:
        records, summary = parse_discotope_csv(bytes(content), safe_name, threshold=threshold)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"DiscoTope 파일 파싱 실패: {exc}")

    # 파일 staging 저장
    staged = settings.UPLOAD_STAGING_DIR / f"{uuid.uuid4().hex}_{safe_name}"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(content)

    upload = UploadFileModel(
        run_id=run_id,
        type="DISCOTOPE",
        original_name=safe_name,
        saved_path=str(staged),
        sha256=sha256_file(staged),
        size_bytes=len(content),
        restricted=False,
        validation_status="VALIDATED",
        total_rows=len(records),
        valid_rows=len(records),
        validation_report_json=summary,
    )
    try:
        db.add(upload)
        db.flush()
        existing = current_predictions(db, run_id, "B_CELL").count()
        report = _discotope_report(upload, records, existing)
        db.commit()
    except Exception:
        db.rollback()
        staged.unlink(missing_ok=True)
        raise
    return report


def _discotope_report(upload: UploadFileModel, records: list, existing: int) -> DiscoTopeUploadReport:
    summary = upload.validation_report_json
    return DiscoTopeUploadReport(
        upload_id=upload.id, filename=upload.original_name,
        validation_status=upload.validation_status, sha256=upload.sha256, size_bytes=upload.size_bytes or 0,
        existing_residues=existing, total_residues=summary["total_residues"],
        predicted_epitopes=summary["predicted_epitopes"], chains=summary["chains"],
        threshold=summary["threshold"], preview_items=records[:20],
    )


@router.post("/runs/{run_id}/uploads/discotope/{upload_id}/commit", response_model=DiscoTopeUploadReport)
def commit_discotope_results(
    run_id: int, upload_id: int, req: DiscoTopeCommitRequest = DiscoTopeCommitRequest(),
    db: Session = Depends(get_db),
):
    # 같은 회차의 동시 확정도 직렬화하여 미리보기만으로 기존 결과를 바꾸지 않는다.
    run = db.query(AnalysisRun).filter(AnalysisRun.id == run_id).with_for_update().first()
    if not run:
        raise HTTPException(status_code=404, detail="분석 회차를 찾을 수 없습니다.")
    upload = db.query(UploadFileModel).filter(
        UploadFileModel.id == upload_id, UploadFileModel.run_id == run_id,
        UploadFileModel.type == "DISCOTOPE",
    ).with_for_update().first()
    if not upload:
        raise HTTPException(status_code=404, detail="이 회차의 DiscoTope 업로드를 찾을 수 없습니다.")
    if upload.validation_status == "COMMITTED":
        raise HTTPException(status_code=409, detail="이미 확정된 업로드입니다. 중복 적재하지 않았습니다.")
    if upload.validation_status != "VALIDATED":
        raise HTTPException(status_code=409, detail="검증된 업로드만 확정할 수 있습니다.")
    staged = Path(upload.saved_path)
    if not is_within(staged, settings.UPLOAD_STAGING_DIR) or not staged.is_file() or sha256_file(staged) != upload.sha256:
        raise HTTPException(status_code=409, detail="검증 후 원본 파일이 변경되었거나 없습니다. 다시 업로드하세요.")
    threshold = upload.validation_report_json["threshold"]
    try:
        records, _ = parse_discotope_csv(staged.read_bytes(), upload.original_name, threshold=threshold)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"파일 재검증 실패: {exc}")
    existing = current_predictions(db, run_id, "B_CELL").count()
    if existing and not req.replace_existing:
        raise HTTPException(status_code=409, detail="기존 B-cell 결과가 있습니다. 교체 여부를 명시적으로 확인하세요.")
    committed_dir = settings.UPLOAD_COMMITTED_DIR / f"run_{run_id}"
    committed_dir.mkdir(parents=True, exist_ok=True)
    final_path = committed_dir / f"{upload.id}_{upload.original_name}"
    # DB 확정이 실패해도 staging 원본은 남긴다. 성공한 원본과 체크섬은 계속 보존한다.
    shutil.copyfile(staged, final_path)

    try:
        return _commit_discotope_rows(db, run, upload, records, existing, final_path)
    except Exception:
        db.rollback()
        final_path.unlink(missing_ok=True)
        raise


def _commit_discotope_rows(db: Session, run: AnalysisRun, upload: UploadFileModel,
                           records: list, existing: int, final_path: Path) -> DiscoTopeUploadReport:
    threshold = upload.validation_report_json["threshold"]
    batch = new_batch(db, run.id, "B_CELL", upload_id=upload.id,
                      provenance_json={"sha256": upload.sha256, "threshold": threshold})

    for r in records:
        pred = EpitopePrediction(
            run_id=run.id,
            batch_id=batch.id,
            epitope_type="B_CELL",
            method="DiscoTope-3.0",
            residue_number=r["residue_number"],
            residue_code_1=r["residue_code_1"],
            score=r["score"],
            is_epitope=r["is_epitope"],
            metadata_json={
                "chain": r["chain"],
                "insertion_code": r.get("insertion_code", ""),
                "rsa": r["rsa"],
                "plddt": r["plddt"],
                "threshold": threshold,
                "upload_id": upload.id,
                "sha256": upload.sha256,
            },
        )
        db.add(pred)

    if run.status in ("INITIALIZED", "STEP1_COMPLETED", "STEP2_COMPLETED", "STEP3_COMPLETED"):
        run.status = "STEP4_COMPLETED"

    upload.saved_path = str(final_path)
    upload.validation_status = "COMMITTED"
    upload.committed_at = utcnow()
    report = _discotope_report(upload, records, existing)
    db.commit()
    return report


def _resolve_bcell_structure(db: Session, run: AnalysisRun, source: str) -> Dict[str, Any]:
    """B-cell 예측에 사용할 3D 구조(예측 구조 또는 대표구조)를 확인한다."""
    struc_type = "alphafold" if source == "predicted" else "solved"
    try:
        resolved = resolve_structure(db, run, source)
        return {
            **{k: v for k, v in resolved.items() if k != "pdb_bytes"},
            "struc_type": struc_type,
            "pdb_bytes": resolved["pdb_bytes"],
        }
    except ValueError as first_err:
        # 체인 추출 산출물 없이 구조 파일 경로만 연결된 대표구조·테스트 픽스처 지원
        if source == "predicted":
            structure = (
                db.query(Structure)
                .filter(Structure.run_id == run.id, Structure.source.in_(("COLABFOLD", "EXTERNAL_PUBLIC")))
                .order_by(Structure.id.desc())
                .first()
            )
        elif source == "representative":
            structure = db.query(Structure).filter_by(run_id=run.id, is_representative=True).first()
        else:
            structure = None
        if (
            structure is not None
            and structure.artifact_path
            and (structure.file_format or "pdb") == "pdb"
            and Path(structure.artifact_path).is_file()
        ):
            try:
                content = Path(structure.artifact_path).read_bytes()
                inspected = inspect_pdb(content)
                return {
                    **inspected,
                    "structure_source": source,
                    "structure_id": structure.id,
                    "input_artifact_id": structure.artifact_id,
                    "pdb_path": str(Path(structure.artifact_path)),
                    "struc_type": struc_type,
                    "pdb_bytes": content,
                }
            except ValueError:
                pass
        raise ValueError(str(first_err)) from None


@job_engine.register("BCELL_PREDICT")
async def _bcell_predict_job(ctx: JobContext) -> None:
    run_id = ctx.run_id
    structure_source = str(ctx.params.get("structure_source", "predicted"))
    struc_type = str(ctx.params.get("struc_type") or ("alphafold" if structure_source == "predicted" else "solved"))
    threshold = validate_discotope_threshold(ctx.params.get("threshold", 0.90))
    structure_id = ctx.params.get("structure_id")

    ctx.progress(10, f"B-cell 구조 에피토프 예측 준비 (구조 유형: {struc_type}, 임계값: {threshold:.2f})")
    try:
        with SessionLocal() as db:
            if ctx.params.get("input_artifact_id"):
                art = db.get(Artifact, ctx.params["input_artifact_id"])
                pdb_bytes = artifact_path(db, run_id, art).read_bytes()
            elif ctx.params.get("pdb_path") and Path(ctx.params["pdb_path"]).is_file():
                pdb_bytes = Path(ctx.params["pdb_path"]).read_bytes()
            else:
                run_obj = db.get(AnalysisRun, run_id)
                if run_obj is None:
                    raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
                resolved = _resolve_bcell_structure(db, run_obj, structure_source)
                pdb_bytes = resolved["pdb_bytes"]
        inspected = inspect_pdb(pdb_bytes)
        if ctx.params.get("pdb_sha256") and inspected["pdb_sha256"] != ctx.params["pdb_sha256"]:
            raise ValueError("큐에 등록된 이후 대상 3D 구조 파일이 변경되었습니다.")
    except JobError:
        raise
    except ValueError as exc:
        raise JobError("BCELL_INPUT_INVALID", str(exc)) from exc

    try:
        predictor = get_discotope_predictor()
    except RuntimeError as exc:
        raise JobError("BCELL_TOOL_UNAVAILABLE", str(exc)) from exc

    out_dir = job_artifact_dir(run_id, ctx.job_id)
    input_pdb = out_dir / "bcell_input.pdb"
    input_pdb.write_bytes(pdb_bytes)
    ctx.progress(25, f"DiscoTope-3.0 예측 실행 중 (모드: {predictor.mode})...")

    def _do_predict():
        return predictor.predict(
            pdb_path=input_pdb,
            struc_type=struc_type,
            out_dir=out_dir,
            threshold=threshold,
            log_callback=ctx.log,
        )

    try:
        pred_result = await ctx.run_blocking(_do_predict)
    except JobCancelled:
        raise
    except JobError:
        raise
    except Exception as exc:
        raise JobError("BCELL_PREDICT_FAILED", f"DiscoTope-3.0 예측 실패: {exc}") from exc
    finally:
        input_pdb.unlink(missing_ok=True)

    if pred_result.is_placeholder:
        ctx.log(
            "경고: 입력 구조 좌표에 대응하는 DiscoTope fixture가 없어 "
            "결정론적 자리표시자 값을 생성했습니다. 연구 결과로 사용하지 마세요."
        )

    ctx.progress(80, f"산출 CSV 검증 완료: 총 {pred_result.summary['total_residues']}개 잔기")

    sess = SessionLocal()
    try:
        r = sess.query(AnalysisRun).filter_by(id=run_id).with_for_update().one_or_none()
        if r is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        sess.query(ResultBatch).filter_by(run_id=run_id, epitope_type="B_CELL", is_current=True) \
            .order_by(ResultBatch.id).with_for_update().all()
        ctx.lock_active(sess)
        csv_art = register_artifact(
            sess, ctx.job_id, "BCELL_PREDICTION_CSV", pred_result.csv_path, mime_type="text/csv"
        )
        batch = new_batch(
            sess,
            run_id,
            "B_CELL",
            job_id=ctx.job_id,
            provenance_json={
                "structure_id": structure_id,
                "structure_source": structure_source,
                "struc_type": struc_type,
                "threshold": threshold,
                "csv_artifact_id": csv_art.id,
                "sha256": csv_art.sha256,
                "is_placeholder": pred_result.is_placeholder,
            },
        )
        for rec in pred_result.records:
            pred = EpitopePrediction(
                run_id=run_id,
                batch_id=batch.id,
                epitope_type="B_CELL",
                method="PLACEHOLDER(deterministic)" if pred_result.is_placeholder else "DiscoTope-3.0",
                residue_number=rec["residue_number"],
                residue_code_1=rec["residue_code_1"],
                score=rec["score"],
                is_epitope=rec["is_epitope"],
                metadata_json={
                    "chain": rec["chain"],
                    "insertion_code": rec.get("insertion_code", ""),
                    "rsa": rec["rsa"],
                    "plddt": rec["plddt"],
                    "threshold": threshold,
                    "job_id": ctx.job_id,
                    "structure_id": structure_id,
                    "structure_source": structure_source,
                    "sha256": csv_art.sha256,
                    "is_placeholder": pred_result.is_placeholder,
                },
            )
            sess.add(pred)

        if r.status in ("INITIALIZED", "STEP1_COMPLETED", "STEP2_COMPLETED", "STEP3_COMPLETED"):
            r.status = "STEP4_COMPLETED"
        ctx.complete(
            sess,
            {
                "total_residues": pred_result.summary["total_residues"],
                "predicted_epitopes": pred_result.summary["predicted_epitopes"],
                "chains": pred_result.summary["chains"],
                "threshold": threshold,
                "structure_id": structure_id,
                "structure_source": structure_source,
                "csv_artifact_id": csv_art.id,
                "is_placeholder": pred_result.is_placeholder,
            },
            f"B-cell 에피토프 예측 완료 (총 {pred_result.summary['total_residues']}개 잔기 중 양성 {pred_result.summary['predicted_epitopes']}개).",
        )
    finally:
        sess.close()


@router.post("/runs/{run_id}/bcell-predict", response_model=JobAccepted)
def trigger_bcell_prediction(
    run_id: int,
    req: BCellPredictRequest = BCellPredictRequest(),
    db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    try:
        threshold = validate_discotope_threshold(req.threshold)
    except JobError as exc:
        raise HTTPException(status_code=422, detail=f"[{exc.code}] {exc.message}") from exc
    try:
        source = _resolve_bcell_structure(db, run, req.structure_source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    params = {
        "structure_source": req.structure_source,
        "struc_type": source["struc_type"],
        "structure_id": source["structure_id"],
        "input_artifact_id": source.get("input_artifact_id"),
        "pdb_path": source.get("pdb_path"),
        "pdb_sha256": source["pdb_sha256"],
        "num_residues": source["num_residues"],
        "threshold": threshold,
    }
    return _accepted(job_engine.enqueue(db, run_id, "BCELL_PREDICT", params))


@job_engine.register("TCELL_PREDICT")
async def _tcell_predict_job(ctx: JobContext) -> None:
    run_id = ctx.run_id
    seq = ctx.params["sequence"]
    alleles = ctx.params.get("alleles", ["HLA-A*02:01"])
    peptide_length = int(ctx.params.get("peptide_length", 9))
    threshold_nm = float(ctx.params.get("threshold_nm", 500.0))

    # 재시도·이전 큐 메시지는 API 검사를 거치지 않으므로 워커에서도 확인한다.
    validate_mhc_workload(seq, alleles, peptide_length)
    ctx.progress(20, f"MHC class I 예측 시작: HLA {len(alleles)}종, 펩타이드 길이 {peptide_length}-mer")
    try:
        predictor = get_mhc_predictor()
    except RuntimeError as exc:
        raise JobError("MHC_TOOL_UNAVAILABLE", str(exc))

    def _do_predict():
        return predictor.predict(
            sequence=seq,
            alleles=alleles,
            peptide_length=peptide_length,
            threshold_nm=threshold_nm,
        )

    peptide_results = await ctx.run_blocking(_do_predict)
    # 녹화본이 요청을 덮지 못해 자리표시자가 섞였는지 확인 — 결과에 그대로 드러낸다
    is_placeholder = any(getattr(pb, "is_placeholder", False) for pb in peptide_results)
    if is_placeholder:
        ctx.log(
            "경고: 녹화된 MHC fixture가 이 요청(서열·allele·길이)을 덮지 못해 "
            "결정론적 자리표시자 값을 사용했습니다. 연구 결과로 사용하지 마세요."
        )
    ctx.progress(70, f"결합 예측 완료: 펩타이드 총 {len(peptide_results)}건 산출")

    # 잔기별 최소 친화도(가장 강한 결합)는 최종 DB 잠금 전에 집계한다.
    best_by_pos: Dict[int, Any] = {}
    for pb in peptide_results:
        # 펩타이드 내 모든 잔기 위치에 결합 정보 전파
        for offset in range(pb.length):
            res_pos = pb.pos + offset
            if res_pos <= len(seq):
                current = best_by_pos.get(res_pos)
                if not current or pb.affinity_nm < current["affinity_nm"]:
                    best_by_pos[res_pos] = {
                        "pos": res_pos,
                        "aa": seq[res_pos - 1],
                        "affinity_nm": pb.affinity_nm,
                        "percentile_rank": pb.percentile_rank,
                        "allele": pb.allele,
                        "peptide": pb.peptide,
                        "is_binder": pb.is_binder,
                    }

    sess = SessionLocal()
    try:
        r = sess.query(AnalysisRun).filter_by(id=run_id).with_for_update().one_or_none()
        if r is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        sess.query(ResultBatch).filter_by(run_id=run_id, epitope_type="T_CELL", is_current=True) \
            .order_by(ResultBatch.id).with_for_update().all()
        ctx.lock_active(sess)
        batch = new_batch(sess, run_id, "T_CELL", job_id=ctx.job_id,
                          provenance_json={"is_placeholder": is_placeholder})

        binders_count = 0
        for pos, item in sorted(best_by_pos.items()):
            pred = EpitopePrediction(
                run_id=run_id,
                batch_id=batch.id,
                epitope_type="T_CELL",
                # 자리표시자·녹화본(mock)을 실제 도구 실행 이름으로 기록하지 않는다
                method=(
                    "PLACEHOLDER(deterministic)"
                    if is_placeholder
                    else ("MHCFlurry(fixture)" if predictor.mode == "mock" else "MHCFlurry")
                ),
                residue_number=pos,
                residue_code_1=item["aa"],
                score=item["affinity_nm"],
                is_epitope=item["is_binder"],
                metadata_json={
                    "allele": item["allele"],
                    "peptide": item["peptide"],
                    "percentile_rank": item["percentile_rank"],
                    "is_placeholder": is_placeholder,
                },
            )
            sess.add(pred)
            if item["is_binder"]:
                binders_count += 1

        if r.status in ("INITIALIZED", "STEP1_COMPLETED", "STEP2_COMPLETED", "STEP3_COMPLETED"):
            r.status = "STEP4_COMPLETED"
        ctx.complete(sess, {
            "total_peptides": len(peptide_results), "binders_count": binders_count,
            "alleles": alleles, "is_placeholder": is_placeholder,
        }, f"T-cell 에피토프 분석 완료 (결합 양성 잔기 {binders_count}개).")
    finally:
        sess.close()


@router.post("/runs/{run_id}/tcell-predict", response_model=JobAccepted)
def trigger_tcell_prediction(
    run_id: int,
    req: TCellPredictRequest = TCellPredictRequest(),
    db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    seq, label = _resolve_sequence(db, run, req.sequence_source, req.custom_sequence)

    snap = run.profile_snapshot_json or {}
    alleles = req.alleles or (snap.get("hla") or {}).get("alleles") or ["HLA-A*02:01"]
    try:
        validate_mhc_workload(seq, alleles, req.peptide_length)
    except JobError as exc:
        raise HTTPException(status_code=422, detail=f"[{exc.code}] {exc.message}") from exc

    params = {
        "sequence": seq,
        "sequence_label": label,
        "alleles": alleles,
        "peptide_length": req.peptide_length,
        "threshold_nm": req.threshold_nm,
    }
    return _accepted(job_engine.enqueue(db, run_id, "TCELL_PREDICT", params))


@router.get("/runs/{run_id}/result-batches")
def list_result_batches(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    return db.query(ResultBatch).filter_by(run_id=run_id).order_by(ResultBatch.id.desc()).all()


@router.get("/runs/{run_id}/result-batches/{batch_id}/rows")
def get_result_batch_rows(run_id: int, batch_id: int, db: Session = Depends(get_db)):
    if db.query(ResultBatch).filter_by(id=batch_id, run_id=run_id).first() is None:
        raise HTTPException(404, "결과 이력을 찾을 수 없습니다.")
    return db.query(EpitopePrediction).filter_by(run_id=run_id, batch_id=batch_id).order_by(EpitopePrediction.id).all()


@router.get("/runs/{run_id}/epitopes", response_model=List[IntegratedEpitopeRow])
def get_integrated_epitopes(run_id: int, db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)

    bcells = current_predictions(db, run_id, "B_CELL").all()
    tcells = current_predictions(db, run_id, "T_CELL").all()

    try:
        simulation = md_result(db, run)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    rmsf_map = {(row["residue_number"], row["chain"], row["insertion_code"]): row["rmsf_angstrom"]
                for row in (simulation["rmsf_per_residue"] if simulation else [])}

    # Step 3 pLDDT 점수 조회 (있을 경우)
    plddt_map: Dict[tuple[int, str, str], float] = {}
    plddt_residues: Dict[tuple[int, str, str], str] = {}
    prediction = get_predicted_structure(run_id, db)
    if prediction:
        if prediction.plddt_coordinates:
            for coordinate in prediction.plddt_coordinates:
                key = (coordinate.residue_number, coordinate.chain, coordinate.insertion_code)
                plddt_map[key] = coordinate.plddt
                if coordinate.residue:
                    plddt_residues[key] = coordinate.residue
        else:
            plddt_map = {(idx + 1, "", ""): score for idx, score in enumerate(prediction.plddt_scores)}

    # 명시된 원본 체인·삽입 코드는 보존한다. 빈 T-cell 체인의 유일 대응은 별도 표시한다.
    bcell_by_pos = prediction_index(bcells)
    tcell_by_pos = prediction_index(tcells)
    coordinates = set(bcell_by_pos) | set(plddt_map) | set(rmsf_map)
    rmsf_residues = {(row["residue_number"], row["chain"], row["insertion_code"]): row["residue"]
                    for row in (simulation["rmsf_per_residue"] if simulation else [])}
    candidates_by_number: dict[int, list[tuple[int, str, str]]] = {}
    for candidate_coordinate in coordinates:
        if candidate_coordinate[1] and not candidate_coordinate[2]:
            candidates_by_number.setdefault(candidate_coordinate[0], []).append(candidate_coordinate)
    inferred = set()
    for key, prediction_row in list(tcell_by_pos.items()):
        pos, chain, insertion = key
        if chain or insertion or key in coordinates:
            continue
        candidates = candidates_by_number.get(pos, [])
        if len(candidates) != 1 or candidates[0] in tcell_by_pos:
            continue
        target = candidates[0]
        known_aa = {plddt_residues.get(target), rmsf_residues.get(target)}
        if target in bcell_by_pos:
            known_aa.add(bcell_by_pos[target].residue_code_1)
        known_aa.discard(None)
        known_aa -= {"", "-", "X"}
        if prediction_row.residue_code_1 not in ("", "-", "X") and any(
            aa != prediction_row.residue_code_1 for aa in known_aa
        ):
            continue
        tcell_by_pos[target] = tcell_by_pos.pop(key)
        inferred.add(target)

    # 실제 예측 결과가 있는 위치만 반환한다. 데이터가 없으면 빈 목록 →
    # UI가 "아직 분석 결과 없음"을 그대로 보여준다 (빈 자리표시자 행을 만들지 않는다)
    all_positions = sorted(set(bcell_by_pos) | set(tcell_by_pos) | set(plddt_map))

    rows = []
    for key in all_positions:
        pos, chain, insertion = key
        b = bcell_by_pos.get(key)
        t = tcell_by_pos.get(key)
        aa = (b.residue_code_1 if b else None) or (t.residue_code_1 if t else None) or plddt_residues.get(key) or "-"
        bcell_plddt = (b.metadata_json or {}).get("plddt") if b else None
        tmeta = (t.metadata_json or {}) if t else {}
        rank = tmeta.get("percentile_rank")
        if isinstance(rank, bool) or not isinstance(rank, (int, float)) or not math.isfinite(rank):
            rank = None
        rows.append(IntegratedEpitopeRow(
            pos=pos,
            chain_id=chain or None,
            insertion_code=insertion or None,
            residue=aa,
            bcell_score=b.score if b else None,
            is_bcell_epitope=bool(b and b.is_epitope and not is_placeholder(b)),
            rsa=(b.metadata_json or {}).get("rsa") if b else None,
            tcell_best_affinity=t.score if t else None,
            tcell_best_allele=(t.metadata_json or {}).get("allele") if t else None,
            tcell_peptide=tmeta.get("peptide"),
            tcell_percentile_rank=rank,
            tcell_chain_inferred=key in inferred,
            is_tcell_epitope=bool(t and t.is_epitope and not is_placeholder(t)),
            plddt=bcell_plddt if bcell_plddt is not None else plddt_map.get(key),
            rmsf=rmsf_map.get(key),
            tcell_is_placeholder=is_placeholder(t) if t else False,
        ))

    return rows
