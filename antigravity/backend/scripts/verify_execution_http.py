"""격리 PG·Redis·Celery prefork·Popen의 실제 HTTP 흐름과 장애 회수를 검증한다."""
from __future__ import annotations

import argparse
import csv
from collections.abc import Iterator
from contextlib import contextmanager
import json
import logging
import os
import re
import signal
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from config import settings
from scripts import verify_upload_http as upload

WORKER_NAME = "celery@execution-worker"
ROOT = Path("/verification-storage/execution-verification")
PROBE_TYPE = "EXECUTION_NATIVE_PROBE"
MIB = 1024 * 1024
_HELD_OBSERVED: set[str] = set()


def _guard() -> str:
    url = make_url(settings.DATABASE_URL)
    if (os.environ.get("KAVAD_VERIFY_SCOPE") != "isolated-execution" or url.host != "postgres"
            or not (url.database or "").startswith("kavad_execution_check_")
            or settings.ADAPTER_MODE != "mock" or settings.STORAGE_DIR != Path("/verification-storage")):
        raise RuntimeError("전용 격리 실행 스택의 임시 PostgreSQL·mock 설정에서만 검증할 수 있습니다.")
    password = os.environ["KAVAD_EXECUTION_VERIFY_PASSWORD"]
    if len(password) < 32:
        raise RuntimeError("검증 전용 임시 비밀번호가 필요합니다.")
    ROOT.mkdir(parents=True, exist_ok=True)
    return password


def _checked(name: str, **details: Any) -> None:
    print(json.dumps({"passed": name, **details}, ensure_ascii=False), flush=True)


@contextmanager
def _client(password: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=upload.BASE_URL, timeout=10, trust_env=False) as client:
        session = upload._request(client, "POST", "/api/auth/login",
                                  json={"username": upload.USERNAME, "password": password}).json()
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        yield client


def _write(name: str, value: dict) -> None:
    temporary = ROOT / f"{name}.writing"
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(ROOT / f"{name}.json")


def _read(name: str) -> dict:
    return json.loads((ROOT / f"{name}.json").read_text(encoding="utf-8"))


def _snapshot(job_id: str) -> dict | None:
    from database import SessionLocal
    from models import Job, JobExecution, ResourceReservation
    with SessionLocal() as db:
        row = db.query(Job, JobExecution, ResourceReservation).join(JobExecution,
            JobExecution.job_id == Job.id).outerjoin(ResourceReservation,
            ResourceReservation.job_id == Job.id).filter(Job.id == job_id).one_or_none()
        if row is None:
            return None
        job, execution, reservation = row
        assert reservation is not None, "실행 시도의 자원 예약 행이 없습니다."
        resource = {"state": reservation.state, "ram_bytes": reservation.ram_bytes,
                    "attempt_token": reservation.attempt_token, "gpu_uuid": reservation.gpu_uuid,
                    "resolved_platform": reservation.resolved_platform,
                    "reserved_at": reservation.reserved_at.isoformat() if reservation.reserved_at else None,
                    "released_at": reservation.released_at.isoformat() if reservation.released_at else None}
        return {"job_id": job_id, "run_id": job.run_id, "job_type": job.job_type, "status": job.status,
                "error_class": job.error_class, "result": job.result_json, "token": execution.attempt_token,
                "state": execution.state, "worker": execution.worker_hostname,
                "worker_instance": execution.worker_instance, "identity": execution.identity_json,
                "limits": execution.limits_json, "observations": execution.result_json,
                "stop_reason": execution.stop_reason, "exit_code": execution.exit_code, "resource": resource}


def _assert_ledger() -> None:
    from database import SessionLocal
    from models import ResourceDevice, ResourcePool, ResourceReservation
    from services.resources import RESOURCE_LOCK
    with SessionLocal() as db:
        # 배정·종료와 같은 잠금으로 합계와 각 예약을 동일 시점에 비교한다.
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RESOURCE_LOCK})
        pool = db.get(ResourcePool, "default")
        assert pool is not None and pool.ram_capacity_bytes == 448 * MIB and pool.slot_capacity == 2
        held = db.query(ResourceReservation).filter_by(state="HELD").all()
        assert pool.ram_reserved_bytes == sum(item.ram_bytes for item in held)
        assert pool.slots_reserved == len(held)
        assert 0 <= pool.ram_reserved_bytes <= pool.ram_capacity_bytes
        assert 0 <= pool.slots_reserved <= pool.slot_capacity
        for device in db.query(ResourceDevice).all():
            assert device.reserved_slots == sum(item.gpu_uuid == device.uuid for item in held)


