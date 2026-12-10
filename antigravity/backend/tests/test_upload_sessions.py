"""실제 파일은 작은 공개 fixture만 사용하여 전송·저장 경계를 검증한다."""
import asyncio
import errno
import hashlib
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session
from starlette.requests import Request

from config import settings
from database import SessionLocal
from models import Job, JobDispatch, SequenceOccurrence, UploadFile, utcnow
from job_engine import JobContext, job_engine
from routers.profiles import load_default_profiles
from routers.upload_sessions import upload_chunk
from services import upload_sessions as sessions
from tasks import execute_job


def _run(client):
    project = client.post("/api/projects", json={"name": "전송 세션 검증"}).json()
    return client.post(f"/api/projects/{project['id']}/runs", json={}).json()["id"]


def _new(client, run_id, body=None, size=None):
    content = body if body is not None else f">1UBQ\n{load_default_profiles()[0]['cvv_config_json']['sequence']}\n".encode()
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": "public.fasta", "size_bytes": len(content) if size is None else size})
    assert response.status_code == 200, response.text
    upload_id = response.json()["upload_id"]
    return f"/api/runs/{run_id}/upload-sessions/{upload_id}", response.json(), content


def test_stream_session_validates_imports_and_restores_without_duplicate_history(client, wait, monkeypatch):
    run_id = _run(client)
    base, session, content = _new(client, run_id)
    monkeypatch.setattr(Request, "body", lambda _self: pytest.fail("전체 본문 읽기 금지"))
    cut = len(content) // 2
    first = client.put(base + "/chunk?offset=0", content=content[:cut])
    assert first.status_code == 200, first.text
    assert first.json()["received_bytes"] == cut and first.json()["sha256"] is None
    lost = client.put(base + "/chunk?offset=0", content=content[:cut])
    assert lost.status_code == 409 and lost.json()["detail"]["received_bytes"] == cut
    assert client.get(base).json()["received_bytes"] == cut
    assert client.put(base + f"/chunk?offset={cut}", content=content[cut:]).status_code == 200
    # json 요청 본문은 다른 API에서도 쓰므로 청크 검사가 끝나면 대체를 해제한다.
    monkeypatch.undo()
    started = client.post(base + "/finish")
    assert started.status_code == 200, started.text
    assert wait(client, started.json()["job"]["job_id"])["status"] == "SUCCEEDED"
    validated = client.get(base).json()
    assert validated["status"] == "VALIDATED" and validated["report"]["valid_rows"] == 1
    assert validated["sha256"] == hashlib.sha256(content).hexdigest()
    assert client.put(base + f"/chunk?offset={len(content)}", content=b"x").status_code == 409
    assert client.post(f"/api/uploads/{session['upload_id']}/commit").status_code == 409
    accepted = client.post(base + "/commit")
    assert accepted.status_code == 200, accepted.text
    assert wait(client, accepted.json()["job"]["job_id"])["status"] == "SUCCEEDED"
    assert client.get(base).json()["status"] == "COMMITTED"
    assert client.post(base + "/commit").json()["status"] == "COMMITTED"
    with SessionLocal() as db:
        upload = db.get(UploadFile, session["upload_id"])
        assert upload is not None and sessions.stage_path(upload).exists()
        assert sessions.transfer(upload)["reserved_bytes"] == 0
        assert db.query(SequenceOccurrence).filter(SequenceOccurrence.evidence_json["upload_id"].as_integer() == upload.id).count() == 1


def test_chunk_actual_count_offsets_tail_recovery_and_short_file(client, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_CHUNK_BYTES", 4)
    base, session, _ = _new(client, _run(client), body=b"12345678")
    assert client.put(base + "/chunk?offset=0", content=b"12345").status_code == 413
    assert client.get(base).json()["received_bytes"] == 0
    assert client.put(base + "/chunk?offset=0", content=b"1234").status_code == 200
    assert client.post(base + "/finish").status_code == 409
    with SessionLocal() as db:
        upload = db.get(UploadFile, session["upload_id"])
        assert upload is not None
        path = sessions.stage_path(upload)
        with path.open("ab") as target:
            target.write(b"unconfirmed")
    assert client.put(base + "/chunk?offset=4", content=b"5678").status_code == 200
    assert path.read_bytes() == b"12345678"
    path.write_bytes(b"12")
    assert client.put(base + "/chunk?offset=8", content=b"9").status_code == 409
    assert client.get(base).json()["received_bytes"] == 8


def test_session_binding_size_metadata_and_no_client_identity(client, monkeypatch):
    run_id, other_run = _run(client), _run(client)
    monkeypatch.setattr(sessions.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024 ** 3))
    _, created, _ = _new(client, run_id, size=3 * 1024 ** 3)
    base = f"/api/runs/{other_run}/upload-sessions/{created['upload_id']}"
    assert client.get(base).status_code == 404
    assert client.put(base + "/chunk?offset=0", content=b"x").status_code == 404
    assert client.post(base + "/finish").status_code == 404
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and upload.size_bytes is None
        assert upload.uploaded_by_user_id is not None
        assert upload.validation_report_json["size_bytes"] == 3 * 1024 ** 3
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 200


