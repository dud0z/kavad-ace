"""공개 1UBQ 복사 행으로 배치 적재·취소·숙주 조회의 메모리 경계를 검사한다."""
from collections.abc import Iterator
import gc
import hashlib
import math
import tracemalloc
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, insert, select
from sqlalchemy.orm import Session

from database import Base
from job_engine import JobCancelled, JobContext, JobError
from models import AnalysisRun, PathogenProfile, Project, Sequence, SequenceOccurrence
from services import sequences as service

# 서열은 공개 1UBQ 그대로 두고 DB 중복 키만 소프트웨어 부하 검사용으로 합성한다.
PUBLIC_1UBQ = "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG"


def record(index: int, **changes: Any) -> dict:
    return {"accession": f"PUBLIC-{index}", "sequence": PUBLIC_1UBQ,
            "sequence_hash": hashlib.sha256(f"소프트웨어 1UBQ 복사 키 {index}".encode()).hexdigest(),
            "host_raw": "Human", "country": "공개 벤치마크", "collection_date": "2026-01-01",
            "metadata": {"public_benchmark": "1UBQ", "copy_index": index}, **changes}


def make_run(db: Session) -> AnalysisRun:
    token = uuid4().hex
    profile = PathogenProfile(name=f"공개 배치 검증 {token}", code=f"BATCH-{token}", target_protein="Ubiquitin")
    db.add(profile)
    db.flush()
    project = Project(name="공개 1UBQ 배치 검증", pathogen_profile_id=profile.id)
    db.add(project)
    db.flush()
    run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
    db.add(run)
    db.commit()
    return run


@pytest.fixture
def batch_db() -> Iterator[tuple[Session, AnalysisRun]]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        yield db, make_run(db)
    engine.dispose()


def assert_dedup_contract(db: Session, run: AnalysisRun, monkeypatch, bounded_memory: bool) -> None:
    monkeypatch.setattr(service, "INGEST_BATCH_ROWS", 3)
    service.ingest_records(db, run, [record(-1, accession="OLD")], source="NCBI", restricted=False)
    loaded = db.scalars(select(Sequence).where(Sequence.run_id == run.id)).one()
    stats = service.ingest_records(db, run, [record(0, accession="SHARED"),
        record(0, accession="DUP-IN-BATCH", host_raw="중복 원문" * 100), record(1, accession="SHARED"),
        record(0, accession="DUP-ACROSS", country="원문" * 100),
        record(-1, accession="중복접수" * 40, collection_date="중복 날짜" * 20), record(2, accession="OLD")],
        source="GISAID", restricted=True, bounded_memory=bounded_memory)
    assert stats["ingested"] == 3 and stats["duplicates"] == 3 and stats["unmapped_hosts"] == 0
    assert stats["duplicate_examples"] == [{"accession": "DUP-IN-BATCH", "duplicate_of": "SHARED"},
        {"accession": "DUP-ACROSS", "duplicate_of": "SHARED"}, {"accession": "중복접수" * 40, "duplicate_of": "OLD"}]
    assert [row["accession"] for row in stats["conflicts"]] == ["SHARED", "OLD"]
    assert loaded.restricted is True and loaded not in db.dirty
    db.commit()
    canonical = db.scalars(select(Sequence).where(Sequence.run_id == run.id,
        Sequence.sequence_hash == record(0)["sequence_hash"])).one()
    assert canonical.accession == "SHARED" and canonical.source == "GISAID"
    assert canonical.host_raw == "Human" and canonical.country == "공개 벤치마크"
    occurrences = db.scalars(select(SequenceOccurrence.evidence_json).join(Sequence).where(Sequence.run_id == run.id)
        .order_by(SequenceOccurrence.id)).all()
    assert len(occurrences) == 7 and occurrences[2]["host_raw"] == "중복 원문" * 100
    assert occurrences[4]["country"] == "원문" * 100 and occurrences[5]["accession"] == "중복접수" * 40
    service.ingest_records(db, run, [record(-1)], source="NCBI", restricted=False)
    assert loaded.restricted is True


@pytest.mark.parametrize("bounded_memory", [False, True])
def test_batch_dedup_and_evidence_contract(batch_db, monkeypatch, bounded_memory):
    db, run = batch_db
    assert_dedup_contract(db, run, monkeypatch, bounded_memory)


def test_examples_and_conflicts_preserve_input_order_with_fixed_caps(batch_db):
    db, run = batch_db
    records = [record(index, accession="SAME", host_raw="아직 미매핑") for index in range(70)]
    records.extend(record(0, accession=f"DUP-{index}") for index in range(40))
    stats = service.ingest_records(db, run, records, source="NCBI", restricted=False)
    assert stats["ingested"] == 70 and stats["duplicates"] == 40 and stats["unmapped_hosts"] == 70
    assert len(stats["conflicts"]) == 50
    assert [row["accession"] for row in stats["duplicate_examples"]] == [f"DUP-{i}" for i in range(20)]