def _assert_resources(snapshot: dict) -> None:
    resource = snapshot["resource"]
    expected = "RELEASED" if snapshot["state"] == "EXITED" else "HELD"
    assert resource["state"] == expected, "실제 종료 확인과 예약 반환 상태가 일치하지 않습니다."
    assert resource["attempt_token"] == snapshot["token"]
    assert resource["ram_bytes"] == snapshot["limits"]["ram_limit_bytes"] == 224 * MIB
    assert resource["resolved_platform"] == snapshot["limits"]["resolved_platform"] == "CPU"
    assert resource["gpu_uuid"] is None and snapshot["limits"]["gpu_uuid"] is None
    assert resource["reserved_at"] is not None
    assert (resource["released_at"] is not None) is (expected == "RELEASED")
    if expected == "HELD":
        _HELD_OBSERVED.add(snapshot["job_id"])
    _assert_ledger()


def _wait_execution(job_id: str, state: str = "EXITED", timeout: float = 40, *, require_held: bool = False) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = _snapshot(job_id)
        if snapshot:
            _assert_resources(snapshot)
            if snapshot["state"] == state:
                if require_held:
                    assert job_id in _HELD_OBSERVED, "종료 전 HELD 예약을 관측하지 못했습니다."
                return snapshot
        time.sleep(0.05)
    raise AssertionError(f"실행 상태 확인 시간이 초과되었습니다: {job_id} / {state}")


def _assert_identity(snapshot: dict) -> None:
    identity = snapshot["identity"]
    assert snapshot["worker"] == WORKER_NAME and re.fullmatch(r"[a-f0-9]{32}", snapshot["token"])
    supervisor, runner = identity["supervisor"], identity["runner"]
    assert supervisor["pid"] != runner["pid"] and runner["ppid"] == supervisor["pid"]
    assert runner["sid"] == runner["pgid"] == runner["pid"]
    assert runner["host_boot_id"] == supervisor["host_boot_id"]
    assert runner["pid_namespace"] == supervisor["pid_namespace"]
    assert runner["start_ticks"] > 0 and supervisor["start_ticks"] > 0


def _assert_public_terminal(client: httpx.Client, snapshot: dict, status: str) -> None:
    visible = upload._request(client, "GET", f"/api/jobs/{snapshot['job_id']}").json()
    assert visible["status"] == status and visible["execution"]["state"] == "EXITED"
    assert visible["execution"]["termination_confirmed"] is True and visible["ended_at"]
    assert visible["result_committed"] is (status == "SUCCEEDED")


