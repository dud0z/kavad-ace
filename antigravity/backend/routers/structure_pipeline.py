import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from adapters import alignment_engine
from adapters.rcsb_adapter import get_rcsb_adapter
from adapters.structure_tools import extract_chain, inspect_chains
from config import settings
from database import SessionLocal, get_db
from job_engine import JobContext, JobError, job_engine
from models import AnalysisRun, Approval, Artifact, Job, PathogenProfile, Structure
from schemas import (
    ApprovalResponse, JobAccepted, StructureApproveRequest, StructureResponse, StructureSearchRequest,
)
from services.runs import clear_latest_md_for_source, get_run_or_404
from storage import is_within, job_artifact_dir, register_artifact, sha256_file

router = APIRouter(prefix="", tags=["Step 2: Structure Pipeline"])

MIME = {"pdb": "chemical/x-pdb", "cif": "chemical/x-mmcif"}


def _accepted(job: Job) -> JobAccepted:
    return JobAccepted(job_id=job.id, status=job.status, run_id=job.run_id, job_type=job.job_type)


def _verified_chains(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """구조 파일에서 실제로 확인된 체인만 반환 (v1.0 데이터의 하드코딩 문자열 목록 ['A','B','C']는 제외)."""
    return [c for c in (meta or {}).get("chains") or [] if isinstance(c, dict) and c.get("id")]


def _structure_out(struct: Structure) -> StructureResponse:
    out = StructureResponse.model_validate(struct)
    meta = dict(out.metadata_json or {})
    raw = meta.get("chains") or []
    verified = _verified_chains(meta)
    if len(verified) != len(raw):
        meta["chains"] = verified
        meta["legacy_unverified_chains"] = [c for c in raw if not isinstance(c, dict)]
        out = out.model_copy(update={"metadata_json": meta})
    return out


def _search_params(run: AnalysisRun, req: StructureSearchRequest) -> Dict[str, Any]:
    """검색 조건 = 요청값 우선, 없으면 프로파일 structure_rules (Rule 1)."""
    snap = run.profile_snapshot_json or {}
    rules = (run.parameters_json or {}).get("custom_structure_rules") or snap.get("structure_rules") or {}
    if snap.get("code") == "CUSTOM":
        target = snap.get("target_protein", "")
        fallback = target if target != "사용자 지정 항원" else ""
    else:
        fallback = f"{snap.get('code', '')} {snap.get('target_protein', '')}"
    query = (req.query or rules.get("query") or fallback).strip()
    if not query:
        raise HTTPException(status_code=422, detail="검색할 단백질명이나 키워드(또는 PDB ID)를 입력해 주세요.")
    return {
        "query": query,
        "max_results": req.max_results,
        "max_resolution": req.max_resolution if req.max_resolution is not None else rules.get("max_resolution"),
        "methods": req.methods if req.methods is not None else rules.get("methods"),
    }


# ========================================================= 1. RCSB 후보 검색 Job
@router.post("/runs/{run_id}/structure-search", response_model=JobAccepted)
def trigger_structure_search(run_id: int,
                                   payload: StructureSearchRequest = Body(default_factory=StructureSearchRequest),
                                   db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    return _accepted(job_engine.enqueue(db, run_id, "RCSB_SEARCH", _search_params(run, payload)))


def _analyze_structure(path: Path, fmt: str, entities: List[Dict[str, Any]], reference: Optional[str]) -> List[Dict[str, Any]]:
    """실제 파일의 단백질 체인 + 엔티티 설명 + 참조(CVV) 대비 일치도."""
    chain_entity = {c: e for e in entities for c in e.get("chains") or []}
    aligner = alignment_engine.make_aligner()
    cache: Dict[str, Any] = {}
    chains = []
    for ch in inspect_chains(path, fmt):
        entity = chain_entity.get(ch["id"], {})
        item = {"id": ch["id"], "residues": ch["residues"], "atoms": ch["atoms"],
                "entity_id": entity.get("entity_id"), "description": entity.get("description"),
                "organisms": entity.get("organisms") or []}
        if reference and ch["sequence"]:
            if ch["sequence"] not in cache:
                cache[ch["sequence"]] = alignment_engine.pairwise_stats(reference, ch["sequence"], aligner)
            st = cache[ch["sequence"]]
            item.update(identity_to_cvv=st.identity, coverage=st.coverage)
        chains.append(item)
    return chains


@job_engine.register("RCSB_SEARCH")
async def _structure_search_job(ctx: JobContext) -> None:
    db = SessionLocal()
    try:
        run = db.get(AnalysisRun, ctx.run_id)
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        snap = run.profile_snapshot_json or {}
        code = snap.get("code", "")
        adapter = get_rcsb_adapter(code, allow_fixture_fallback=db.query(PathogenProfile.id).filter_by(code=code).first() is not None)
        provenance = {"is_placeholder": getattr(adapter, "is_placeholder", False),
                      "fixture_profile_code": getattr(adapter, "fixture_profile_code", None)}
        p = ctx.params
        ctx.set_result(query=p["query"], max_resolution=p.get("max_resolution"), methods=p.get("methods"),
                       adapter_mode=adapter.mode, **provenance)
        if provenance["is_placeholder"]:
            ctx.log(f"대체 fixture: {provenance['fixture_profile_code']} · 실제 구조 검색 결과가 아닌 화면 검증용 데이터입니다.")
        ctx.progress(5, f"RCSB 검색 ({adapter.mode}): '{p['query']}' (해상도≤{p.get('max_resolution') or '제한없음'})")

        ids, total = await adapter.search(p["query"], p["max_results"], p.get("max_resolution"), p.get("methods"))
        ctx.progress(15, f"검색 결과 전체 {total}건 중 상위 {len(ids)}건 처리: {', '.join(ids)}")
        meta = await adapter.fetch_metadata(ids)
        reference = alignment_engine.clean_sequence(((snap.get("cvv_config") or {}).get("sequence")) or "") or None

        out_dir = job_artifact_dir(run.id, ctx.job_id)
        prepared, failed = [], []
        for i, pdb_id in enumerate(ids):
            try:
                cached, fmt = await adapter.download(pdb_id)
                local = out_dir / f"{pdb_id}.{fmt}"
                await ctx.run_blocking(shutil.copyfile, cached, local)
                entry = meta.get(pdb_id) or {"pdb_id": pdb_id}
                chains = await ctx.run_blocking(_analyze_structure, local, fmt, entry.get("entities") or [], reference)
                if not chains:
                    raise JobError("NO_PROTEIN_CHAIN", "단백질 체인이 없습니다.")
            except JobError as exc:
                failed.append({"pdb_id": pdb_id, "reason": f"[{exc.code}] {exc.message}"})
                ctx.log(f"✗ {pdb_id}: {exc.message}")
                continue

            ranked = [c for c in chains if c.get("identity_to_cvv") is not None]
            best = max(ranked, key=lambda c: (c["coverage"], c["identity_to_cvv"])) if ranked else None
            metadata = {**entry, "chains": chains, "best_chain": best["id"] if best else None,
                        "search_job_id": ctx.job_id, "query": p["query"], **provenance}
            prepared.append((pdb_id, local, fmt, entry, metadata))
            best_txt = f", 최적 체인 {best['id']} (CVV identity {best['identity_to_cvv']}%, coverage {best['coverage']}%)" if best else ""
            ctx.progress(15 + int(80 * (i + 1) / len(ids)),
                         f"✓ {pdb_id} [{fmt}] 단백질 체인 {', '.join(c['id'] for c in chains)}{best_txt}")

        if not prepared:
            ctx.set_result(total_hits=total, stored=[], failed=failed)
            raise JobError("RCSB_ALL_FAILED", "검색된 구조를 하나도 저장하지 못했습니다.")

        # 모든 파일을 준비한 뒤 후보·산출물·작업 성공을 한 번에 확정한다.
        db.rollback()
        run = db.query(AnalysisRun).filter_by(id=ctx.run_id).with_for_update().one_or_none()
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        existing = {row.pdb_id: row for row in db.query(Structure).filter_by(run_id=run.id)
                    .order_by(Structure.id).with_for_update().all()}
        ctx.lock_active(db)
        stored = []
        for pdb_id, local, fmt, entry, metadata in prepared:
            art = register_artifact(db, ctx.job_id, "STRUCTURE_FILE", local, mime_type=MIME[fmt])
            struct = existing.get(pdb_id)
            if struct is None:
                struct = Structure(run_id=run.id, source="RCSB", pdb_id=pdb_id, is_representative=False)
                db.add(struct)
            else:
                # 재검색 시 승인 정보/추출 결과는 유지
                for key in ("extracted",):
                    if key in (struct.metadata_json or {}):
                        metadata[key] = struct.metadata_json[key]
            struct.title = entry.get("title")
            struct.resolution = entry.get("resolution")
            struct.experimental_method = entry.get("experimental_method")
            struct.artifact_path, struct.artifact_id, struct.file_format = str(local), art.id, fmt
            struct.is_mock = adapter.mode == "mock"
            struct.metadata_json = metadata
            stored.append(pdb_id)
        ctx.complete(db, {"total_hits": total, "stored": stored, "failed": failed},
                     f"RCSB 후보 구조 {len(stored)}건 저장을 완료했습니다.")
    finally:
        db.close()


@router.get("/runs/{run_id}/pdb-candidates", response_model=List[StructureResponse])
def list_pdb_candidates(run_id: int, db: Session = Depends(get_db)):
    """후보 목록 조회 (부작용 없음). 검색은 POST /runs/{id}/structure-search Job으로 실행."""
    get_run_or_404(db, run_id)
    rows = db.query(Structure).filter(Structure.run_id == run_id) \
        .order_by(Structure.is_representative.desc(), Structure.resolution.is_(None), Structure.resolution.asc()).all()
    return [_structure_out(s) for s in rows]


# ===================================================== 2. 3D 뷰어용 구조 파일
@router.get("/structures/{structure_id}/file")
def get_structure_file(structure_id: int, db: Session = Depends(get_db)):
    struct = db.get(Structure, structure_id)
    if not struct or not struct.artifact_path:
        raise HTTPException(status_code=404, detail="Structure file not found.")
    if struct.artifact_id is not None:
        linked = db.get(Artifact, struct.artifact_id)
        if linked is None or linked.restricted is not False:
            raise HTTPException(status_code=403, detail="제한된 산출물은 다운로드할 수 없습니다.")
        if linked.integrity_status != "VERIFIED":
            raise HTTPException(status_code=409, detail="원본 무결성이 확인되지 않은 구조 파일입니다.")
    path = Path(struct.artifact_path)
    if not path.exists() or not is_within(path, settings.STORAGE_DIR):
        raise HTTPException(status_code=404, detail="Structure file not found.")
    fmt = struct.file_format or "pdb"
    return FileResponse(path=str(path), filename=f"{struct.pdb_id}.{fmt}", media_type=MIME.get(fmt, "text/plain"),
                        headers={"X-Structure-Format": fmt})


# Backward-compatible alias
@router.get("/structures/{structure_id}/pdb-file", include_in_schema=False)
def get_pdb_file(structure_id: int, db: Session = Depends(get_db)):
    return get_structure_file(structure_id, db)


# ======================================= 3. 대표구조 승인 + 체인 추출 Job (FR-2-02)
@router.post("/runs/{run_id}/structures/select")
def select_representative_structure(run_id: int, payload: StructureApproveRequest, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    target = db.query(Structure).filter(Structure.id == payload.structure_id, Structure.run_id == run_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target structure not found.")

    chain_id = payload.chain_id.strip()
    available = [c["id"] for c in _verified_chains(target.metadata_json)]
    if not available:
        raise HTTPException(status_code=409, detail="구조의 체인 정보가 없습니다. 구조 검색을 다시 실행하세요.")
    if chain_id not in available:
        raise HTTPException(status_code=400,
                            detail=f"[CHAIN_NOT_FOUND] 체인 '{chain_id}'이(가) {target.pdb_id}에 없습니다. "
                                   f"사용 가능한 단백질 체인: {', '.join(available)}")

    db.query(Structure).filter(Structure.run_id == run_id).update({"is_representative": False})
    target.is_representative = True
    target.chain_id = chain_id
    approval = Approval(
        run_id=run_id, approval_type="REPRESENTATIVE_STRUCTURE", object_type="Structure",
        object_id=f"{target.pdb_id}_{chain_id}", decision="APPROVED",
        comment=payload.comment.strip() or None, user_name=payload.user_name,
    )
    db.add(approval)
    db.commit()

    job = job_engine.enqueue(db, run_id, "CHAIN_EXTRACT",
                             {"structure_id": target.id, "pdb_id": target.pdb_id, "chain_id": chain_id,
                              "approval_id": approval.id})
    return {"status": "APPROVED", "structure_id": target.id, "pdb_id": target.pdb_id, "chain_id": chain_id,
            "job_id": job.id, "approval_id": approval.id}


@job_engine.register("CHAIN_EXTRACT")
async def _chain_extract_job(ctx: JobContext) -> None:
    db = SessionLocal()
    try:
        struct = db.get(Structure, ctx.params["structure_id"])
        if not struct or struct.run_id != ctx.run_id or not struct.artifact_path or not Path(struct.artifact_path).exists():
            raise JobError("STRUCTURE_FILE_MISSING", "구조 파일이 없습니다. 구조 검색을 다시 실행하세요.")
        chain_id = ctx.params["chain_id"]
        source = (struct.artifact_path, struct.artifact_id, struct.file_format, struct.pdb_id)
        source_hash = await ctx.run_blocking(sha256_file, Path(struct.artifact_path))
        linked = db.get(Artifact, struct.artifact_id) if struct.artifact_id is not None else None
        if struct.artifact_id is not None and (linked is None or linked.integrity_status != "VERIFIED" or linked.sha256 != source_hash):
            raise JobError("STRUCTURE_INPUT_INVALID", "구조 파일의 무결성을 확인할 수 없습니다.")
        ctx.progress(20, f"{struct.pdb_id} 체인 {chain_id} 추출 시작 ({struct.file_format})")

        out_dir = job_artifact_dir(ctx.run_id, ctx.job_id)
        result = await ctx.run_blocking(extract_chain, Path(struct.artifact_path), struct.file_format or "pdb",
                                        chain_id, out_dir, f"{struct.pdb_id}_chain_{chain_id}")
        run = db.get(AnalysisRun, ctx.run_id)
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        snap = run.profile_snapshot_json or {}
        reference = alignment_engine.clean_sequence(((snap.get("cvv_config") or {}).get("sequence")) or "")
        stats = alignment_engine.pairwise_stats(reference, result["sequence"]) if reference else None

        db.rollback()
        run = db.query(AnalysisRun).filter_by(id=ctx.run_id).with_for_update().one_or_none()
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        struct = db.query(Structure).filter_by(id=ctx.params["structure_id"], run_id=ctx.run_id) \
            .with_for_update().one_or_none()
        if (struct is None or not struct.artifact_path
                or (struct.artifact_path, struct.artifact_id, struct.file_format, struct.pdb_id) != source
                or not struct.is_representative or struct.chain_id != chain_id):
            raise JobError("STRUCTURE_SOURCE_CHANGED", "체인 추출 중 대표구조 또는 선택 체인이 변경되었습니다.")
        linked = db.query(Artifact).filter_by(id=struct.artifact_id).with_for_update().one_or_none() \
            if struct.artifact_id is not None else None
        if ((struct.artifact_id is not None and (linked is None or linked.integrity_status != "VERIFIED" or linked.sha256 != source_hash))
                or sha256_file(Path(struct.artifact_path)) != source_hash):
            raise JobError("STRUCTURE_INPUT_INVALID", "체인 추출 중 구조 파일이 변경되었습니다.")
        ctx.lock_active(db)
        art = register_artifact(db, ctx.job_id, "PDB_CHAIN", result["path"], mime_type=MIME[result["format"]])
        meta = dict(struct.metadata_json or {})
        meta["extracted"] = {
            "chain_id": chain_id, "artifact_id": art.id, "format": result["format"],
            "residues": result["residues"], "atoms": result["atoms"], "sequence": result["sequence"],
            "identity_to_cvv": stats.identity if stats else None, "coverage": stats.coverage if stats else None,
            "job_id": ctx.job_id,
        }
        struct.metadata_json = meta
        clear_latest_md_for_source(db, run, "representative")
        run.status = "STEP2_COMPLETED"
        ctx.complete(db, {
            "pdb_id": struct.pdb_id, "chain_id": chain_id, "residues": result["residues"], "atoms": result["atoms"],
            "format": result["format"], "artifact_ids": [art.id], "sha256": art.sha256,
        }, f"추출 완료: {art.name} - 잔기 {result['residues']}개, 원자 {result['atoms']}개 (SHA-256 {art.sha256[:12]}…)")
    finally:
        db.close()


@router.get("/runs/{run_id}/representative-structure")
def get_representative_structure(run_id: int, db: Session = Depends(get_db)):
    struct = db.query(Structure).filter(Structure.run_id == run_id, Structure.is_representative.is_(True)).first()
    if not struct:
        return {"has_representative": False}
    approval = db.query(Approval).filter(Approval.run_id == run_id,
                                         Approval.approval_type == "REPRESENTATIVE_STRUCTURE") \
        .order_by(Approval.created_at.desc()).first()
    extract_job = db.query(Job).filter(Job.run_id == run_id, Job.job_type == "CHAIN_EXTRACT") \
        .order_by(Job.queued_at.desc()).first()
    extraction = None
    if extract_job:
        extracted = (struct.metadata_json or {}).get("extracted") or {}
        status = extract_job.status
        message = extract_job.error_message
        # v1.0에서 '성공' 처리된 빈 추출 결과는 검증되지 않은 것으로 표시
        if status == "SUCCEEDED" and extracted.get("chain_id") != struct.chain_id:
            status, message = "UNVERIFIED", "검증된 추출 결과가 없습니다 (이전 버전 데이터). 구조 검색 후 다시 승인하세요."
        extraction = {"job_id": extract_job.id, "status": status, "error_message": message}
    return {
        "has_representative": True,
        "structure": _structure_out(struct),
        "approval": ApprovalResponse.model_validate(approval) if approval else None,
        "extraction": extraction,
    }