def test_display_filename_preserves_resume_identity_without_using_it_as_path(client):
    run_id = _run(client)
    name = "공개 샘플 1UBQ.fasta"
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": name, "size_bytes": 4})
    assert response.status_code == 200 and response.json()["original_name"] == name
    with SessionLocal() as db:
        upload = db.get(UploadFile, response.json()["upload_id"])
        assert upload is not None and name not in str(sessions.stage_path(upload))


def test_disk_admission_write_failure_and_reservation_release(client, monkeypatch):
    run_id = _run(client)
    monkeypatch.setattr(sessions.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    response = client.post(f"/api/runs/{run_id}/upload-sessions", json={"original_name": "public.fasta", "size_bytes": 12})
    assert response.status_code == 507
    monkeypatch.setattr(sessions.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024 ** 3))
    base, created, _ = _new(client, run_id, body=b"1234")
    monkeypatch.setattr(sessions.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    assert client.put(base + "/chunk?offset=0", content=b"1234").status_code == 507
    assert client.get(base).json()["received_bytes"] == 0
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 200
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.transfer(upload)["reserved_bytes"] == 0


def test_active_delivery_blocks_discard_duplicate_and_retry_until_cancelled(client, monkeypatch):
    base, created, content = _new(client, _run(client))
    monkeypatch.setattr(execute_job, "apply_async", lambda **_kwargs: None)
    assert client.put(base + "/chunk?offset=0", content=content).status_code == 200
    accepted = client.post(base + "/finish")
    assert accepted.status_code == 200 and accepted.json()["job"]["status"] == "QUEUED"
    assert client.post(base + "/finish").status_code == 409
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 409
    job_id = accepted.json()["job"]["job_id"]
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    assert client.get(base).json()["job"]["status"] == "CANCELLED"
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 200
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409


def test_broker_failure_preserves_source_and_retries_same_delivery(client, monkeypatch):
    base, created, content = _new(client, _run(client))
    def unavailable(**_kwargs):
        raise RuntimeError("검증용 큐 실패")
    monkeypatch.setattr(execute_job, "apply_async", unavailable)
    assert client.put(base + "/chunk?offset=0", content=content).status_code == 200
    failed = client.post(base + "/finish")
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "VALIDATING" and failed.json()["job"]["status"] == "QUEUED"
    assert "자동" in failed.json()["error"]
    job_id = failed.json()["job"]["job_id"]
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.stage_path(upload).read_bytes() == content
        assert sessions.transfer(upload)["reserved_bytes"] > 0
        entry = db.get(JobDispatch, job_id)
        assert entry is not None and entry.sent_at is None
        entry.next_attempt_at = utcnow()
        db.commit()
    monkeypatch.setattr(execute_job, "apply_async", lambda **_kwargs: None)
    assert client.post(base + "/finish").status_code == 409
    assert job_engine.dispatch_pending(job_id) == 1
    assert client.get(base).json()["job"]["job_id"] == job_id
    # 종료되지 않은 테스트용 배송도 명시적으로 취소하고 입력을 폐기한다.
    job_id = client.get(base).json()["job"]["job_id"]
    client.post(f"/api/jobs/{job_id}/cancel")
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 200


def test_stream_route_keeps_csrf_and_origin_checks_before_writes(client):
    base, created, _ = _new(client, _run(client), body=b"1234")
    assert client.put(base + "/chunk?offset=0", content=b"1234", headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.put(base + "/chunk?offset=0", content=b"1234", headers={"Origin": "https://untrusted.invalid"}).status_code == 403
    assert client.get(base).json()["received_bytes"] == 0
    assert client.delete(f"/api/uploads/{created['upload_id']}").status_code == 200


def test_legacy_multipart_is_gone_even_when_staging_is_full(client, monkeypatch):
    run_id = _run(client)
    monkeypatch.setattr(settings, "UPLOAD_STAGING_BUDGET_MB", 1)
    response = client.post(f"/api/runs/{run_id}/uploads/gisaid", content=b"ignored")
    assert response.status_code == 410


def test_previous_version_validated_upload_is_committed_by_worker(client, wait):
    run_id = _run(client)
    base, created, content = _new(client, run_id)
    assert client.put(base + "/chunk?offset=0", content=content).status_code == 200
    validation = client.post(base + "/finish").json()["job"]["job_id"]
    assert wait(client, validation)["status"] == "SUCCEEDED"
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None
        # A2 이전 DB와 같은 유효 해시·검증 상태를 유지하고 세션 메타데이터만 제거한다.
        upload.validation_report_json = {key: value for key, value in upload.validation_report_json.items() if key != "transfer"}
        db.commit()
    response = client.post(f"/api/uploads/{created['upload_id']}/commit")
    assert response.status_code == 202, response.text
    result = wait(client, response.json()["job_id"])
    assert result["status"] == "SUCCEEDED" and result["result_json"]["imported_count"] == 1
    restored = client.get(base).json()
    assert restored["status"] == "COMMITTED" and restored["job"]["status"] == "SUCCEEDED"
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.transfer(upload)["reserved_bytes"] == 0


def test_commit_retains_reservation_until_verified_exit_and_recovers_release(client, wait):
    from services.execution_context import current_attempt
    from services.job_execution import claim_execution, start_execution, finish_execution, reconcile_upload_reservations
    from services.upload_jobs import _commit
    run_id = _run(client)
    base, created, content = _new(client, run_id)
    assert client.put(base + "/chunk?offset=0", content=content).status_code == 200
    validation_id = client.post(base + "/finish").json()["job"]["job_id"]
    assert wait(client, validation_id)["status"] == "SUCCEEDED"
    job_id = "B-RESERVE-" + uuid.uuid4().hex
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None
        reserved = sessions.transfer(upload)["reserved_bytes"]
        sessions.set_transfer(upload, job_id=job_id)
        db.add(Job(id=job_id, run_id=run_id, job_type="UPLOAD_COMMIT", status="QUEUED", params_json={"upload_id": upload.id}))
        db.commit()
    from services import resources
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job is not None
        resources.add_request(db, job)
        db.commit()
    resources.admit_pending()
    allocation = resources.allocation_for_job(job_id)
    assert allocation is not None
    token = claim_execution(job_id, "단위 검증 전용", {"worker_instance": "unit-inline-worker"}, allocation)
    assert token is not None and start_execution(job_id, token, {})
    marker = current_attempt.set(token)
    try:
        _commit(JobContext(job_id, run_id, "UPLOAD_COMMIT", {"upload_id": created["upload_id"]}, token))
    finally:
        current_attempt.reset(marker)
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and upload.validation_status == "COMMITTED"
        assert sessions.transfer(upload)["reserved_bytes"] == reserved
    assert client.get(base).json()["status"] == "COMMITTING"
    finish_execution(job_id, token, 0, False, "EXECUTION_CHECK_REQUIRED", {})
    assert reconcile_upload_reservations() == 0
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.transfer(upload)["reserved_bytes"] == reserved
    finish_execution(job_id, token, 0, True, None, {})
    assert client.get(base).json()["status"] == "COMMITTED"
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.transfer(upload)["reserved_bytes"] == 0
        # 종료 확정 직후 중단으로 남은 2GB 초과 예약도 다음 재조정에서 회수한다.
        sessions.set_transfer(upload, reserved_bytes=2 ** 31 + 17)
        db.commit()
    assert reconcile_upload_reservations() == 1
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.transfer(upload)["reserved_bytes"] == 0


@pytest.mark.parametrize("failure", ["disconnect", "disk", "commit"])
def test_interruption_keeps_only_confirmed_prefix(client, monkeypatch, failure):
    run_id = _run(client)
    base, created, _ = _new(client, run_id, body=b"12345678")
    assert client.put(base + "/chunk?offset=0", content=b"1234").status_code == 200
    step = 0
    async def receive():
        nonlocal step
        step += 1
        if step == 1:
            return {"type": "http.request", "body": b"56", "more_body": True}
        if failure == "disconnect":
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"78", "more_body": False}
    request = Request({"type": "http", "method": "PUT", "headers": []}, receive)
    if failure == "disk":
        monkeypatch.setattr("routers.upload_sessions.os.fsync", lambda _: (_ for _ in ()).throw(OSError(errno.ENOSPC, "test")))
    if failure == "commit":
        monkeypatch.setattr(Session, "commit", lambda _: (_ for _ in ()).throw(RuntimeError("test commit")))
    with SessionLocal() as db:
        with pytest.raises(Exception):
            asyncio.run(upload_chunk(run_id, created["upload_id"], request, 4, db))
    monkeypatch.undo()
    assert client.get(base).json()["received_bytes"] == 4
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None
        path = sessions.stage_path(upload)
        assert path.read_bytes() == (b"12345678" if failure == "commit" else b"1234")
    # 커밋이 실패한 경우 남겨 둔 미확정 꼬리를 다음 재전송에서 교체한다.
    assert client.put(base + "/chunk?offset=4", content=b"5678").status_code == 200
    assert path.read_bytes() == b"12345678"


def test_commit_response_loss_preserves_database_confirmed_bytes(client, monkeypatch):
    base, created, _ = _new(client, _run(client), body=b"12345678")
    assert client.put(base + "/chunk?offset=0", content=b"1234").status_code == 200
    real_commit = Session.commit
    def response_lost(db):
        real_commit(db)
        raise RuntimeError("확정 뒤 응답 유실")
    monkeypatch.setattr(Session, "commit", response_lost)
    async def receive():
        return {"type": "http.request", "body": b"5678", "more_body": False}
    request = Request({"type": "http", "method": "PUT", "headers": []}, receive)
    with SessionLocal() as db:
        with pytest.raises(RuntimeError, match="응답 유실"):
            asyncio.run(upload_chunk(created["run_id"], created["upload_id"], request, 4, db))
    monkeypatch.undo()
    assert client.get(base).json()["received_bytes"] == 8
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and sessions.stage_path(upload).read_bytes() == b"12345678"


def test_expired_cleanup_keeps_active_inputs_even_with_old_heartbeat(client):
    run_id = _run(client)
    _, created, _ = _new(client, run_id, body=b"1234")
    job_id = f"UPLOAD-CLEANUP-{uuid.uuid4().hex}"
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None
        sessions.stage_path(upload).write_bytes(b"1234")
        sessions.set_transfer(upload, expires_at="2000-01-01T00:00:00Z")
        db.add(Job(id=job_id, run_id=run_id, job_type="UPLOAD_VALIDATE", status="RUNNING", params_json={"upload_id": upload.id}))
        db.commit()
    sessions.cleanup_expired()
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        job = db.get(Job, job_id)
        assert upload is not None and job is not None
        assert sessions.stage_path(upload).exists() and upload.validation_status == "PENDING"
        job.status = "CANCELLED"
        db.commit()
    sessions.cleanup_expired()
    with SessionLocal() as db:
        upload = db.get(UploadFile, created["upload_id"])
        assert upload is not None and upload.validation_status == "DISCARDED"
        assert not sessions.stage_path(upload).exists()
        assert sessions.transfer(upload)["reserved_bytes"] == 0


def test_cleanup_does_not_starve_after_one_hundred_active_expired_sessions(client):
    run_id = _run(client)
    job_ids = []
    with SessionLocal() as db:
        for index in range(101):
            upload = UploadFile(run_id=run_id, type="GISAID", original_name="public.fasta", sha256="",
                saved_path=str(settings.UPLOAD_STAGING_DIR / f"{uuid.uuid4().hex}.fasta"), validation_status="PENDING")
            sessions.set_transfer(upload, state="RECEIVING", received_bytes=0, expected_bytes=4,
                reserved_bytes=4, chunk_bytes=4, expires_at="2000-01-01T00:00:00Z")
            db.add(upload)
            db.flush()
            if index < 100:
                job_id = f"CLEANUP-STARVATION-{uuid.uuid4().hex}"
                job_ids.append(job_id)
                db.add(Job(id=job_id, run_id=run_id, job_type="UPLOAD_VALIDATE", status="QUEUED", params_json={"upload_id": upload.id}))
            else:
                last_id = upload.id
                last_path = sessions.stage_path(upload)
                last_path.write_bytes(b"1234")
        db.commit()
    assert sessions.cleanup_expired() >= 1
    with SessionLocal() as db:
        last = db.get(UploadFile, last_id)
        assert last is not None and last.validation_status == "DISCARDED" and not last_path.exists()
        db.query(Job).filter(Job.id.in_(job_ids)).update({"status": "CANCELLED"}, synchronize_session=False)
        db.commit()
    sessions.cleanup_expired()