def _normal(password: str) -> None:
    from database import SessionLocal
    from models import JobExecution, UploadFile
    from services.upload_sessions import transfer
    upload.WORKER_NAME = WORKER_NAME
    original_wait = upload._wait_job

    def wait_released(client: httpx.Client, job_id: str) -> dict[str, Any]:
        _wait_execution(job_id, require_held=True)
        completed = original_wait(client, job_id)
        if completed["job_type"] == "UPLOAD_COMMIT":
            # EXITED 확정 뒤 별도 트랜잭션으로 수행하는 예약 반환도 관측한 뒤 A2 검사를 이어 간다.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with SessionLocal() as db:
                    source = db.get(UploadFile, completed["result_json"]["upload_id"])
                    if source is not None and transfer(source).get("reserved_bytes") == 0:
                        return completed
                time.sleep(0.05)
            raise AssertionError("실행 종료 후 5초 이내에 업로드 예약 반환을 관측하지 못했습니다.")
        return completed

    upload._wait_job = wait_released
    try:
        uploaded = upload._probe(password)
    finally:
        upload._wait_job = original_wait
    jobs = [uploaded["validation_job_id"], uploaded["commit_job_id"]]
    with _client(password) as client:
        profiles = upload._request(client, "GET", "/api/pathogen-profiles").json()
        profile = next(item for item in profiles if item["code"] == "H5N1")
        project = upload._request(client, "POST", "/api/projects", json={
            "name": "H5N1 격리 실행 검증", "pathogen_profile_id": profile["id"]}).json()
        run_id = upload._request(client, "POST", f"/api/projects/{project['id']}/runs", json={}).json()["id"]

        def submit(path: str, payload: dict) -> dict:
            accepted = upload._request(client, "POST", f"/api/runs/{run_id}/{path}", json=payload).json()
            job_id = accepted["job_id"]
            jobs.append(job_id)
            done = _wait_execution(job_id, require_held=True)
            assert done["status"] == "SUCCEEDED", f"정상 경로 실패: {done['job_type']} / {done['error_class']}"
            _assert_identity(done)
            _assert_public_terminal(client, done, "SUCCEEDED")
            _checked("실제 HTTP 정상 핸들러와 별도 Popen 종료 확인", job_type=done["job_type"])
            return done

        submit("ncbi-collect", {"max_results": 2})
        submit("alignment", {"max_sequences": 2, "engine": "builtin"})
        submit("structure-search", {"max_results": 1, "max_resolution": 3.5})
        candidates = upload._request(client, "GET", f"/api/runs/{run_id}/pdb-candidates").json()
        target = next(item for item in candidates if item["pdb_id"] in ("3S12", "3S13"))
        chain_id = target["metadata_json"]["chains"][0]["id"]
        submit("structures/select", {"structure_id": target["id"], "chain_id": chain_id})
        submit("structure-predict", {"sequence_source": "representative_chain", "num_models": 1, "num_recycles": 1})
        submit("tcell-predict", {"sequence_source": "profile_cvv", "alleles": ["HLA-A*02:01"]})
        submit("md-simulate", {"structure_source": "predicted", "duration_ns": 0.01})
        snapshots = []
        for job_id in jobs:
            snapshot = _wait_execution(job_id)
            _assert_identity(snapshot)
            _assert_public_terminal(client, snapshot, "SUCCEEDED")
            snapshots.append(snapshot)
        with SessionLocal() as db:
            assert db.query(JobExecution).filter(JobExecution.job_id.in_(jobs)).count() == 9
            assert db.scalar(text("SELECT revision FROM schema_revision WHERE singleton=true")) == "20261109_02"
        _d_large_declaration(client, int(uploaded["run_id"]))
        _d_query_and_export(client, int(run_id))
        legacy = _d_legacy_commit(client, uploaded)
    _write("normal", {"run_id": run_id, "jobs": snapshots, "extra_jobs": [legacy]})
    _checked("9종 HTTP 핸들러·HELD 예약·동일 RAM/토큰·EXITED 반환·풀 합계", count=len(jobs))



def _d_large_declaration(client: httpx.Client, run_id: int) -> None:
    from database import SessionLocal
    from models import UploadFile
    from services.upload_sessions import stage_path, transfer
    declared = 11 * 1024 ** 3
    prefix = f"/api/runs/{run_id}/upload-sessions"
    before = upload._request(client, "GET", "/api/admin/resources").json()["storage"]
    assert before["state"] == "KNOWN" and before["budget_bytes"] == 12 * 1024 ** 3
    requested = declared + before["index_budget_bytes"]
    assert (before["filesystem_free_bytes"] - before["min_free_bytes"] - before["outstanding_bytes"] >= requested), (
        "11 GiB 선언 예약을 검증할 실제 디스크 여유가 부족합니다. 실제 파일 전송 시험은 아닙니다.")
    created = upload._request(client, "POST", prefix,
        json={"original_name": "declaration-only-11gib.fasta", "size_bytes": declared}).json()
    upload_id = created["upload_id"]
    try:
        assert created["size_bytes"] == declared and created["received_bytes"] == 0 and created["status"] == "RECEIVING"
        viewed = upload._request(client, "GET", f"{prefix}/{upload_id}").json()
        assert viewed["size_bytes"] == declared and viewed["received_bytes"] == 0
        listed = upload._request(client, "GET", f"/api/runs/{run_id}/uploads").json()
        assert next(item for item in listed if item["id"] == upload_id)["size_bytes"] == declared
        current = upload._request(client, "GET", "/api/admin/resources").json()["storage"]
        assert current["reserved_bytes"] == before["reserved_bytes"] + requested
        assert current["reservation_count"] == before["reservation_count"] + 1
        assert current["outstanding_bytes"] == before["outstanding_bytes"] + requested
        with SessionLocal() as db:
            stored = db.get(UploadFile, upload_id)
            assert stored is not None and stored.size_bytes is None
            assert transfer(stored)["expected_bytes"] == declared and transfer(stored)["received_bytes"] == 0
            assert not stage_path(stored).exists(), "선언 세션이 실제 11 GiB 파일을 만들었습니다."
        upload._request(client, "POST", prefix, expected=507,
            json={"original_name": "over-staging-budget.fasta", "size_bytes": 2 * 1024 ** 3})
        rejected = upload._request(client, "GET", "/api/admin/resources").json()["storage"]
        assert rejected["reserved_bytes"] == current["reserved_bytes"]
        assert rejected["reservation_count"] == current["reservation_count"]
    finally:
        upload._request(client, "DELETE", f"/api/uploads/{upload_id}")
    discarded = upload._request(client, "GET", f"{prefix}/{upload_id}").json()
    assert discarded["status"] == "DISCARDED" and discarded["received_bytes"] == 0
    released = upload._request(client, "GET", "/api/admin/resources").json()["storage"]
    assert released["reserved_bytes"] == before["reserved_bytes"]
    assert released["reservation_count"] == before["reservation_count"]
    _checked("11 GiB 선언 세션 생성·조회·삭제와 설치 staging 예약 507", declared_bytes=declared,
             received_bytes=0, actual_file_transfer=False, storage_budget_bytes=before["budget_bytes"])


