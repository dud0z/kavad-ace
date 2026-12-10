"""외부 구조 파일(ColabFold) 내보내기·가져오기. 외부 도구를 서버에서 직접 실행하지 않는다."""
import hashlib
import json
import re
import shutil
import uuid
import zipfile
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from services.job_execution import active_job_clause

from database import get_db
from models import Job, ResultBatch, Structure, utcnow
from services.external_structure_io import (
    MAX_FILE_BYTES,
    list_export_sources,
    resolve_export_input,
    validate_result,
)
from services.runs import clear_latest_md_for_source, get_run_or_404, update_run_params
from storage import job_artifact_dir, register_artifact

router = APIRouter(tags=["외부 구조 파일 교환"])


class ExternalStructureExportRequest(BaseModel):
    sequence_source: Literal["profile_cvv", "representative_chain", "consensus", "custom"] = "profile_cvv"
    custom_sequence: Optional[str] = Field(default=None, max_length=10000)
    custom_label: Optional[str] = Field(default=None, max_length=120)


def _fasta_header_id(accession: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", accession or "query").strip("_")
    return cleaned or "query"


def _pdb_short_id(accession: str, run_id: int) -> str:
    if accession.startswith("PDB:"):
        parts = accession.split(":")
        if len(parts) >= 2 and parts[1]:
            return parts[1][:20]
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", accession)[:12]
    return cleaned or f"EXT-{run_id}"


@router.get("/runs/{run_id}/external-structure")
def exchange_info(run_id: int, db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    sources = list_export_sources(run, db=db)
    default_source = next((opt for opt in sources if opt["available"] and opt["id"] != "custom"), None)
    exports_jobs = (
        db.query(Job)
        .filter_by(run_id=run.id, job_type="EXTERNAL_STRUCTURE_EXPORT", status="SUCCEEDED")
        .order_by(Job.queued_at.desc())
        .limit(20)
        .all()
    )
    exports = [j.result_json for j in exports_jobs if j.result_json]
    latest_export = exports[0] if exports else None
    if default_source:
        return {
            "available": True,
            "label": default_source["label"],
            "accession": default_source["accession"],
            "sequence_sha256": default_source["sequence_sha256"],
            "num_residues": default_source["num_residues"],
            "default_source": default_source["id"],
            "sources": [
                {k: v for k, v in opt.items() if k != "sequence"}
                for opt in sources
            ],
            "latest_export": latest_export,
            "exports": exports,
        }
    return {
        "available": True,
        "label": "사용자 직접 입력 서열",
        "accession": f"CUSTOM:RUN{run.id}",
        "sequence_sha256": None,
        "num_residues": 0,
        "default_source": "custom",
        "sources": [
            {k: v for k, v in opt.items() if k != "sequence"}
            for opt in sources
        ],
        "latest_export": latest_export,
        "exports": exports,
    }


@router.post("/runs/{run_id}/external-structure/export")
def export_input(
    run_id: int,
    payload: ExternalStructureExportRequest = Body(default_factory=ExternalStructureExportRequest),
    db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    try:
        source = resolve_export_input(
            run,
            db=db,
            sequence_source=payload.sequence_source,
            custom_sequence=payload.custom_sequence,
            custom_label=payload.custom_label,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    job_id = "EXT-EXPORT-" + uuid.uuid4().hex
    directory = job_artifact_dir(run.id, job_id)
    manifest = {
        "format": "kavad-external-structure-v1",
        "exchange_id": job_id,
        "run_id": run.id,
        "sequence_source": source["sequence_source"],
        "label": source["label"],
        "accession": source["accession"],
        "source_url": source.get("source_url"),
        "sequence_sha256": source["sequence_sha256"],
        "num_residues": len(source["sequence"]),
        "created_at": utcnow().isoformat() + "Z",
    }
    path = directory / "colabfold-input.zip"
    try:
        header_id = _fasta_header_id(source["accession"])
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("query.fasta", f">{header_id} {source['label']}\n{source['sequence']}\n")
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            archive.writestr(
                "사용안내.txt",
                "ColabFold 외부 실행 입력 패키지\n"
                "공식 ColabFold 노트북 안내: https://github.com/sokrypton/ColabFold\n"
                f"선택한 입력: {source['label']} ({source['accession']}, {len(source['sequence'])} aa)\n"
                "query.fasta의 서열을 ColabFold 노트북의 query_sequence 또는 파일 입력에 넣어 실행하세요.\n"
                "실행 후 결과 ZIP을 압축 해제하여 같은 순위·같은 모델의 .pdb와 _scores.json 파일을 선택해 가져옵니다.\n"
                "manifest.json의 exchange_id로 내보낸 입력과 결과를 정확히 매칭합니다.\n"
                "서버로 비밀번호·Colab 인증값을 전달할 필요는 없습니다.\n",
            )
        job = Job(
            id=job_id,
            run_id=run.id,
            job_type="EXTERNAL_STRUCTURE_EXPORT",
            status="SUCCEEDED",
            progress=100,
            queued_at=utcnow(),
            started_at=utcnow(),
            ended_at=utcnow(),
            params_json={
                "sequence_source": source["sequence_source"],
                "label": source["label"],
                "sequence_sha256": source["sequence_sha256"],
                "accession": source["accession"],
                "num_residues": len(source["sequence"]),
            },
            result_json={},
        )
        db.add(job)
        db.flush()
        artifact = register_artifact(db, job_id, "EXTERNAL_STRUCTURE_INPUT", path, mime_type="application/zip")
        result = {**manifest, "artifact_id": artifact.id}
        job.result_json = result
        db.commit()
        return result
    except Exception:
        db.rollback()
        shutil.rmtree(directory, ignore_errors=True)
        raise

@router.post("/runs/{run_id}/external-structure/import")
def import_result(
    run_id: int,
    exchange_id: str = Form(..., max_length=64),
    pdb_file: UploadFile = File(...),
    scores_file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    run = get_run_or_404(db, run_id)
    # 같은 분석의 동시 가져오기·작업 생성과 충돌하지 않도록 분석 행을 잠근다.
    db.refresh(run, with_for_update=True)
    exchange = db.get(Job, exchange_id)
    if (
        exchange is None
        or exchange.run_id != run.id
        or exchange.job_type != "EXTERNAL_STRUCTURE_EXPORT"
        or exchange.status != "SUCCEEDED"
    ):
        raise HTTPException(422, "이 분석에서 생성한 입력 내보내기 기록을 선택해주세요.")
    if db.query(Job).filter(Job.run_id == run.id, active_job_clause()).first():
        raise HTTPException(409, "진행 중인 작업이 끝난 뒤 외부 결과를 가져와주세요.")
    export_meta = exchange.result_json or exchange.params_json or {}
    expected_sha256 = export_meta.get("sequence_sha256") or (exchange.params_json or {}).get("sequence_sha256")
    if not expected_sha256:
        raise HTTPException(422, "선택한 내보내기 기록에 서열 해시 정보가 없습니다.")
    export_accession = str(export_meta.get("accession") or (exchange.params_json or {}).get("accession") or f"EXT-{run.id}")
    export_label = str(export_meta.get("label") or (exchange.params_json or {}).get("label") or export_accession)
    export_source_url = export_meta.get("source_url")
    try:
        if not (pdb_file.filename or "").lower().endswith(".pdb") or not (scores_file.filename or "").lower().endswith(".json"):
            raise ValueError("구조 PDB와 점수 JSON 파일을 선택해주세요.")
        pdb_bytes = pdb_file.file.read(MAX_FILE_BYTES + 1)
        scores_bytes = scores_file.file.read(MAX_FILE_BYTES + 1)
        parsed = validate_result(pdb_bytes, scores_bytes, expected_sha256)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    digest = hashlib.sha256(exchange_id.encode() + pdb_bytes + scores_bytes).hexdigest()
    job_id = "EXT-IMPORT-" + digest[:32]
    previous = db.get(Job, job_id)
    if previous:
        return {"job_id": previous.id, "already_imported": True}
    directory = job_artifact_dir(run.id, job_id)
    try:
        (directory / "structure.pdb").write_bytes(pdb_bytes)
        (directory / "original_scores.json").write_bytes(scores_bytes)
        (directory / "scores.json").write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        job = Job(
            id=job_id,
            run_id=run.id,
            job_type="EXTERNAL_STRUCTURE_IMPORT",
            status="SUCCEEDED",
            progress=100,
            queued_at=utcnow(),
            started_at=utcnow(),
            ended_at=utcnow(),
            params_json={"exchange_id": exchange_id, "input_sha256": expected_sha256, "label": export_label},
            result_json={},
        )
        db.add(job)
        db.flush()
        pdb_art = register_artifact(db, job_id, "PREDICTED_STRUCTURE_PDB", directory / "structure.pdb", mime_type="chemical/x-pdb")
        raw_art = register_artifact(db, job_id, "ORIGINAL_PREDICTION_SCORES", directory / "original_scores.json", mime_type="application/json")
        scores_art = register_artifact(db, job_id, "PREDICTED_SCORES_JSON", directory / "scores.json", mime_type="application/json")
        metrics = {key: parsed[key] for key in ("ptm", "max_pae", "mean_plddt", "num_residues")}
        structure = Structure(
            run_id=run.id,
            source="EXTERNAL_PUBLIC",
            pdb_id=_pdb_short_id(export_accession, run.id),
            title=f"ColabFold 외부 결과 ({export_label})",
            chain_id=parsed["chain_id"],
            artifact_path=str(directory / "structure.pdb"),
            artifact_id=pdb_art.id,
            file_format="pdb",
            is_mock=False,
            metadata_json={
                **metrics,
                "prediction_method": "ColabFold · 외부 결과",
                "exchange_id": exchange_id,
                "source_label": export_label,
                "source_url": export_source_url,
            },
        )
        db.add(structure)
        db.flush()
        job.result_json = {
            **metrics,
            "structure_id": structure.id,
            "pdb_artifact_id": pdb_art.id,
            "scores_artifact_id": scores_art.id,
            "original_scores_artifact_id": raw_art.id,
            "prediction_method": "ColabFold · 외부 결과",
            "source_url": export_source_url,
            "exchange_id": exchange_id,
            "label": export_label,
        }
        # 이전 구조에 연결된 결과는 이력에 남기고 새 구조의 현재 결과로 혼합하지 않는다.
        db.query(ResultBatch).filter_by(run_id=run.id, is_current=True).update({ResultBatch.is_current: False})
        clear_latest_md_for_source(db, run, "predicted")
        update_run_params(db, run, latest_prediction_job=job_id, predicted_structure_id=structure.id)
        run.status = "STEP3_COMPLETED"
        db.commit()
        return {"job_id": job.id, "already_imported": False, **metrics}
    except Exception:
        db.rollback()
        shutil.rmtree(directory, ignore_errors=True)
        raise

