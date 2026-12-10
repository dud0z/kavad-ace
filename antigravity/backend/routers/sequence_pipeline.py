import csv
import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from anyio import CancelScope
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from pydantic import ValidationError
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from adapters import alignment_engine
from adapters.host_normalizer import host_key
from adapters.ncbi_adapter import build_query, get_ncbi_adapter
from config import STANDARD_HOST_CATEGORIES, settings
from database import SessionLocal, get_db
from job_engine import JobContext, JobError, job_engine
from models import AnalysisRun, Approval, Artifact, Job, PathogenProfile, Sequence, UploadFile as UploadFileModel, utcnow
from schemas import (
    AlignmentRequest, HostDistributionItem, HostDistributionResponse, HostOverrideRequest, HostReportItem,
    JobAccepted, NcbiCollectRequest, NcbiQueryPreview, ReferenceSpec, SequenceItem, SequencePage,
)
from services.runs import get_run_or_404, update_run_params
from services import upload_sessions
from services.sequences import host_overrides, host_report, ingest_records, renormalize_hosts
from storage import job_artifact_dir, register_artifact

router = APIRouter(prefix="", tags=["Step 1: Sequence Pipeline"])


def _accepted(job: Job) -> JobAccepted:
    return JobAccepted(job_id=job.id, status=job.status, run_id=job.run_id, job_type=job.job_type)


# =============================================================== 1. NCBI 수집
COLLECTION_FIELDS = {"organism", "protein_name", "gene", "length_min", "length_max", "extra_terms"}


def _request_rules(payload: NcbiCollectRequest) -> dict | None:
    rules = payload.model_dump(include=COLLECTION_FIELDS, exclude_none=True)
    return rules if rules else None


def _ncbi_query(run: AnalysisRun, date_from: Optional[date], date_to: Optional[date],
                query_override: Optional[str], structured_rules: dict | None = None) -> str:
    rules = structured_rules if structured_rules is not None else (
        (run.parameters_json or {}).get("custom_collection_rules")
        or (run.profile_snapshot_json or {}).get("collection_rules") or {})
    try:
        return build_query(rules, date_from.isoformat() if date_from else None,
                           date_to.isoformat() if date_to else None, query_override)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/runs/{run_id}/ncbi-query", response_model=NcbiQueryPreview)
async def preview_ncbi_query(run_id: int, date_from: Optional[date] = None, date_to: Optional[date] = None,
                             query_override: Optional[str] = Query(None, max_length=2000),
                             organism: Optional[str] = Query(None, max_length=300),
                             protein_name: Optional[str] = Query(None, max_length=300),
                             gene: Optional[str] = Query(None, max_length=300),
                             length_min: Optional[int] = Query(None, ge=1), length_max: Optional[int] = Query(None, ge=1),
                             extra_terms: Optional[List[str]] = Query(None), db: Session = Depends(get_db)):
    """수집 전 검색식과 예상 건수 미리보기."""
    run = get_run_or_404(db, run_id)
    try:
        payload = NcbiCollectRequest(date_from=date_from, date_to=date_to, query_override=query_override,
                                     organism=organism, protein_name=protein_name, gene=gene,
                                     length_min=length_min, length_max=length_max, extra_terms=extra_terms)
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    query = _ncbi_query(run, date_from, date_to, query_override, _request_rules(payload))
    code = (run.profile_snapshot_json or {}).get("code", "")
    adapter = get_ncbi_adapter(code, allow_fixture_fallback=db.query(PathogenProfile.id).filter_by(code=code).first() is not None)
    preview = NcbiQueryPreview(query=query, mode=adapter.mode,
                               is_placeholder=getattr(adapter, "is_placeholder", False),
                               fixture_profile_code=getattr(adapter, "fixture_profile_code", None))
    try:
        preview.estimated_count = await adapter.count(query)
    except JobError as exc:
        preview.error = f"[{exc.code}] {exc.message}"
    return preview


