"""작은 일반 입력으로 전체 레코드 구성 전 읽기 경계를 검사한다."""
from io import StringIO
from typing import Any

import pytest

from adapters import gisaid_parser
from config import settings
from database import SessionLocal
from models import Sequence
from routers.profiles import load_default_profiles


def test_fasta_single_line_is_rejected_before_full_read(monkeypatch):
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", 32)
    source = StringIO(">public\n" + "X" * 10_000)
    with pytest.raises(ValueError, match="처리 예산"):
        list(gisaid_parser._iter_fasta(source))
    assert source.tell() <= len(">public\n") + 33


def test_fasta_wrapped_record_is_bounded_before_assembly(monkeypatch):
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", 32)
    source = StringIO(">public\n" + "XXXXXXXX\n" * 100)
    with pytest.raises(ValueError, match="처리 예산"):
        list(gisaid_parser._iter_fasta(source))
    assert source.tell() <= len(">public\n") + 33


def test_fasta_header_is_bounded_independently(monkeypatch):
    monkeypatch.setattr(settings, "GISAID_MAX_HEADER_CHARS", 16)
    source = StringIO(">" + "identifier" * 100 + "\nXXXXXXXXXXXXXXXXXXXX\n")
    with pytest.raises(ValueError, match="FASTA 헤더"):
        list(gisaid_parser._iter_fasta(source))
    assert source.tell() <= 17


@pytest.mark.parametrize("body", [
    'id,"' + "XXXXXXXX\n" * 100 + '",note\n',
    "id,XXXXXXXXXXXXXXXXXXXX," + "note," * 100,
])
def test_csv_logical_record_is_bounded_across_fields_and_newlines(monkeypatch, body):
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", 48)
    header = "accession,sequence,notes\n"
    source = StringIO(header + body)
    with pytest.raises(ValueError, match="처리 예산"):
        list(gisaid_parser._iter_tabular(source, "public.csv", []))
    # 제한된 표본 읽기 후 실제 파서는 한 레코드 예산만 읽는다.
    assert source.tell() <= len(header) + 49


def test_record_budget_resets_without_limiting_total_file(tmp_path, monkeypatch):
    sequence = load_default_profiles()[0]["cvv_config_json"]["sequence"]
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", len(sequence) + 1)
    path = tmp_path / "public.fasta"
    path.write_text("".join(f">public_{i}\n{sequence}\n" for i in range(100)), encoding="utf-8", newline="")
    report: dict[str, Any] = {}
    warnings: list[str] = []
    assert sum(1 for _ in gisaid_parser.iter_validated_file(path, path.name, report, warnings)) == 100
    assert report["valid_rows"] == 100
    assert not list(tmp_path.glob("gisaid-index-*"))


def test_exact_record_budget_without_final_newline_is_accepted(monkeypatch):
    sequence = load_default_profiles()[0]["cvv_config_json"]["sequence"]
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", len(sequence))
    records = list(gisaid_parser._iter_fasta(StringIO(f">public\n{sequence}")))
    assert len(records) == 1 and records[0]["sequence"] == sequence


def test_duplicate_index_budget_stops_growth_and_removes_temporary_files(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_text("sequence\n" + "".join(f"invalid_{row}\n" for row in range(500)), encoding="utf-8")
    report: dict[str, Any] = {}
    warnings: list[str] = []
    parsed = 0
    with pytest.raises(ValueError, match="임시 인덱스.*디스크 처리 예산"):
        for _ in gisaid_parser.iter_validated_file(path, path.name, report, warnings, max_index_bytes=4 * 4096):
            parsed += 1
    assert 0 < parsed < 500
    assert not list(tmp_path.glob("gisaid-index-*"))
    assert path.is_file()


def test_sufficient_duplicate_index_budget_preserves_report_and_warnings(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_text("sequence\n" + "".join(f"invalid_{row}\n" for row in range(100)), encoding="utf-8")
    expected_report: dict[str, Any] = {}
    expected_warnings: list[str] = []
    expected = list(gisaid_parser.iter_validated_file(path, path.name, expected_report, expected_warnings))
    report: dict[str, Any] = {}
    warnings: list[str] = []
    actual = list(gisaid_parser.iter_validated_file(path, path.name, report, warnings, max_index_bytes=64 * 1024))
    assert actual == expected
    assert report == expected_report
    assert warnings == expected_warnings
    assert report["warning_rows"] == report["total_rows"] == 100
    assert report["header_warning_count"] == 2
    assert not list(tmp_path.glob("gisaid-index-*"))


@pytest.mark.parametrize("budget", [0, -1, True, 1.5, 1])
def test_unusable_duplicate_index_budget_is_rejected_and_cleaned(tmp_path, budget):
    path = tmp_path / "invalid.csv"
    path.write_text("sequence\n!\n", encoding="utf-8")
    with pytest.raises(ValueError, match="임시 인덱스.*디스크 처리 예산"):
        list(gisaid_parser.iter_validated_file(path, path.name, {}, [], max_index_bytes=budget))
    assert not list(tmp_path.glob("gisaid-index-*"))


def _run(client):
    project = client.post("/api/projects", json={"name": "처리 예산 검증"}).json()
    return client.post(f"/api/projects/{project['id']}/runs", json={}).json()["id"]


def test_preview_keeps_metadata_and_commit_rechecks_current_policy(client, wait, monkeypatch):
    from tests.upload_helpers import upload_and_validate
    run_id = _run(client)
    sequence = load_default_profiles()[0]["cvv_config_json"]["sequence"]
    report = upload_and_validate(client, wait, run_id, "public.fasta", f">public\n{sequence}\n")
    assert all("sequence" not in row and row["length"] == len(sequence) for row in report["preview_items"])
    monkeypatch.setattr(settings, "GISAID_MAX_RECORD_CHARS", len(sequence) - 1)
    accepted = client.post(f"/api/runs/{run_id}/upload-sessions/{report['upload_id']}/commit")
    assert accepted.status_code == 200, accepted.text
    committed = wait(client, accepted.json()["job"]["job_id"])
    assert committed["status"] == "FAILED" and "처리 예산" in committed["error_message"]
    with SessionLocal() as db:
        assert db.query(Sequence).filter_by(run_id=run_id).count() == 0
