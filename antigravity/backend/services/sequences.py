"""배치 적재·중복 이력과 크기가 제한된 숙주 보고서를 제공한다."""
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
import json
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, insert, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key

from adapters.host_normalizer import host_key, normalize_host
from config import settings
from models import AnalysisRun, Sequence, SequenceOccurrence

INGEST_BATCH_ROWS = 256
INGEST_BATCH_BYTES = 8 * 1024 * 1024
MAX_REPORTED_DUPLICATES = 20
_CANONICAL_LIMITS = {"accession": 100, "host_raw": 255, "country": 100, "collection_date": 50}


class CanonicalMetadataError(ValueError):
    """신규 canonical의 제한된 메타데이터 열을 명확히 거부한다."""


class HostReportTooBroad(ValueError):
    """숙주 원문 종류가 많아 검색 범위를 좁혀야 한다."""


def host_overrides(run: AnalysisRun) -> Dict[str, str]:
    return dict((run.parameters_json or {}).get("host_overrides") or {})


def profile_host_rules(run: AnalysisRun) -> Dict[str, str]:
    return dict((run.profile_snapshot_json or {}).get("host_categories") or {})


def _metadata_chars(value: Any, remaining: int) -> int:
    if isinstance(value, str):
        remaining -= len(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            remaining = _metadata_chars(key, remaining)
            remaining = _metadata_chars(item, remaining)
    elif isinstance(value, (list, tuple)):
        for item in value:
            remaining = _metadata_chars(item, remaining)
    if remaining < 0:
        raise ValueError("입력 레코드의 메타데이터가 설치된 레코드 처리 예산을 초과했습니다.")
    return remaining


def _batches(records: Iterable[Dict[str, Any]], provenance: dict) -> Iterator[list[tuple[dict, dict]]]:
    batch: list[tuple[dict, dict]] = []
    used = 0
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False)
    for incoming in records:
        rec = dict(incoming)
        if len(rec["sequence"]) > settings.GISAID_MAX_RECORD_CHARS:
            raise ValueError("입력 서열이 설치된 레코드 처리 예산을 초과했습니다.")
        # 표 형식 metadata의 원문 sequence와 evidence 본문을 문자 예산으로 중복 계산하지 않는다.
        _metadata_chars(rec.get("metadata") or {}, settings.GISAID_MAX_RECORD_CHARS + settings.GISAID_MAX_HEADER_CHARS)
        evidence = {**rec, **provenance}
        size = sum(len(chunk.encode("utf-8")) for chunk in encoder.iterencode(evidence))
        if batch and (len(batch) >= INGEST_BATCH_ROWS or used + size > INGEST_BATCH_BYTES):
            yield batch
            batch, used = [], 0
        batch.append((rec, evidence))
        used += size
        # A1이 허용한 단일 레코드가 8 MiB보다 크면 독립 배치로 원문을 모두 보존한다.
        if len(batch) >= INGEST_BATCH_ROWS or used >= INGEST_BATCH_BYTES:
            yield batch
            batch, used = [], 0
    if batch:
        yield batch


def _sync_loaded(db: Session, sequence_id: int, **values: Any) -> None:
    loaded = db.identity_map.get(identity_key(Sequence, sequence_id))
    if loaded is not None:
        for key, value in values.items():
            set_committed_value(loaded, key, value)


def ingest_records(
    db: Session, run: AnalysisRun, records: Iterable[Dict[str, Any]], *, source: str, restricted: bool,
    is_mock: bool = False, origin_job_id: Optional[str] = None, upload_id: Optional[int] = None,
    bounded_memory: bool = False, check_cancelled: Callable[[], None] | None = None,
) -> Dict[str, Any]:
    """두 호출 모드 모두 제한 배치를 사용하며 커밋은 호출자의 최종 트랜잭션에 맡긴다."""
    db.query(AnalysisRun.id).filter(AnalysisRun.id == run.id).with_for_update().one()
    db.flush()
    rules, overrides = profile_host_rules(run), host_overrides(run)
    table, occurrence = Sequence.metadata.tables[Sequence.__tablename__], SequenceOccurrence.metadata.tables[SequenceOccurrence.__tablename__]
    restricted_flag = restricted is not False
    provenance = {"source": source, "restricted": restricted_flag, "origin_job_id": origin_job_id,
                  "upload_id": upload_id, "is_mock": is_mock}
    new_count = duplicate_count = unmapped = 0
    duplicates: list[dict] = []
    conflicts: list[dict] = []
    if check_cancelled:
        check_cancelled()
    for batch in _batches(records, provenance):
        if check_cancelled:
            check_cancelled()
        hashes = {rec["sequence_hash"] for rec, _ in batch}
        known = {row.sequence_hash: {"id": row.id, "accession": row.accession, "restricted": row.restricted}
                 for row in db.execute(select(table.c.id, table.c.sequence_hash, table.c.accession, table.c.restricted)
                     .where(table.c.run_id == run.id, table.c.sequence_hash.in_(hashes)))}
        pending: dict[str, dict] = {}
        promoted: set[int] = set()
        for rec, _ in batch:
            seq_hash, acc = rec["sequence_hash"], rec.get("accession")
            canonical = known.get(seq_hash) or pending.get(seq_hash)
            if canonical is not None:
                duplicate_count += 1
                if len(duplicates) < MAX_REPORTED_DUPLICATES:
                    duplicates.append({"accession": acc, "duplicate_of": canonical["accession"]})
                if "id" in canonical and (canonical["restricted"] is not False or restricted_flag):
                    if canonical["restricted"] is not True:
                        promoted.add(canonical["id"])
                    _sync_loaded(db, canonical["id"], restricted=True)
                continue
            for name, limit in _CANONICAL_LIMITS.items():
                value = rec.get(name)
                if value is not None and (not isinstance(value, str) or len(value) > limit):
                    raise CanonicalMetadataError(f"신규 서열의 {name} 값은 {limit}자 이하여야 합니다.")
            match = normalize_host(rec.get("host_raw"), rules, overrides)
            if match.rule in ("unmapped", "empty"):
                unmapped += 1
            pending[seq_hash] = {"run_id": run.id, "accession": acc, "source": source,
                "sequence": rec["sequence"], "sequence_hash": seq_hash, "host_raw": rec.get("host_raw"),
                "host_normalized": match.category, "host_match": match.rule, "country": rec.get("country"),
                "collection_date": rec.get("collection_date"), "restricted": restricted_flag, "is_mock": is_mock,
                "origin_job_id": origin_job_id, "upload_id": upload_id, "metadata_json": rec.get("metadata") or {}}
        accessions = {row["accession"] for row in pending.values() if row["accession"]}
        seen_accessions = set(db.scalars(select(table.c.accession).where(
            table.c.run_id == run.id, table.c.accession.in_(accessions)).distinct())) if accessions else set()
        for row in pending.values():
            acc = row["accession"]
            if acc:
                if acc in seen_accessions and len(conflicts) < 50:
                    conflicts.append({"accession": acc, "issue": "동일 accession에 다른 서열"})
                seen_accessions.add(acc)
        if promoted:
            db.execute(update(table).where(table.c.run_id == run.id, table.c.id.in_(promoted)).values(restricted=True))
        if pending:
            # RETURNING 순서에 기대지 않고 hash로 발생 ID를 연결한다.
            inserted = db.execute(insert(table).returning(table.c.sequence_hash, table.c.id, table.c.accession), list(pending.values()))
            for seq_hash, sequence_id, acc in inserted:
                known[seq_hash] = {"id": sequence_id, "accession": acc, "restricted": restricted_flag}
            new_count += len(pending)
        db.execute(insert(occurrence), [{"sequence_id": known[rec["sequence_hash"]]["id"], "evidence_json": evidence}
                                       for rec, evidence in batch])
        if check_cancelled:
            check_cancelled()
    return {"ingested": new_count, "duplicates": duplicate_count, "duplicate_examples": duplicates,
            "conflicts": conflicts, "unmapped_hosts": unmapped}