@router.post("/runs/{run_id}/ncbi-collect", response_model=JobAccepted)
def trigger_ncbi_collection(run_id: int, payload: NcbiCollectRequest = Body(default_factory=NcbiCollectRequest),
                                  db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    rules = _request_rules(payload)
    query = _ncbi_query(run, payload.date_from, payload.date_to, payload.query_override, rules)
    if payload.query_override and payload.query_override.strip():
        rules = {"query": payload.query_override.strip()}
    if rules is not None:
        update_run_params(db, run, custom_collection_rules=rules)
    params = payload.model_dump(mode="json")
    params["query"] = query  # 실행 시점의 검색식을 고정 기록 → 재시도/재현에 동일하게 사용
    return _accepted(job_engine.enqueue(db, run_id, "NCBI_COLLECT", params))


@job_engine.register("NCBI_COLLECT")
async def _ncbi_collect_job(ctx: JobContext) -> None:
    db = SessionLocal()
    try:
        run = db.get(AnalysisRun, ctx.run_id)
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        code = (run.profile_snapshot_json or {}).get("code", "")
        adapter = get_ncbi_adapter(code, allow_fixture_fallback=db.query(PathogenProfile.id).filter_by(code=code).first() is not None)
        query, max_results = ctx.params["query"], int(ctx.params.get("max_results", 50))
        provenance = {"is_placeholder": getattr(adapter, "is_placeholder", False),
                      "fixture_profile_code": getattr(adapter, "fixture_profile_code", None)}
        ctx.set_result(query=query, adapter_mode=adapter.mode, requested_max=max_results, **provenance)
        ctx.progress(5, f"Entrez 검색식 ({adapter.mode}): {query}")

        def on_progress(done: int, total: int) -> None:
            ctx.progress(10 + int(60 * done / max(total, 1)), f"GenPept 레코드 수신 {done}/{total}")

        result = await adapter.search_and_fetch(query, max_results, on_progress)
        ctx.log(f"NCBI 전체 검색 결과 {result.total_count}건 중 {len(result.records)}건 수신.")
        if adapter.mode == "mock":
            ctx.log("⚠ ADAPTER_MODE=mock: 녹화된 fixture 데이터입니다 (실제 수집 아님).")
            if provenance["is_placeholder"]:
                ctx.log(f"대체 fixture: {provenance['fixture_profile_code']} · 요청 검색 조건과 무관한 화면 검증용 데이터입니다.")

        out_dir = job_artifact_dir(run.id, ctx.job_id)
        raw_path, fasta_path, meta_path = out_dir / "ncbi_raw.gp", out_dir / "ncbi_sequences.fasta", out_dir / "ncbi_metadata.csv"

        def write_files() -> None:
            raw_path.write_text(result.raw_text, encoding="utf-8")
            with open(fasta_path, "w", encoding="utf-8") as f:
                for r in result.records:
                    f.write(f">{r.accession} {r.header}\n{r.sequence}\n")
            with open(meta_path, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["accession", "strain", "host_raw", "country", "collection_date", "length", "sha256"])
                for r in result.records:
                    writer.writerow([r.accession, r.metadata.get("strain"), r.host_raw, r.country,
                                     r.collection_date, len(r.sequence), r.sequence_hash])

        await ctx.run_blocking(write_files)
        ctx.progress(80, "원본 GenPept/FASTA/메타데이터 산출물 저장 완료.")

        # 계산 중의 조회 트랜잭션을 끝내고 회차 → 작업 순서로 최종 확정을 잠근다.
        db.rollback()
        run = db.query(AnalysisRun).filter_by(id=ctx.run_id).with_for_update().one_or_none()
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        ctx.check_cancelled()
        stats = ingest_records(
            db, run,
            [{"accession": r.accession, "sequence": r.sequence, "sequence_hash": r.sequence_hash,
              "host_raw": r.host_raw, "country": r.country, "collection_date": r.collection_date,
              "metadata": {**r.metadata, "header": r.header, "mock": adapter.mode == "mock", **provenance}}
             for r in result.records],
            source="NCBI", restricted=False, is_mock=adapter.mode == "mock", origin_job_id=ctx.job_id,
            check_cancelled=ctx.check_cancelled,
        )
        arts = [
            register_artifact(db, ctx.job_id, "GENPEPT_RAW", raw_path),
            register_artifact(db, ctx.job_id, "FASTA", fasta_path),
            register_artifact(db, ctx.job_id, "METADATA_CSV", meta_path, mime_type="text/csv"),
        ]
        ctx.complete(db, {
            "total_hits": result.total_count, "fetched": len(result.records), **stats,
            "artifact_ids": [a.id for a in arts], "collected_at": utcnow().isoformat() + "Z",
        }, f"신규 적재 {stats['ingested']}건 / 중복 제외 {stats['duplicates']}건 / "
           f"미매핑 숙주 {stats['unmapped_hosts']}건 / 중복키 충돌 {len(stats['conflicts'])}건")
    finally:
        db.close()


# ============================================================ 2. GISAID 업로드
def _upload_size(upload: UploadFileModel) -> int:
    # 기존 INTEGER 컬럼을 변경하지 않고 2GB 초과 파일의 정확한 크기를 JSON에 보존한다.
    return (upload.validation_report_json or {}).get("size_bytes", upload.size_bytes or 0)


@router.post("/runs/{run_id}/uploads/gisaid", deprecated=True)
def upload_gisaid_file(run_id: int):
    """폐기된 multipart 경로는 본문을 파싱하지 않고 청크 세션으로 안내한다."""
    raise HTTPException(410, "기존 파일 전송 경로가 종료되었습니다. 업로드 세션의 청크 전송을 사용하세요.")


@router.post("/uploads/{upload_id}/commit", response_model=JobAccepted, status_code=202)
def commit_upload(upload_id: int, db: Session = Depends(get_db)):
    upload = db.get(UploadFileModel, upload_id)
    if not upload:
        raise HTTPException(status_code=404, detail="Upload record not found.")
    if upload.type != "GISAID":
        raise HTTPException(status_code=409, detail="이 파일 형식의 전용 확정 API를 사용하세요.")
    amount = None
    size = _upload_size(upload)
    if not upload_sessions.transfer(upload) and upload.validation_status == "VALIDATED":
        # 이전 버전의 검증 원본도 풀 잠금 → 회차 잠금 순서로 워커 경로에 편입한다.
        # 이미 디스크에 있는 원본은 실제 남은 여유에서 이중 차감하지 않는다.
        amount = upload_sessions.reserve(db, size, already_written=size)
    upload = upload_sessions.lock_upload(db, upload.run_id, upload.id)
    if upload.validation_status == "COMMITTED":
        raise HTTPException(409, "이미 적재된 업로드입니다. 저장된 업로드 세션에서 결과를 확인하세요.")
    if not upload_sessions.transfer(upload):
        if upload.validation_status != "VALIDATED" or amount is None:
            raise HTTPException(400, "검증을 통과한 파일만 적재할 수 있습니다.")
        upload_sessions.stage_path(upload)
        upload_sessions.set_transfer(upload, version=1, state="VALIDATED", expected_bytes=size,
            received_bytes=size, chunk_bytes=settings.UPLOAD_CHUNK_BYTES, reserved_bytes=amount,
            expires_at=upload_sessions.expiry(), legacy_compat=True)
    if not upload_sessions.transfer(upload).get("legacy_compat"):
        raise HTTPException(409, "전송 세션의 적재 작업 API를 사용하세요.")
    job = job_engine.enqueue(db, upload.run_id, "UPLOAD_COMMIT", {"upload_id": upload.id})
    return _accepted(job)


@router.delete("/uploads/{upload_id}")
def discard_upload(upload_id: int, db: Session = Depends(get_db)):
    upload = db.get(UploadFileModel, upload_id)
    if not upload:
        raise HTTPException(status_code=404, detail="Upload record not found.")
    if upload.type == "GISAID":
        upload = upload_sessions.lock_upload(db, upload.run_id, upload.id)
    if upload_sessions.transfer(upload):
        upload_sessions.discard(db, upload)
        db.commit()
        return {"status": "DISCARDED"}
    if upload.validation_status == "COMMITTED":
        raise HTTPException(status_code=400, detail="이미 적재된 업로드는 취소할 수 없습니다.")
    staged = Path(upload.saved_path)
    if staged.exists() and staged.parent == settings.UPLOAD_STAGING_DIR:
        staged.unlink()
    upload.validation_status = "DISCARDED"
    db.commit()
    return {"status": "DISCARDED"}


@router.get("/runs/{run_id}/uploads")
def list_uploads(run_id: int, db: Session = Depends(get_db)):
    uploads = db.query(UploadFileModel).filter(UploadFileModel.run_id == run_id) \
        .order_by(UploadFileModel.uploaded_at.desc()).all()
    return [{"id": u.id, "original_name": u.original_name, "sha256": u.sha256, "size_bytes": _upload_size(u),
             "validation_status": u.validation_status, "total_rows": u.total_rows, "valid_rows": u.valid_rows,
             "uploaded_at": u.uploaded_at.isoformat() + "Z" if u.uploaded_at else None} for u in uploads]


# ===================================================== 3. 서열 목록/분포/보정
def _sequence_query(db: Session, run_id: int, source: Optional[str], host: Optional[str], q: Optional[str],
                    unmapped_only: bool):
    query = db.query(Sequence.id).filter(Sequence.run_id == run_id)
    if source:
        query = query.filter(Sequence.source == source)
    if host:
        query = query.filter(Sequence.host_normalized == host)
    if unmapped_only:
        query = query.filter(Sequence.host_match.in_(("unmapped", "empty")))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(Sequence.accession.ilike(like), Sequence.host_raw.ilike(like),
                                 Sequence.country.ilike(like)))
    return query