def _d_query_and_export(client: httpx.Client, run_id: int) -> None:
    from database import SessionLocal
    from models import Sequence
    from sqlalchemy import func, select
    with SessionLocal() as db:
        metadata = list(db.execute(select(Sequence.id, func.length(Sequence.sequence), Sequence.restricted)
            .where(Sequence.run_id == run_id)))
    lengths = {sequence_id: length for sequence_id, length, _restricted in metadata}
    page = upload._request(client, "GET", f"/api/runs/{run_id}/sequences", params={"limit": 500}).json()
    assert page["total"] == len(metadata) and len(page["items"]) == len(metadata)
    assert all(item["length"] == lengths[item["id"]] and "sequence" not in item and "metadata_json" not in item
               for item in page["items"])
    expected_public = sum(restricted is False for _sequence_id, _length, restricted in metadata)
    expected_length = sum(length for _sequence_id, length, restricted in metadata if restricted is False)
    excluded = len(metadata) - expected_public
    headers, amino_acids, pending = 0, 0, b""
    with client.stream("GET", f"/api/runs/{run_id}/sequences/export", params={"format": "fasta"}) as response:
        assert response.status_code == 200 and int(response.headers["X-Excluded-Restricted"]) == excluded
        for chunk in response.iter_bytes():
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if line.startswith(b">"):
                    headers += 1
                elif line.strip():
                    amino_acids += len(line.strip())
        assert not pending
    assert headers == expected_public and amino_acids == expected_length
    with client.stream("GET", f"/api/runs/{run_id}/sequences/export", params={"format": "csv"}) as response:
        assert response.status_code == 200 and int(response.headers["X-Excluded-Restricted"]) == excluded
        reader = csv.reader(response.iter_lines())
        fields = next(reader)
        fields[0] = fields[0].lstrip("\ufeff")
        assert "sequence" not in fields and fields[8] == "length"
        rows = size = 0
        for row in reader:
            rows += 1
            size += int(row[8])
        assert rows == expected_public and size == expected_length
    assert upload._request(client, "GET", f"/api/runs/{run_id}/host-report", params={"q": "%"}).json() == []
    _checked("HTTP 서열 목록 길이·본문 비노출·FASTA/CSV 스트림·restricted 제외", rows=len(metadata),
             public_rows=expected_public, excluded_restricted=excluded)



