"""백업 SQL의 실제 세션 거부 조건을 작은 일반 메타데이터로 검증한다."""
import json
from pathlib import Path
import re
import sqlite3

import pytest


@pytest.mark.parametrize("status,checksum,state,rejected", [
    ("PENDING", "", "RECEIVING", True),
    ("PENDING", "a" * 64, "RECEIVING", True),
    ("PENDING", "a" * 64, "SEALED", True),
    ("FAILED", "", "FAILED", True),
    ("FAILED", None, "FAILED", True),
    ("VALIDATED", "", None, True),
    ("DISCARDED", "", "RECEIVING", False),
    ("DISCARDED", None, "FAILED", False),
    ("VALIDATED", "a" * 64, "COMPLETE", False),
    ("COMMITTED", "a" * 64, None, False),
    ("FAILED", "a" * 64, None, False),
    ("PENDING", "a" * 64, None, False),
])
def test_backup_gate_refuses_unfinished_transfer_until_completion_or_discard(status, checksum, state, rejected):
    sql = (Path(__file__).resolve().parents[3] / "scripts" / "backup_snapshot.sql").read_text(encoding="utf-8")
    # JSON 접근·DISTINCT FROM은 두 DB에서 지원한다. 운영 SQL의 조건을 그대로 실행한다.
    gate = re.search(r"IF EXISTS \(\s*(SELECT 1 FROM upload_file.*?)\n    \) THEN", sql, re.DOTALL)
    assert gate is not None
    report = {"transfer": {"state": state}} if state is not None else {}
    with sqlite3.connect(":memory:") as database:
        database.execute("CREATE TABLE upload_file (validation_status TEXT, sha256 TEXT, validation_report_json TEXT)")
        database.execute("INSERT INTO upload_file VALUES (?, ?, ?)", (status, checksum, json.dumps(report)))
        assert bool(database.execute(gate[1]).fetchone()) is rejected