@pytest.mark.parametrize("name,limit", [("accession", 100), ("host_raw", 255), ("country", 100), ("collection_date", 50)])
def test_new_canonical_metadata_limits_are_explicit(batch_db, name, limit):
    db, run = batch_db
    with pytest.raises(ValueError, match=name):
        service.ingest_records(db, run, [record(0, **{name: "X" * (limit + 1)})], source="NCBI", restricted=False)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Sequence)) == 0


def assert_late_rollback(db: Session, run: AnalysisRun, monkeypatch, cancelled: bool) -> None:
    monkeypatch.setattr(service, "INGEST_BATCH_ROWS", 2)
    calls = 0

    def check() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            assert db.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 2
            raise JobCancelled()

    def failing_parser() -> Iterator[dict]:
        yield record(0)
        yield record(1)
        yield record(2)
        raise ValueError("늦게 발견한 파서 오류")

    with pytest.raises(JobCancelled if cancelled else ValueError):
        service.ingest_records(db, run, (record(i) for i in range(10)) if cancelled else failing_parser(),
            source="GISAID", restricted=True, check_cancelled=check if cancelled else None)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Sequence).where(Sequence.run_id == run.id)) == 0
    assert db.scalar(select(func.count()).select_from(SequenceOccurrence)) == 0
    if cancelled:
        assert calls == 3


@pytest.mark.parametrize("cancelled", [False, True])
def test_parser_failure_or_batch_cancellation_rolls_everything_back(batch_db, monkeypatch, cancelled):
    db, run = batch_db
    assert_late_rollback(db, run, monkeypatch, cancelled)


def assert_sql_batches(db: Session, run: AnalysisRun) -> None:
    engine = db.get_bind()
    statements: list[str] = []

    def capture(_conn, _cursor, sql, _params, _context, _many):
        statements.append(sql)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        stats = service.ingest_records(db, run, (record(i) for i in range(1025)), source="NCBI", restricted=False)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert stats["ingested"] == 1025
    assert len(statements) <= 2 + 5 * math.ceil(1025 / service.INGEST_BATCH_ROWS), len(statements)
    assert len(db.identity_map) <= 2 and not db.new and not db.dirty
    print({"ingest_rows": 1025, "sql_statements": len(statements), "batch_rows": service.INGEST_BATCH_ROWS})
    assert all("sequence.sequence," not in sql for sql in statements if sql.lstrip().upper().startswith("SELECT"))


def test_sql_calls_scale_with_batches_and_do_not_load_bodies(batch_db):
    assert_sql_batches(*batch_db)


def assert_flat_heap(db: Session, run: AnalysisRun) -> None:
    table = Sequence.metadata.tables[Sequence.__tablename__]
    for start in range(0, 8192, 256):
        db.execute(insert(table), [{"run_id": run.id, "sequence_hash": record(i)["sequence_hash"],
            "accession": f"PUBLIC-{i}", "source": "NCBI", "sequence": PUBLIC_1UBQ, "host_raw": "Human",
            "host_normalized": "Human", "host_match": "default", "restricted": False,
            "metadata_json": {"public_benchmark": "1UBQ", "padding": "고정 원문" * 200}}
            for i in range(start, start + 256)])
    db.commit()
    # 첫 SQL 컴파일·숙주 규칙 캐시는 비교 전에 준비한다.
    service.ingest_records(db, run, [record(0)], source="NCBI", restricted=False)
    db.rollback()
    peaks = []
    for count in (512, 8192):
        gc.collect()
        tracemalloc.start()
        try:
            stats = service.ingest_records(db, run, (record(i) for i in range(count)), source="NCBI", restricted=False)
            assert stats["duplicates"] == count and stats["ingested"] == 0
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
            db.rollback()
    assert peaks[1] <= peaks[0] + 3 * 1024 * 1024, {"small_peak": peaks[0], "large_peak": peaks[1]}
    print({"batch_heap_rows": [512, 8192], "python_peak_bytes": peaks})
    new_peaks = []
    for count in (512, 8192):
        new_run = make_run(db)
        gc.collect()
        tracemalloc.start()
        try:
            stats = service.ingest_records(db, new_run, (record(i) for i in range(count)), source="NCBI", restricted=False)
            assert stats["ingested"] == count and stats["duplicates"] == 0
            new_peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
            db.rollback()
    assert new_peaks[1] <= new_peaks[0] + 3 * 1024 * 1024, new_peaks
    print({"new_batch_heap_rows": [512, 8192], "python_peak_bytes": new_peaks})