def _d_legacy_commit(client: httpx.Client, uploaded: dict) -> dict:
    from database import SessionLocal
    from models import SequenceOccurrence, UploadFile
    from services.upload_sessions import transfer
    run_id = int(uploaded["run_id"])
    before = upload._request(client, "GET", f"/api/runs/{run_id}/uploads").json()
    upload._request(client, "POST", f"/api/runs/{run_id}/uploads/gisaid", expected=410,
        headers={"Content-Type": "multipart/form-data; boundary=invalid-verification-boundary"},
        content=b"invalid multipart body without parts")
    assert len(upload._request(client, "GET", f"/api/runs/{run_id}/uploads").json()) == len(before)
    _checked("폐기 multipart 경로의 파싱 전 HTTP 410", malformed_multipart=True)
    with SessionLocal() as db:
        source = db.get(UploadFile, int(uploaded["upload_id"]))
        assert source is not None and source.validation_status == "COMMITTED"
        # 현재 공개 검증 원본의 작은 복사본으로 이전 버전의 VALIDATED 메타데이터를 재현한다.
        destination = settings.UPLOAD_STAGING_DIR / f"{uuid.uuid4().hex}.fasta"
        shutil.copyfile(Path(source.saved_path), destination)
        source_report = dict(source.validation_report_json or {})
        legacy = UploadFile(run_id=run_id, type="GISAID", original_name="legacy-validated-public.fasta",
            saved_path=str(destination), sha256=source.sha256, size_bytes=source.size_bytes, restricted=True,
            validation_status="VALIDATED", total_rows=source.total_rows, valid_rows=source.valid_rows,
            warning_rows=source.warning_rows, validation_report_json={
                key: value for key, value in source_report.items() if key not in ("transfer", "commit_result")})
        db.add(legacy)
        db.commit()
        legacy_id, expected_rows = legacy.id, legacy.valid_rows
        assert not transfer(legacy)
        occurrence_count = db.query(SequenceOccurrence).count()
    accepted = upload._request(client, "POST", f"/api/uploads/{legacy_id}/commit", expected=202).json()
    done = _wait_execution(accepted["job_id"], require_held=True)
    assert done["status"] == "SUCCEEDED" and done["job_type"] == "UPLOAD_COMMIT"
    assert done["result"]["imported_count"] == 0 and done["result"]["deduplicated_count"] == expected_rows
    _assert_identity(done)
    _assert_public_terminal(client, done, "SUCCEEDED")
    deadline = time.monotonic() + 5
    while True:
        with SessionLocal() as db:
            committed = db.get(UploadFile, legacy_id)
            assert committed and committed.validation_status == "COMMITTED"
            assert transfer(committed).get("legacy_compat") is True
            assert db.query(SequenceOccurrence).count() == occurrence_count + expected_rows
            released = transfer(committed).get("reserved_bytes") == 0
        if released:
            break
        if time.monotonic() >= deadline:
            raise AssertionError("이전 검증 원본의 종료 후 예약 반환 시간이 초과되었습니다.")
        time.sleep(0.05)
    upload._request(client, "POST", f"/api/uploads/{legacy_id}/commit", expected=409)
    _assert_cleanup(done, True)
    _write("d-legacy-commit", done)
    _checked("이전 VALIDATED 원본의 HTTP 202·워커 적재·evidence 보존·종료 후 예약 반환",
             legacy_fixture=True, input_bytes=uploaded["input_bytes"], preserved_occurrences=expected_rows)
    return done


def _seed(mode: str, run_id: int | None = None) -> str:
    from database import SessionLocal
    from job_engine import job_engine
    from models import Job, JobDispatch, utcnow
    from services.resources import add_request
    from tests import execution_registry  # noqa: F401
    job_id = f"J-EXECVERIFY-{uuid.uuid4().hex}"
    now = utcnow()
    with SessionLocal() as db:
        job = Job(id=job_id, run_id=run_id if run_id is not None else _read("normal")["run_id"], job_type=PROBE_TYPE,
                  status="QUEUED", progress=0, queued_at=now, params_json={"mode": mode}, result_json={})
        db.add(job)
        db.flush()
        add_request(db, job)
        db.add(JobDispatch(job_id=job_id, next_attempt_at=now))
        db.commit()
    job_engine.dispatch_pending(job_id)
    return job_id


def _wait_probe(job_id: str, count: int = 1) -> dict:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        snapshot = _snapshot(job_id)
        if (snapshot and snapshot["state"] == "RUNNING" and snapshot["result"].get("probe_started")
                and len(snapshot["identity"].get("tracked_descendants") or []) >= count):
            _assert_identity(snapshot)
            _assert_resources(snapshot)
            return snapshot
        time.sleep(0.1)
    raise AssertionError("고정 native 시험 프로세스가 실행되지 않았습니다.")


def _scratch(snapshot: dict) -> Path:
    return (settings.ARTIFACT_DIR / f"run_{snapshot['run_id']}" / snapshot["job_id"]
            / f"attempt_{snapshot['token']}" / "scratch")


def _assert_cleanup(snapshot: dict, expected: bool) -> None:
    deadline = time.monotonic() + 3
    while expected and _scratch(snapshot).exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _scratch(snapshot).exists() is not expected, "현재 시도 scratch의 회수 조건이 올바르지 않습니다."


