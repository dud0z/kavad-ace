"""공개 벤치마크와 작은 스트림으로 대용량 경로·경계값을 검증한다."""
from pathlib import Path
from typing import Any

import pytest

from adapters import gisaid_parser
from config import settings
from database import SessionLocal
from models import SequenceOccurrence, UploadFile
from routers.profiles import load_default_profiles
from starlette.requests import Request
from tests.upload_helpers import upload_and_validate, commit_validated


def public_sequence():
    return load_default_profiles()[0]["cvv_config_json"]["sequence"]


def new_run(client):
    project = client.post("/api/projects", json={"name": "대용량 업로드 화면 검증"}).json()
    response = client.post(f"/api/projects/{project['id']}/runs", json={})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_legacy_multipart_is_rejected_before_form_parsing(client, monkeypatch):
    async def forbidden_form(*_args, **_kwargs):
        pytest.fail("폐기된 경로에서 multipart 본문을 파싱했습니다.")
    monkeypatch.setattr(Request, "form", forbidden_form)
    response = client.post(f"/api/runs/{new_run(client)}/uploads/gisaid", content=b"ignored-body",
                           headers={"Content-Type": "multipart/form-data; boundary=not-parsed"})
    assert response.status_code == 410
    assert "청크 전송" in response.json()["detail"]


@pytest.mark.parametrize("filename,encoding", [("public.csv", "cp949"), ("public.tsv", "utf-8-sig"), ("public.fasta", "utf-8")])
def test_streamed_parser_preserves_existing_validation(tmp_path, filename, encoding):
    seq = public_sequence()
    delimiter = "\t" if filename.endswith("tsv") else ","
    text = f">PUBLIC_1|공개 기준|2026-11-06|chicken\n{seq}\n>PUBLIC_2\n{seq}\n>invalid\n!\n" if filename.endswith("fasta") else (
        delimiter.join(["accession", "host", "sequence"]) + "\n" + delimiter.join(["PUBLIC_1", "공개 표본", seq]) + "\n"
        + delimiter.join(["PUBLIC_2", "chicken", seq]) + "\n" + delimiter.join(["invalid", "", "!"]) + "\n")
    content = text.encode(encoding)
    path = tmp_path / filename
    path.write_bytes(content)
    expected, expected_report, expected_warnings = gisaid_parser.parse_and_validate(content, filename)
    report: dict[str, Any] = {}
    warnings: list[str] = []
    assert list(gisaid_parser.iter_validated_file(path, filename, report, warnings)) == expected
    assert {key: report[key] for key in expected_report} == expected_report
    assert warnings == expected_warnings
    assert report["warning_rows"] == 2
    assert report["header_warning_count"] == int(encoding == "cp949")
    assert not list(tmp_path.glob("gisaid-index-*"))


def test_warning_samples_are_bounded_and_totals_are_complete(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_text("sequence\n" + "!\n" * 600, encoding="utf-8")
    report: dict[str, Any] = {}
    warnings: list[str] = []
    assert sum(1 for _ in gisaid_parser.iter_validated_file(path, path.name, report, warnings)) == 600
    assert report["invalid_rows"] == 600 and report["warning_rows"] == 600
    assert report["header_warning_count"] == 2
    assert len(warnings) == 500


def test_streamed_upload_commit_and_duplicate_counts(client, wait, monkeypatch):
    run_id = new_run(client)
    original_read = Path.read_bytes
    def no_full_read(path):
        if path.parent.resolve() == settings.UPLOAD_STAGING_DIR.resolve():
            raise AssertionError("대용량 업로드 입력의 전체 파일 읽기 금지")
        return original_read(path)
    monkeypatch.setattr(Path, "read_bytes", no_full_read)
    content = "accession,host,sequence\n" + "\n".join(f"PUBLIC_{index},chicken,{public_sequence()}" for index in range(205))
    report = upload_and_validate(client, wait, run_id, "public.csv", content)
    assert report["valid_rows"] == 205 and len(report["preview_items"]) == 30
    result = commit_validated(client, wait, run_id, report["upload_id"])
    assert result["imported_count"] == 1 and result["deduplicated_count"] == 204
    with SessionLocal() as db:
        assert db.query(SequenceOccurrence).filter(SequenceOccurrence.evidence_json["upload_id"].as_integer() == report["upload_id"]).count() == 205
    assert client.post(f"/api/uploads/{report['upload_id']}/commit").status_code == 409


def test_installation_reservation_and_empty_upload_do_not_leave_files(client, monkeypatch):
    run_id = new_run(client)
    previous = set(settings.UPLOAD_STAGING_DIR.iterdir())
    monkeypatch.setattr(settings, "UPLOAD_STAGING_BUDGET_MB", 1)
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": "large.csv", "size_bytes": 2 * 1024 ** 2})
    assert response.status_code == 507
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": "empty.csv", "size_bytes": 0})
    assert response.status_code == 422
    assert set(settings.UPLOAD_STAGING_DIR.iterdir()) == previous


def test_over_ten_gb_declaration_fits_schema_without_transmitting_content(client, monkeypatch):
    """실제 대형 파일을 전송하지 않고 11GiB 선언 크기의 저장 정책만 검증한다."""
    run_id = new_run(client)
    size = 11 * 1024 ** 3
    from types import SimpleNamespace
    from services import upload_sessions
    monkeypatch.setattr(upload_sessions.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024 ** 3))
    monkeypatch.setattr(settings, "UPLOAD_STAGING_BUDGET_MB", 64 * 1024)
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": "public.fasta", "size_bytes": size})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["size_bytes"] == size
    with SessionLocal() as db:
        upload = db.get(UploadFile, report["upload_id"])
        assert upload is not None
        assert upload.size_bytes is None
        assert upload.validation_report_json["size_bytes"] == size
        assert upload_sessions.transfer(upload)["reserved_bytes"] == size + settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2
    assert client.get(f"/api/runs/{run_id}/uploads").json()[0]["size_bytes"] == size
    assert "gisaid_max_upload_mb" not in client.get("/api/health").json()
    assert "max_upload_mb" in client.get("/api/health").json()
    assert client.delete(f"/api/uploads/{report['upload_id']}").status_code == 200
