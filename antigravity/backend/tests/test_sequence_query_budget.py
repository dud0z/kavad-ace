"""작은 공개 fixture로 조회 projection·SQL 집계·스트림 종료와 검색 예산을 검사한다."""
import asyncio
from pathlib import Path
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from config import settings
from database import Base
from models import AnalysisRun, PathogenProfile, Project, Sequence, UploadFile
from routers import sequence_pipeline as routes
from routers.profiles import load_default_profiles
from services.upload_sessions import sum_upload_reservations


@pytest.fixture
def query_case(tmp_path: Path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'query-budget.db').as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    closed = []
    statements = []

    class TrackedSession(Session):
        def close(self):
            closed.append(id(self))
            super().close()

    factory = sessionmaker(bind=engine, class_=TrackedSession)
    with factory() as db:
        db.add(PathogenProfile(id=1, name="조회 검사", code="QUERY-TEST", target_protein="공개 벤치마크"))
        db.add(Project(id=1, name="조회 검사", pathogen_profile_id=1))
        db.add(AnalysisRun(id=1, project_id=1, profile_snapshot_json={}))
        db.flush()
        public = load_default_profiles()[0]["cvv_config_json"]["sequence"]
        for index, host, category, rule, restricted in [
            (1, "literal%name", "Human", "default", False),
            (2, "literalXname", "Other/Unknown", "unmapped", False),
            (3, "another", "Other/Unknown", "empty", True),
        ]:
            db.add(Sequence(id=index, run_id=1, accession=f"PUBLIC-{index}", sequence=public,
                sequence_hash=str(index) * 64, source="GISAID" if restricted else "NCBI", host_raw=host,
                host_normalized=category, host_match=rule, restricted=restricted,
                metadata_json={"strain": "공개 표본", "unused_large_metadata": "일반 메타데이터"}, country="KR"))
        db.commit()
    closed.clear()

    def record(_connection, _cursor, statement, _parameters, context, _many):
        statements.append((statement, context.execution_options))

    def forbid_sequence_entity(_session, instance):
        if isinstance(instance, Sequence):
            pytest.fail("조회가 서열 ORM 전체 행을 적재했습니다.")

    event.listen(engine, "before_cursor_execute", record)
    event.listen(TrackedSession, "loaded_as_persistent", forbid_sequence_entity)
    monkeypatch.setattr(routes, "SessionLocal", factory)

    with factory() as request_db:
        yield request_db, closed, statements
    engine.dispose()


def test_sequence_list_uses_sql_length_and_small_projection(query_case):
    db, _, statements = query_case
    page = routes.list_sequences(1, offset=0, limit=2, db=db)
    assert page.total == 3 and len(page.items) == 2
    assert page.items[0].strain == "공개 표본" and page.items[0].length > 0
    sql = " ".join(statement.lower() for statement, _ in statements)
    assert "length(sequence.sequence)" in sql
    assert "sequence.sequence," not in sql and "sequence.sequence as" not in sql
    assert "sequence.metadata_json as" not in sql and "json_extract" in sql


def test_host_distribution_counts_and_distinct_are_aggregated_in_sql(query_case):
    db, _, statements = query_case
    data = routes.get_host_distribution(1, db=db)
    assert (data.total_count, data.unique_count, data.unmapped_count) == (3, 3, 2)
    assert [(item.category, item.count) for item in data.distribution] == [("Other/Unknown", 2), ("Human", 1)]
    sql = " ".join(statement.lower() for statement, _ in statements)
    assert "count(distinct(sequence.sequence_hash))" in sql
    assert "group by sequence.host_normalized" in sql
    assert "sequence.sequence," not in sql


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="실제 비동기 스트림과 스레드풀 수명은 Linux에서 검증한다.")
def test_csv_export_keeps_bom_header_order_and_excludes_restricted(query_case):
    db, closed, statements = query_case
    response = routes.export_sequences(1, format="csv", db=db)
    assert response.headers["X-Excluded-Restricted"] == "1"
    assert response.headers["Content-Disposition"] == 'attachment; filename="run_1_sequences.csv"'

    async def consume():
        return "".join([chunk async for chunk in response.body_iterator])

    body = asyncio.run(consume())
    assert body.startswith("\ufeffaccession,source,strain,host_raw,host_normalized,host_match,")
    assert body.index("PUBLIC-1") < body.index("PUBLIC-2") and "PUBLIC-3" not in body
    assert len(closed) == 1 and closed[0] != id(db)
    assert any(options.get("yield_per") == 256 and options.get("stream_results") for _, options in statements)
    assert all("sequence.sequence," not in statement.lower() for statement, _ in statements)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="실제 비동기 스트림과 스레드풀 수명은 Linux에서 검증한다.")
def test_fasta_disconnect_closes_the_independent_cursor_session(query_case):
    db, closed, _ = query_case
    response = routes.export_sequences(1, format="fasta", db=db)
    assert closed == []

    async def disconnect():
        first = await anext(response.body_iterator)
        assert first.startswith(">PUBLIC-1 host=Human country=KR date=\n")
        assert closed == []
        await response.body_iterator.aclose()

    asyncio.run(disconnect())
    assert len(closed) == 1 and closed[0] != id(db)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="실제 비동기 스트림과 스레드풀 수명은 Linux에서 검증한다.")
def test_restricted_only_export_has_no_fasta_payload(query_case):
    db, _, _ = query_case
    response = routes.export_sequences(1, format="fasta", source="GISAID", db=db)

    async def consume():
        return [chunk async for chunk in response.body_iterator]

    assert asyncio.run(consume()) == []
    assert response.headers["X-Excluded-Restricted"] == "1"


def test_host_report_budget_requires_literal_server_search(query_case, monkeypatch):
    db, _, _ = query_case
    monkeypatch.setattr(settings, "HOST_REPORT_MAX_GROUPS", 2)
    with pytest.raises(HTTPException) as error:
        routes.get_host_report(1, q=None, db=db)
    assert error.value.status_code == 422 and "검색어" in error.value.detail
    filtered = routes.get_host_report(1, q="literal%", db=db)
    assert len(filtered) == 1 and filtered[0]["examples"] == ["literal%name"]
    assert filtered[0]["count"] == 1


def test_host_report_rejects_queries_longer_than_contract(client):
    response = client.get("/api/runs/1/host-report", params={"q": "x" * 256})
    assert response.status_code == 422


def test_upload_reservation_totals_stream_only_transfer_numbers(query_case):
    db, _, statements = query_case
    for status, reserved, received in [("PENDING", 11 * 1024 ** 3, 3 * 1024 ** 3),
                                       ("VALIDATED", 1024 ** 2, 2 * 1024 ** 2), ("DISCARDED", 9 * 1024 ** 3, 0)]:
        db.add(UploadFile(run_id=1, type="GISAID", original_name="public.csv", saved_path="unused",
            sha256="", validation_status=status, validation_report_json={
                "transfer": {"reserved_bytes": reserved, "received_bytes": received},
                "preview_items": [{"metadata": "일반 합성 메타데이터" * 1000}]}))
    db.commit()
    statements.clear()
    assert sum_upload_reservations(db) == (11 * 1024 ** 3 + 1024 ** 2, 8 * 1024 ** 3, 2)
    sql = " ".join(statement.lower() for statement, _ in statements)
    assert sql.count("json_extract") == 4
    assert "select upload_file.validation_report_json " not in sql