def _budgets(password: str) -> None:
    from tasks import execute_job
    with _client(password) as client:
        for mode, expected in (("cpu", "RESOURCE_LIMIT_TIME"), ("memory", "RESOURCE_LIMIT_RAM")):
            job_id = _seed(mode)
            if mode == "cpu":
                running = _wait_probe(job_id)
                for _ in range(3):
                    execute_job.apply_async(args=[job_id], task_id=job_id)
            done = _wait_execution(job_id, require_held=True)
            _assert_identity(done)
            assert done["error_class"] == done["stop_reason"] == expected
            assert done["status"] == "FAILED"
            if mode == "cpu":
                assert done["token"] == running["token"]
                marker = ROOT / job_id / "pids.txt"
                assert len(marker.read_text().splitlines()) == 1, "중복 배송이 추가 실행기를 만들었습니다."
            else:
                assert done["observations"]["peak_rss_bytes"] > done["limits"]["ram_limit_bytes"]
            _assert_cleanup(done, True)
            _assert_public_terminal(client, done, "FAILED")
            _write(f"budget-{mode}", done)
            _checked("native 예산 초과·실제 종료·단일 토큰·scratch 회수", mode=mode, reason=expected)
        job_id = _seed("tree")
        running = _wait_probe(job_id, 3)
        upload._request(client, "POST", f"/api/jobs/{job_id}/cancel")
        done = _wait_execution(job_id)
        assert done["status"] == "CANCELLED" and done["stop_reason"] == "CANCELLED"
        assert done["token"] == running["token"]
        _assert_cleanup(done, True)
        _assert_public_terminal(client, done, "CANCELLED")
        _write("cancel-tree", done)
        _checked("HTTP 취소·TERM 무시 분리 세션 손자·KILL 회수")


def _new_probe_run(client: httpx.Client, name: str) -> int:
    profiles = upload._request(client, "GET", "/api/pathogen-profiles").json()
    profile = next(item for item in profiles if item["code"] == "H5N1")
    project = upload._request(client, "POST", "/api/projects", json={
        "name": name, "pathogen_profile_id": profile["id"]}).json()
    return int(upload._request(client, "POST", f"/api/projects/{project['id']}/runs", json={}).json()["id"])


def _prepare(phase: str, password: str) -> None:
    run_id = None
    if phase == "worker":
        # 미확인 실행의 동일 타입 활성 판정과 섞이지 않게 워커 장애는 별도 회차로 만든다.
        with _client(password) as client:
            run_id = _new_probe_run(client, "워커 컨테이너 재시작 격리 검증")
        for previous in ("normal", "fault-database"):
            if (ROOT / f"{previous}.json").exists():
                assert run_id != _read(previous)["run_id"]
    snapshot = _wait_probe(_seed("tree", run_id), 3)
    if phase == "worker":
        marker = ROOT / snapshot["job_id"] / "pids.txt"
        deadline = time.monotonic() + 2
        while len(marker.read_text().splitlines()) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(marker.read_text().splitlines()) == 3
    _assert_cleanup(snapshot, False)
    _write(f"fault-{phase}", snapshot)
    _checked("고정 장애 대상과 정확한 PID 신원 준비", phase=phase)
    if phase == "worker":
        _checked("워커 재시작 전 실행 신원 기록", job_id=snapshot["job_id"], attempt_token=snapshot["token"],
                 worker_instance=snapshot["worker_instance"],
                 pid_namespace=snapshot["identity"]["runner"]["pid_namespace"], run_id=snapshot["run_id"])


def _local_members(snapshot: dict) -> list[dict]:
    from services.process_identity import same_namespace
    _assert_identity(snapshot)
    identity = snapshot["identity"]
    assert same_namespace(identity["runner"]), "검증 대상과 현재 PID 네임스페이스가 다릅니다."
    return list(identity.get("tracked_descendants") or [identity["runner"]])


def _kill(phase: str) -> None:
    from services.process_identity import identity_alive, signal_process
    prepared = _read(f"fault-{phase}")
    current = _snapshot(prepared["job_id"])
    assert current and current["job_type"] == PROBE_TYPE and current["state"] == "RUNNING"
    assert current["token"] == prepared["token"]
    _local_members(current)
    assert identity_alive(current["identity"]["runner"]) is True
    target = current["identity"]["supervisor" if phase == "supervisor" else "runner"]
    assert identity_alive(target) is True
    assert signal_process(target, getattr(signal, "SIGKILL", 9))
    _checked("격리 워커 PID 네임스페이스의 정확한 시작 시각 대상 SIGKILL", phase=phase)