@router.get("/runs/{run_id}/sequences", response_model=SequencePage)
def list_sequences(run_id: int, source: Optional[str] = None, host: Optional[str] = None, q: Optional[str] = None,
                   unmapped_only: bool = False, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
                   db: Session = Depends(get_db)):
    query = _sequence_query(db, run_id, source, host, q, unmapped_only)
    total = query.count()
    rows = query.with_entities(Sequence.id, Sequence.accession, Sequence.source,
        func.length(Sequence.sequence).label("length"), Sequence.host_raw, Sequence.host_normalized,
        Sequence.host_match, Sequence.collection_date, Sequence.country,
        Sequence.metadata_json["strain"].as_string().label("strain"), Sequence.restricted,
        Sequence.is_mock, Sequence.created_at).order_by(Sequence.id.asc()).offset(offset).limit(limit).all()
    items = [SequenceItem(
        id=s.id, accession=s.accession, source=s.source, length=s.length, host_raw=s.host_raw,
        host_normalized=s.host_normalized, host_match=s.host_match, collection_date=s.collection_date,
        country=s.country, strain=s.strain, restricted=s.restricted is not False,
        is_mock=bool(s.is_mock), created_at=s.created_at,
    ) for s in rows]
    return SequencePage(total=total, offset=offset, limit=limit, items=items)