def test_ingest_heap_does_not_follow_existing_run_size(batch_db):
    assert_flat_heap(*batch_db)


def test_serialized_byte_boundary_and_single_record_preservation(monkeypatch):
    monkeypatch.setattr(service, "INGEST_BATCH_BYTES", 1100)
    values = [record(i, metadata={"evidence": "원문" * 300}) for i in range(3)]
    batches = list(service._batches(values, {"source": "GISAID"}))
    assert [len(batch) for batch in batches] == [1, 1, 1]
    assert [batch[0][1]["metadata"] for batch in batches] == [value["metadata"] for value in values]


def assert_host_contract(db: Session, run: AnalysisRun, monkeypatch) -> None:
    values = [record(0, host_raw="Dairy-Cattle"), record(1, host_raw="DAIRY CATTLE "),
              record(2, host_raw="Human_100%"), record(3, host_raw="HumanX100Q"),
              record(4, host_raw="Path\\Human")]
    service.ingest_records(db, run, values, source="NCBI", restricted=False)
    with pytest.raises(service.HostReportTooBroad, match="검색 조건"):
        service.host_report(db, run.id, max_groups=2)
    dairy = service.host_report(db, run.id, q="dAiRy", max_groups=2)
    assert len(dairy) == 1 and dairy[0]["host_key"] == "dairy cattle" and dairy[0]["count"] == 2
    assert len(dairy[0]["examples"]) == 2 and dairy[0]["category"] == "Bovine"
    literal = service.host_report(db, run.id, q="Human_100%")
    assert len(literal) == 1 and literal[0]["examples"] == ["Human_100%"]
    assert service.host_report(db, run.id, q="\\")[0]["examples"] == ["Path\\Human"]
    assert service.host_report(db, run.id, q="없는 숙주") == []
    loaded = db.scalars(select(Sequence).where(Sequence.run_id == run.id, Sequence.accession == "PUBLIC-0")).one()
    run.parameters_json = {"host_overrides": {"dairy cattle": "Human"}}
    monkeypatch.setattr(service, "INGEST_BATCH_ROWS", 1)
    statements: list[str] = []
    buffered: list[int] = []
    server_cursors: list[bool] = []

    def capture(_conn, cursor, sql, params, context, many):
        statements.append(sql)
        if sql.lstrip().upper().startswith("UPDATE SEQUENCE"):
            buffered.append(len(params) if many else 1)
            assert len(db.dirty) == 0
        if sql.lstrip().upper().startswith("SELECT") and "host_raw" in sql:
            server_cursors.append(bool(getattr(cursor, "name", None)))

    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        assert service.renormalize_hosts(db, run, only_key="dairy cattle") == 2
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
    assert loaded.host_normalized == "Human" and loaded.host_match == "manual" and loaded not in db.dirty
    assert len(buffered) == 2 and max(buffered) == 1
    assert all("sequence.sequence," not in sql for sql in statements)
    if db.get_bind().dialect.name == "postgresql":
        assert server_cursors and all(server_cursors)
    assert service.renormalize_hosts(db, run) == 0


def test_host_search_group_cap_and_scalar_bulk_renormalization(batch_db, monkeypatch):
    db, run = batch_db
    assert_host_contract(db, run, monkeypatch)


def test_upload_keeps_canonical_field_rejection_visible(monkeypatch):
    from types import SimpleNamespace
    from services import upload_jobs

    def reject(_ctx):
        raise service.CanonicalMetadataError("신규 서열의 accession 값은 100자 이하여야 합니다.")

    async def inline(operation, *args):
        return operation(*args)

    monkeypatch.setattr(upload_jobs.asyncio, "to_thread", inline)
    ctx = cast(JobContext, SimpleNamespace(progress=lambda *_args: None))
    operation = upload_jobs._execute(ctx, reject, "적재")
    try:
        with pytest.raises(JobError, match="accession") as error:
            operation.send(None)
        assert error.value.code == "UPLOAD_METADATA_INVALID"
    finally:
        operation.close()


def test_byte_budget_splits_before_row_limit_without_dropping_evidence(monkeypatch):
    monkeypatch.setattr(service, "INGEST_BATCH_ROWS", 256)
    monkeypatch.setattr(service, "INGEST_BATCH_BYTES", 2000)
    values = [record(i, metadata={"evidence": "고정 원문" * 100}) for i in range(6)]
    batches = list(service._batches(values, {"source": "GISAID"}))
    assert all(len(batch) == 1 for batch in batches)
    assert sum(len(batch) for batch in batches) == 6