def _assert_stopped(snapshot: dict, timeout: float = 10) -> None:
    from services.process_identity import identity_alive
    members = _local_members(snapshot)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        states = [identity_alive(member) for member in members]
        assert all(state is not None for state in states)
        if not any(states):
            return
        time.sleep(0.1)
    raise AssertionError("관측된 작업 프로세스·손자의 종료가 확인되지 않았습니다.")


def _check_fault(password: str, phase: str) -> None:
    prepared = _read(f"fault-{phase}")
    _assert_resources(prepared)
    if phase in ("database", "worker"):
        from database import SessionLocal
        from job_engine import JobConflictError, job_engine
        from tasks import execute_job
        from tests import execution_registry  # noqa: F401
        done = _wait_execution(prepared["job_id"], "UNVERIFIED")
        expected_reasons = ("EXECUTION_CHECK_REQUIRED",) if phase == "worker" else (
            "CONTROL_UNAVAILABLE", "EXECUTION_CHECK_REQUIRED")
        assert done["stop_reason"] in expected_reasons
        assert done["token"] == prepared["token"]
        if phase == "worker":
            assert done["exit_code"] is None, "다른 네임스페이스의 실행 종료를 자동 확정했습니다."
        _assert_cleanup(done, False)
        with _client(password) as client:
            visible = upload._request(client, "GET", f"/api/jobs/{done['job_id']}").json()
            assert visible["status"] in ("RUNNING", "CANCEL_REQUESTED")
            assert visible["execution"]["termination_confirmed"] is False and visible["ended_at"] is None
            assert visible["execution"]["state"] == "UNVERIFIED"
        with SessionLocal() as db:
            try:
                job_engine.enqueue(db, done["run_id"], PROBE_TYPE, {"mode": "wait"})
            except JobConflictError as exc:
                assert exc.active_job_id == done["job_id"]
            else:
                raise AssertionError("미확인 실행이 있는 회차의 동일 타입 재제출을 허용했습니다.")
        if phase == "worker":
            _redeliver_and_wait(done["job_id"])
        else:
            execute_job.apply_async(args=[done["job_id"]], task_id=done["job_id"])
            time.sleep(0.5)
        unchanged = _snapshot(done["job_id"])
        assert unchanged and unchanged["state"] == "UNVERIFIED" and unchanged["token"] == done["token"]
        _assert_resources(unchanged)
        if phase == "worker":
            _check_new_worker(password, prepared, unchanged)
        else:
            _checked("DB 정지 중 로컬 종료·복구 후 UNVERIFIED·활성 차단·scratch 보존")
    else:
        done = _wait_execution(prepared["job_id"])
        assert done["status"] == "FAILED"
        assert done["error_class"] == ("WORKER_LOST" if phase == "supervisor" else "PROCESS_EXIT")
        assert done["token"] == prepared["token"]
        if phase == "child":
            assert done["exit_code"] == -getattr(signal, "SIGKILL", 9)
        _assert_cleanup(done, True)
        with _client(password) as client:
            _assert_public_terminal(client, done, "FAILED")
        _checked("실제 SIGKILL 후 guardian·감독자 회수와 검증된 종료", phase=phase)
    _write(f"fault-{phase}", done)


def _redeliver_and_wait(job_id: str) -> None:
    from celery_app import celery_app
    from tasks import execute_job
    inspector = celery_app.control.inspect(destination=[WORKER_NAME], timeout=1)

    def accepted_count() -> int:
        response = inspector.stats() or {}
        assert WORKER_NAME in response, "재시작한 워커가 제어 조회에 응답하지 않았습니다."
        return int((response[WORKER_NAME].get("total") or {}).get("kavad.execute_job", 0))

    before = accepted_count()
    execute_job.apply_async(args=[job_id], task_id=job_id)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        accepted = accepted_count() > before
        active = inspector.active() or {}
        if accepted and WORKER_NAME in active and all(task.get("id") != job_id for task in active[WORKER_NAME]):
            return
        time.sleep(0.1)
    raise AssertionError("재시작한 워커의 동일 작업 재배송 처리를 확인하지 못했습니다.")