class _CsvRow:
    """누적 버퍼 없이 CSV writer가 만든 한 행만 반환한다."""
    def write(self, value: str) -> str:
        return value


@router.get("/runs/{run_id}/sequences/export")
def export_sequences(run_id: int, format: Literal["fasta", "csv"] = "fasta", source: Optional[str] = None,
                     host: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db)):
    """요청 인증 후 독립 세션의 커서를 열고 제한된 행 묶음만 전송한다."""
    get_run_or_404(db, run_id)
    excluded = _sequence_query(db, run_id, source, host, q, False).filter(Sequence.restricted.is_not(False)).count()
    db.rollback()

    def rows():
        # 요청 의존성의 수명과 분리하고 응답 종료·연결 중단 시 커서와 세션을 닫는다.
        with SessionLocal() as streaming:
            query = _sequence_query(streaming, run_id, source, host, q, False).filter(
                Sequence.restricted.is_(False)).order_by(Sequence.id.asc())
            if format == "fasta":
                query = query.with_entities(Sequence.id, Sequence.accession, Sequence.host_normalized,
                    Sequence.country, Sequence.collection_date, Sequence.sequence)
            else:
                query = query.with_entities(Sequence.accession, Sequence.source,
                    Sequence.metadata_json["strain"].as_string().label("strain"), Sequence.host_raw,
                    Sequence.host_normalized, Sequence.host_match, Sequence.country, Sequence.collection_date,
                    func.length(Sequence.sequence).label("length"), Sequence.sequence_hash, Sequence.is_mock)
            # 본문이 포함되는 FASTA는 메타데이터 CSV보다 작은 묶음으로 읽는다.
            cursor = streaming.execute(query.statement.execution_options(stream_results=True, yield_per=16 if format == "fasta" else 256))
            try:
                writer = csv.writer(_CsvRow())
                if format == "csv":
                    yield "\ufeff"
                    yield writer.writerow(["accession", "source", "strain", "host_raw", "host_normalized", "host_match",
                                           "country", "collection_date", "length", "sequence_hash", "is_mock"])
                for item in cursor:
                    if format == "fasta":
                        yield (f">{item.accession or item.id} host={item.host_normalized} country={item.country or ''} "
                               f"date={item.collection_date or ''}\n{item.sequence}\n")
                    else:
                        yield writer.writerow([item.accession, item.source, item.strain, item.host_raw,
                            item.host_normalized, item.host_match, item.country, item.collection_date, item.length,
                            item.sequence_hash, bool(item.is_mock)])
            finally:
                cursor.close()

    async def stream():
        iterator = rows()
        try:
            async for chunk in iterate_in_threadpool(iterator):
                yield chunk
        finally:
            with CancelScope(shield=True):
                await run_in_threadpool(iterator.close)

    ext = "fasta" if format == "fasta" else "csv"
    return StreamingResponse(stream(), media_type="text/plain" if format == "fasta" else "text/csv", headers={
        "Content-Disposition": f'attachment; filename="run_{run_id}_sequences.{ext}"',
        "X-Excluded-Restricted": str(excluded),
    })