def renormalize_hosts(db: Session, run: AnalysisRun, only_key: Optional[str] = None) -> int:
    """서열 본체를 읽지 않고 숙주 필드만 스트리밍해 제한된 UPDATE 배치로 보정한다."""
    db.flush()
    rules, overrides = profile_host_rules(run), host_overrides(run)
    table = Sequence.metadata.tables[Sequence.__tablename__]
    statement = update(table).where(table.c.id == bindparam("_sequence_id")).values(
        host_normalized=bindparam("_category"), host_match=bindparam("_rule"))
    changed = 0
    pending: list[dict] = []

    def apply() -> None:
        if pending:
            db.execute(statement, pending)
            for row in pending:
                _sync_loaded(db, row["_sequence_id"], host_normalized=row["_category"], host_match=row["_rule"])
            pending.clear()

    rows = db.execute(select(table.c.id, table.c.host_raw, table.c.host_normalized, table.c.host_match)
        .where(table.c.run_id == run.id).order_by(table.c.id).execution_options(yield_per=INGEST_BATCH_ROWS))
    try:
        for sequence_id, raw, category, rule in rows:
            if only_key is not None and host_key(raw) != only_key:
                continue
            match = normalize_host(raw, rules, overrides)
            if category != match.category or rule != match.rule:
                pending.append({"_sequence_id": sequence_id, "_category": match.category, "_rule": match.rule})
                changed += 1
                if len(pending) >= INGEST_BATCH_ROWS:
                    apply()
        apply()
    finally:
        rows.close()
    return changed


def host_report(db: Session, run_id: int, q: str | None = None, max_groups: int = 500) -> List[Dict[str, Any]]:
    """원문 부분 문자열 검색 후 host_key로 집계한다. 검색 시 통계는 일치한 행에 한정된다."""
    if isinstance(max_groups, bool) or not isinstance(max_groups, int) or max_groups <= 0:
        raise ValueError("숙주 보고서의 그룹 한도는 양의 정수여야 합니다.")
    groups: Dict[str, Dict[str, Any]] = {}
    examples: Dict[str, set] = defaultdict(set)
    table = Sequence.metadata.tables[Sequence.__tablename__]
    query = select(table.c.host_raw, table.c.host_normalized, table.c.host_match, table.c.source).where(table.c.run_id == run_id)
    if q:
        literal = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(table.c.host_raw.ilike(f"%{literal}%", escape="\\"))
    rows = db.execute(query.order_by(table.c.id).execution_options(yield_per=INGEST_BATCH_ROWS))
    try:
        for raw, category, rule, source in rows:
            key = host_key(raw)
            if key not in groups:
                if len(groups) >= max_groups:
                    raise HostReportTooBroad("숙주 원문 종류가 많아 검색 조건이 필요합니다.")
                groups[key] = {"host_key": key, "count": 0, "category": category,
                               "rule": rule or "unmapped", "sources": set()}
            group = groups[key]
            group["count"] += 1
            group["sources"].add(source)
            if raw and len(examples[key]) < 3:
                examples[key].add(raw)
    finally:
        rows.close()
    priority = {"unmapped": 0, "empty": 1, "legacy": 2}
    report = [{**group, "examples": sorted(examples[key]), "sources": sorted(group["sources"])}
              for key, group in groups.items()]
    report.sort(key=lambda row: (priority.get(row["rule"], 3), -row["count"], row["host_key"]))
    return report