def _check_new_worker(password: str, prepared: dict, unchanged: dict) -> None:
    old_namespace = prepared["identity"]["runner"]["pid_namespace"]
    assert unchanged["identity"]["runner"]["pid_namespace"] == old_namespace
    _assert_cleanup(unchanged, False)
    with _client(password) as client:
        run_id = _new_probe_run(client, "재시작 워커의 새 실행 신원 검증")
        assert run_id != prepared["run_id"]
        replacement_id = _seed("wait", run_id)
        replacement = _wait_probe(replacement_id)
        _checked("재시작 워커의 새 실행 신원 관측", worker_instance=replacement["worker_instance"],
                 pid_namespace=replacement["identity"]["runner"]["pid_namespace"])
        assert replacement["worker_instance"] != prepared["worker_instance"]
        new_namespace = replacement["identity"]["runner"]["pid_namespace"]
        assert replacement["token"] != prepared["token"]
        upload._request(client, "POST", f"/api/jobs/{replacement_id}/cancel")
        stopped = _wait_execution(replacement_id)
        assert stopped["status"] == "CANCELLED"
        _assert_resources(stopped)
        _assert_cleanup(stopped, True)
        _assert_public_terminal(client, stopped, "CANCELLED")
        # 재시작 뒤 PID 조회를 옛 실행의 종료 증거로 쓰지 않는다. 앱은 미확인을 유지한다.
        visible = upload._request(client, "GET", f"/api/jobs/{prepared['job_id']}").json()
        assert visible["status"] in ("RUNNING", "CANCEL_REQUESTED") and visible["ended_at"] is None
        assert visible["execution"]["state"] == "UNVERIFIED" and visible["execution"]["termination_confirmed"] is False
    marker = ROOT / prepared["job_id"] / "pids.txt"
    assert len(marker.read_text().splitlines()) == 3, "재배송이 새 실행기를 생성했습니다."
    # 옛 미확인 예약 224 MiB만 남아 다음 DB 장애 작업에 정확히 한 슬롯이 열린다.
    _assert_resources(unchanged)
    from database import SessionLocal
    from models import ResourcePool
    with SessionLocal() as db:
        pool = db.get(ResourcePool, "default")
        assert pool and pool.ram_reserved_bytes == 224 * MIB and pool.slots_reserved == 1
    _write("worker-replacement", stopped)
    _checked("워커 재시작 후 새 신원·옛 실행 UNVERIFIED·동일 토큰 재배송·중복 차단·scratch 보존",
             old_worker_instance=prepared["worker_instance"], new_worker_instance=replacement["worker_instance"],
             old_pid_namespace=old_namespace, new_pid_namespace=new_namespace,
             pid_namespace_reused=old_namespace == new_namespace,
             application_termination_confirmed=False, replacement_cancelled=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="격리 prefork 실행·native 자원·장애 검증")
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--normal", action="store_true")
    parser.add_argument("--budgets", action="store_true")
    parser.add_argument("--prepare", choices=("supervisor", "child", "database", "worker"))
    parser.add_argument("--kill", choices=("supervisor", "child"))
    parser.add_argument("--check", choices=("supervisor", "child", "database", "worker"))
    parser.add_argument("--assert-stopped", choices=("supervisor", "child", "database", "normal", "budgets"))
    args = parser.parse_args()
    password = _guard()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.initialize:
        upload._initialize(password)
    elif args.normal:
        _normal(password)
    elif args.budgets:
        _budgets(password)
    elif args.prepare:
        _prepare(args.prepare, password)
    elif args.kill:
        _kill(args.kill)
    elif args.check:
        _check_fault(password, args.check)
    elif args.assert_stopped:
        phase = args.assert_stopped
        normal = _read("normal") if phase == "normal" else {}
        snapshots = ([*normal["jobs"], *normal.get("extra_jobs", [])] if phase == "normal" else
                     [_read("budget-cpu"), _read("budget-memory"), _read("cancel-tree")] if phase == "budgets" else
                     [_read(f"fault-{phase}")])
        for snapshot in snapshots:
            _assert_stopped(snapshot)
        _checked("워커 네임스페이스에서 실제 프로세스 부재 확인", phase=phase, count=len(snapshots))
    else:
        parser.error("하나의 격리 검증 단계를 지정해야 합니다.")


if __name__ == "__main__":
    main()