@router.get("/runs/{run_id}/host-distribution", response_model=HostDistributionResponse)
def get_host_distribution(run_id: int, db: Session = Depends(get_db)):
    total, unique, unmapped = db.query(func.count(Sequence.id), func.count(func.distinct(Sequence.sequence_hash)),
        func.count(Sequence.id).filter(Sequence.host_match.in_(("unmapped", "empty")))).filter(Sequence.run_id == run_id).one()
    counts = db.query(Sequence.host_normalized, func.count(Sequence.id)).filter(
        Sequence.run_id == run_id).group_by(Sequence.host_normalized).all()
    dist = [HostDistributionItem(category=category, count=count, percentage=round(100 * count / total, 1))
            for category, count in sorted(counts, key=lambda row: (-row[1], row[0]))] if total else []
    return HostDistributionResponse(total_count=total, unique_count=unique, unmapped_count=unmapped,
                                    categories=STANDARD_HOST_CATEGORIES, distribution=dist)


@router.get("/runs/{run_id}/host-report", response_model=List[HostReportItem])
def get_host_report(run_id: int, q: Optional[str] = Query(None, max_length=255), db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    try:
        return host_report(db, run_id, q=q, max_groups=settings.HOST_REPORT_MAX_GROUPS)
    except ValueError as exc:
        raise HTTPException(422, "숙주 보고서의 표시 예산을 초과했습니다. 숙주 원문 검색어를 입력해 범위를 좁혀 주세요.") from exc


@router.put("/runs/{run_id}/host-overrides")
def set_host_override(run_id: int, payload: HostOverrideRequest, db: Session = Depends(get_db)):
    """미매핑/오분류 숙주의 수동 보정. Run 단위로 저장되고 승인 이력(HOST_MAPPING)으로 감사 기록된다."""
    run = get_run_or_404(db, run_id)
    key = host_key(payload.host_raw)
    if not key:
        raise HTTPException(status_code=422, detail="숙주 원문이 비어 있습니다.")
    overrides = host_overrides(run)
    overrides[key] = payload.category
    update_run_params(db, run, host_overrides=overrides)
    db.flush()
    changed = renormalize_hosts(db, run, only_key=key)
    db.add(Approval(run_id=run_id, approval_type="HOST_MAPPING", object_type="HostRaw", object_id=key,
                    decision="APPROVED", comment=f"→ {payload.category}" + (f" | {payload.comment}" if payload.comment else ""),
                    user_name=payload.user_name))
    db.commit()
    return {"host_key": key, "category": payload.category, "updated_sequences": changed}


@router.delete("/runs/{run_id}/host-overrides")
def delete_host_override(run_id: int, host_raw: str, user_name: str = "Researcher", db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    key = host_key(host_raw)
    overrides = host_overrides(run)
    if key not in overrides:
        raise HTTPException(status_code=404, detail="해당 숙주에 대한 수동 보정이 없습니다.")
    previous = overrides.pop(key)
    update_run_params(db, run, host_overrides=overrides)
    db.flush()
    changed = renormalize_hosts(db, run, only_key=key)
    db.add(Approval(run_id=run_id, approval_type="HOST_MAPPING", object_type="HostRaw", object_id=key,
                    decision="REVOKED", comment=f"수동 보정 해제 (이전: {previous})", user_name=user_name))
    db.commit()
    return {"host_key": key, "updated_sequences": changed}


# ================================================== 4. 정렬 및 CVV 비교
def _resolve_reference(db: Session, run: AnalysisRun, spec: ReferenceSpec) -> Tuple[str, str, Dict[str, Any]]:
    """정렬 참조 서열 결정 (FR-1-04: 사용 CVV 기록). (name, sequence, meta) 반환."""
    if spec.type == "profile":
        cvv = (run.profile_snapshot_json or {}).get("cvv_config") or {}
        if not cvv.get("sequence"):
            raise JobError("CVV_MISSING", "프로파일에 CVV 참조 서열이 없습니다. 다른 참조를 선택하세요.")
        return cvv.get("name", "Profile CVV"), cvv["sequence"], {
            "type": "profile", "name": cvv.get("name"), "accession": cvv.get("accession"),
            "profile_version": (run.profile_snapshot_json or {}).get("version")}
    if spec.type == "sequence":
        seq = db.get(Sequence, spec.sequence_id) if spec.sequence_id else None
        if not seq or seq.run_id != run.id:
            raise JobError("CVV_MISSING", "참조로 지정한 서열을 이 Run에서 찾을 수 없습니다.")
        name = spec.name or f"{seq.accession or seq.id} ({seq.source})"
        return name, seq.sequence, {"type": "sequence", "sequence_id": seq.id, "accession": seq.accession,
                                    "name": name, "restricted": seq.restricted is not False}
    if not spec.sequence:
        raise JobError("CVV_MISSING", "사용자 지정 참조 서열이 비어 있습니다.")
    name = spec.name or "Custom reference"
    return name, spec.sequence, {"type": "custom", "name": name}


@router.post("/runs/{run_id}/alignment", response_model=JobAccepted)
def trigger_alignment(run_id: int, payload: AlignmentRequest = Body(default_factory=AlignmentRequest),
                            db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    query = db.query(Sequence.id).filter(Sequence.run_id == run_id)
    if payload.sources:
        query = query.filter(Sequence.source.in_(payload.sources))
    if query.count() == 0:
        raise HTTPException(status_code=400, detail="정렬할 서열이 없습니다. NCBI 수집 또는 GISAID 업로드를 먼저 실행하세요.")
    try:
        _resolve_reference(db, run, payload.reference)
        alignment_engine.resolve_engine(payload.engine)
    except JobError as exc:
        raise HTTPException(status_code=400, detail=f"[{exc.code}] {exc.message}")
    return _accepted(job_engine.enqueue(db, run_id, "ALIGNMENT", payload.model_dump(mode="json")))


@job_engine.register("ALIGNMENT")
async def _alignment_job(ctx: JobContext) -> None:
    db = SessionLocal()
    try:
        run = db.get(AnalysisRun, ctx.run_id)
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        request = AlignmentRequest.model_validate(ctx.params)
        ref_name, ref_seq, ref_meta = _resolve_reference(db, run, request.reference)

        query = db.query(Sequence).filter(Sequence.run_id == run.id)
        if request.sources:
            query = query.filter(Sequence.source.in_(request.sources))
        available = query.count()
        # 결정적 선택: id 오름차순 상위 N개 (Rule 2: 동일 입력 → 동일 결과)
        selected = query.order_by(Sequence.id.asc()).limit(request.max_sequences).all()
        if request.reference.type == "sequence":
            selected = [s for s in selected if s.id != request.reference.sequence_id]
        if not selected:
            raise JobError("NO_ALIGNABLE_SEQUENCES", "참조 외에 정렬할 서열이 없습니다.")

        ctx.set_result(reference=ref_meta, available_sequences=available, selected_ids=[s.id for s in selected])
        ctx.progress(10, f"참조: {ref_name} ({len(ref_seq)} aa) / 대상 {len(selected)}건 (전체 {available}건)")

        inputs = [alignment_engine.AlignInput(str(s.id), f"{s.accession or s.id} | {s.host_normalized}",
                                              s.sequence, s.restricted is not False) for s in selected]
        result = await ctx.run_blocking(alignment_engine.align, inputs, ref_name, ref_seq, request.engine)
        ctx.progress(70, f"정렬 완료 - 엔진: {result['engine']} ({result['engine_version']}), MSA 길이 {result['msa_length']}")
        if result["engine"] != "mafft":
            ctx.log("ℹ MAFFT 미설치로 내장 star alignment를 사용했습니다. MAFFT 설치 시 자동 전환됩니다.")
        for ex in result["excluded"]:
            ctx.log(f"제외: {ex['name']} - {ex['reason']}")

        restricted = result["contains_restricted"] or ref_meta.get("restricted", False) is not False
        out_dir = job_artifact_dir(run.id, ctx.job_id)
        msa_path, json_path = out_dir / "alignment.fasta", out_dir / "alignment_result.json"
        payload = {**result, "reference_meta": ref_meta, "job_id": ctx.job_id,
                   "selected_ids": [s.id for s in selected], "available_sequences": available}

        def write_files() -> None:
            with open(msa_path, "w", encoding="utf-8") as f:
                f.write(f">REFERENCE {ref_name}\n{result['reference']['aligned_sequence']}\n")
                f.write(f">CONSENSUS\n{result['consensus']}\n")
                for a in result["alignments"]:
                    f.write(f">{a['name']} identity={a['identity_to_cvv']}% coverage={a['coverage']}%\n"
                            f"{a['aligned_sequence']}\n")
            json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        await ctx.run_blocking(write_files)
        selected_ids = [s.id for s in selected]
        if request.reference.type == "sequence" and request.reference.sequence_id is not None:
            selected_ids.append(request.reference.sequence_id)
        db.rollback()
        run = db.query(AnalysisRun).filter_by(id=ctx.run_id).with_for_update().one_or_none()
        if run is None:
            raise JobError("RUN_NOT_FOUND", "작업에 연결된 분석 회차가 없습니다.")
        db.query(Sequence).filter(Sequence.run_id == run.id, Sequence.id.in_(selected_ids)) \
            .order_by(Sequence.id).with_for_update().all()
        ctx.lock_active(db)
        arts = [register_artifact(db, ctx.job_id, "MSA", msa_path, restricted=restricted),
                register_artifact(db, ctx.job_id, "ALIGNMENT_JSON", json_path, mime_type="application/json",
                                  restricted=restricted)]
        update_run_params(db, run, latest_alignment_job=ctx.job_id)
        if run.status == "INITIALIZED":
            run.status = "STEP1_COMPLETED"
        message = "정렬 산출물 저장을 완료했습니다."
        if restricted:
            message += " 🔒 GISAID(restricted) 서열이 포함되어 산출물에 restricted 플래그를 전파했습니다."
        ctx.complete(db, {
            "engine": result["engine"], "engine_version": result["engine_version"],
            "total_sequences": result["total_sequences"], "excluded": len(result["excluded"]),
            "msa_length": result["msa_length"], "consensus_length": result["consensus_length"],
            "restricted": restricted, "artifact_ids": [a.id for a in arts],
        }, message)
    finally:
        db.close()


@router.get("/runs/{run_id}/alignment-result")
def get_alignment_result(run_id: int, job_id: Optional[str] = None, db: Session = Depends(get_db)):
    run = get_run_or_404(db, run_id)
    target = job_id or (run.parameters_json or {}).get("latest_alignment_job")
    if not target:
        raise HTTPException(status_code=404, detail="Alignment has not been executed yet for this run.")
    art = db.query(Artifact).join(Job).filter(Job.run_id == run_id, Artifact.job_id == target,
                                              Artifact.type == "ALIGNMENT_JSON").first()
    if not art or not Path(art.path).exists():
        raise HTTPException(status_code=404, detail="Alignment result artifact not found.")
    data = json.loads(Path(art.path).read_text(encoding="utf-8"))
    data["artifact_sha256"] = art.sha256
    data["restricted"] = art.restricted is not False
    return data
