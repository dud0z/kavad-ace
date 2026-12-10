"""격리 Linux 스택에서 공개 1UBQ 파일의 실제 HTTP 전송·워커 적재를 검증한다."""
import argparse
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from config import settings

BASE_URL = "http://frontend"
USERNAME = "upload_check"
WORKER_NAME = "celery@upload-worker"


def _guard() -> str:
    url = make_url(settings.DATABASE_URL)
    if (os.environ.get("KAVAD_UPLOAD_VERIFY_SCOPE") != "isolated-http" or url.host != "postgres"
            or not (url.database or "").startswith("kavad_upload_check_") or settings.ADAPTER_MODE != "mock"):
        raise RuntimeError("전용 격리 스택의 임시 PostgreSQL·mock 설정에서만 검증할 수 있습니다.")
    password = os.environ["KAVAD_UPLOAD_VERIFY_PASSWORD"]
    if len(password) < 32:
        raise RuntimeError("검증 전용 임시 비밀번호를 설정해야 합니다.")
    return password


def _initialize(password: str) -> None:
    from scripts.migrate_schema import apply_runtime_policy, upgrade

    target = create_engine(settings.DATABASE_URL, hide_parameters=True)
    try:
        upgrade(target)
        apply_runtime_policy(target, password)
    finally:
        target.dispose()
    runtime = make_url(settings.DATABASE_URL).set(username="kavad_runtime", password=password)
    environment = {**os.environ, "DATABASE_URL": runtime.render_as_string(hide_password=False),
                   "KAVAD_ADMIN_PASSWORD": password}
    # 기존 관리 CLI를 실행 역할로 호출하여 최초 관리자 생성 경로도 검증한다.
    subprocess.run([sys.executable, "-m", "scripts.manage_users", "create-admin", USERNAME],
                   env=environment, check=True, timeout=30)
    print(json.dumps({"passed": "실제 스키마 이관·실행 역할·최초 관리자 생성"}, ensure_ascii=False), flush=True)


def _request(client: httpx.Client, method: str, path: str, *, expected: int = 200, **kwargs: Any) -> httpx.Response:
    result = client.request(method, path, **kwargs)
    if result.status_code != expected:
        # 쿠키·CSRF 값·응답 본문·설치 경로는 실패 출력에 포함하지 않는다.
        raise AssertionError(f"{method} {path}: 예상 HTTP {expected}, 실제 HTTP {result.status_code}")
    return result


def _wait_job(client: httpx.Client, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        result = _request(client, "GET", f"/api/jobs/{job_id}").json()
        if result["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            if result["status"] != "SUCCEEDED":
                raise AssertionError(f"작업이 성공하지 않았습니다: {result['status']} / {result.get('error_class')}")
            assert result["worker"] == WORKER_NAME, "별도 Celery 워커 실행 근거가 없습니다."
            assert result["progress"] == 100 and result["started_at"] and result["ended_at"]
            return result
        time.sleep(0.15)
    raise AssertionError("별도 워커의 작업 완료 확인 시간이 초과되었습니다.")


def _public_input() -> tuple[bytes, int]:
    from routers.profiles import load_default_profiles

    profile = next(item for item in load_default_profiles() if item["code"] == "H5N1")
    sequence = profile["cvv_config_json"]["sequence"]
    assert len(sequence) >= 500, "기본 H5N1 기준 서열을 확인할 수 없습니다."
    # 같은 공개 레코드 두 개로 중복 적재·출처 이력까지 검사한다.
    return "".join(f">H5N1_public_{number} | H5N1 | 2026-01-01 | Human\n{sequence}\n"
                   for number in range(2)).encode("utf-8"), len(sequence)


def _probe(password: str) -> dict[str, Any]:
    from database import SessionLocal
    from models import Job, Sequence, SequenceOccurrence, UploadFile
    from services.upload_sessions import transfer

    checks: list[str] = []

    def checked(name: str) -> None:
        checks.append(name)
        print(json.dumps({"passed": name}, ensure_ascii=False), flush=True)

    with SessionLocal() as db:
        assert db.scalar(text("SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls) FROM pg_roles WHERE rolname=current_user"))
        assert not db.scalar(text("SELECT has_schema_privilege(current_user,'public','CREATE')"))
    checked("실제 PostgreSQL 실행 전용 역할")
    content, sequence_length = _public_input()
    digest = hashlib.sha256(content).hexdigest()
    with httpx.Client(base_url=BASE_URL, timeout=10, trust_env=False) as client:
        health = _request(client, "GET", "/api/health")
        assert health.json()["adapter_mode"] == "mock" and "nginx" in health.headers.get("server", "").lower()
        assert _request(client, "GET", "/").headers.get("content-type", "").startswith("text/html")
        _request(client, "GET", "/api/projects", expected=401)
        authenticated = _request(client, "POST", "/api/auth/login", json={"username": USERNAME, "password": password}).json()
        client.headers["X-CSRF-Token"] = authenticated["csrf_token"]
        project = _request(client, "POST", "/api/projects", json={"name": "격리 HTTP 업로드 검증"}).json()
        run_id = _request(client, "POST", f"/api/projects/{project['id']}/runs", json={}).json()["id"]
        prefix = f"/api/runs/{run_id}/upload-sessions"
        with httpx.Client(base_url=BASE_URL, cookies=client.cookies, timeout=10, trust_env=False) as unsigned:
            _request(unsigned, "POST", prefix, json={"original_name": "public.fasta", "size_bytes": len(content)}, expected=403)
        checked("Nginx HTTP 경유·로그인·미인증 401·CSRF 없는 변경 403")
        created = _request(client, "POST", prefix, json={"original_name": "H5N1_public.fasta", "size_bytes": len(content)}).json()
        assert created["status"] == "RECEIVING" and created["received_bytes"] == 0 and created["sha256"] is None
        upload_id = created["upload_id"]
        session_path = f"{prefix}/{upload_id}"
        _request(client, "POST", session_path + "/finish", expected=409)
        first_size = min(37, created["chunk_bytes"])
        # HTTP 수신 성공 ACK를 클라이언트에서 무시한 후 같은 offset을 재전송한다.
        _request(client, "PUT", session_path + "/chunk", params={"offset": 0}, content=content[:first_size])
        duplicate = _request(client, "PUT", session_path + "/chunk", params={"offset": 0},
                             content=content[:first_size], expected=409).json()
        assert duplicate["detail"]["received_bytes"] == first_size
        confirmed = _request(client, "GET", session_path).json()
        assert confirmed["received_bytes"] == first_size
        checked("전송 전 검증 거부·ACK 무시 재전송 409·서버 확정 오프셋 복구")
        # 새 HTTP 클라이언트는 브라우저 새로고침에 해당하는 쿠키만 복구한다.
        with httpx.Client(base_url=BASE_URL, cookies=client.cookies, timeout=10, trust_env=False) as restored:
            identity = _request(restored, "GET", "/api/auth/me").json()
            restored.headers["X-CSRF-Token"] = identity["csrf_token"]
            saved = _request(restored, "GET", prefix).json()
            assert len(saved) == 1 and saved[0]["upload_id"] == upload_id and saved[0]["received_bytes"] == first_size
            offset = first_size
            while offset < len(content):
                block = content[offset:offset + min(53, created["chunk_bytes"])]
                sent = _request(restored, "PUT", session_path + "/chunk", params={"offset": offset}, content=block).json()
                offset += len(block)
                assert sent["received_bytes"] == offset and sent["status"] == "RECEIVING"
            checked("새 클라이언트의 세션 목록 복구·나머지 청크 전송")
            accepted = _request(restored, "POST", session_path + "/finish").json()
            validation_id = accepted["job"]["job_id"]
            validation = _wait_job(restored, validation_id)
            validated = _request(restored, "GET", session_path).json()
            report = validated["report"]
            assert validated["status"] == "VALIDATED" and validated["sha256"] == digest
            assert report["total_rows"] == report["valid_rows"] == 2 and report["validation_status"] == "VALIDATED"
            assert report["size_bytes"] == len(content) and len(report["preview_items"]) == 2
            assert all(item["length"] == sequence_length and "sequence" not in item for item in report["preview_items"])
            assert validation["job_type"] == "UPLOAD_VALIDATE" and validation["result_json"]["upload_id"] == upload_id
            checked("Redis 배송·별도 Celery 검증·SHA-256·메타데이터 미리보기")
            commit = _request(restored, "POST", session_path + "/commit").json()
            commit_id = commit["job"]["job_id"]
            assert commit_id != validation_id
            imported = _wait_job(restored, commit_id)
            completed = _request(restored, "GET", session_path).json()
            assert completed["status"] == "COMMITTED" and completed["sha256"] == digest
            assert imported["job_type"] == "UPLOAD_COMMIT"
            assert imported["result_json"]["imported_count"] == 1 and imported["result_json"]["deduplicated_count"] == 1
            rows = _request(restored, "GET", f"/api/runs/{run_id}/sequences").json()
            assert rows["total"] == 1 and rows["items"][0]["restricted"] is True
            checked("별도 Celery 적재·중복 제거·COMMITTED 확정")
            jobs_before = _request(restored, "GET", f"/api/runs/{run_id}/jobs").json()
            repeated = _request(restored, "POST", session_path + "/commit").json()
            assert repeated["status"] == "COMMITTED" and repeated["job"]["job_id"] == commit_id
            assert len(_request(restored, "GET", f"/api/runs/{run_id}/jobs").json()) == len(jobs_before) == 2
            _request(restored, "PUT", session_path + "/chunk", params={"offset": len(content)}, content=b"x", expected=409)
            again = _request(restored, "GET", prefix).json()
            assert again[0]["status"] == "COMMITTED" and again[0]["sha256"] == digest
            checked("적재 재요청 멱등성·추가 청크 거부·완료 세션 복구")
            exported = _request(restored, "GET", f"/api/runs/{run_id}/sequences/export", params={"format": "fasta"})
            assert exported.content == b"" and exported.headers["X-Excluded-Restricted"] == "1"
            checked("restricted 서열 내보내기 제외·반출 건수 헤더")
    with SessionLocal() as db:
        upload = db.query(UploadFile).filter_by(id=upload_id, run_id=run_id).one()
        sequence = db.query(Sequence).filter_by(run_id=run_id).one()
        assert db.query(SequenceOccurrence).filter_by(sequence_id=sequence.id).count() == 2
        assert upload.validation_status == "COMMITTED" and upload.committed_at
        assert transfer(upload)["state"] == "COMMITTED" and transfer(upload)["reserved_bytes"] == 0
        path = Path(upload.saved_path)
        assert path.parent == settings.UPLOAD_STAGING_DIR and hashlib.sha256(path.read_bytes()).hexdigest() == digest
        assert sequence.origin_job_id == commit_id and sequence.upload_id == upload_id
        for job_id in (validation_id, commit_id):
            stored = db.query(Job).filter_by(id=job_id, run_id=run_id).one()
            assert stored.status == "SUCCEEDED" and stored.worker == WORKER_NAME and stored.ended_at
    checked("실제 PostgreSQL 성공 상태·출처 이력 2건·고정 원본·예약 해제")
    return {"checks": checks, "backend": "postgresql", "broker": "redis", "proxy": "nginx",
            "http_base": BASE_URL, "worker": WORKER_NAME, "run_id": run_id, "upload_id": upload_id,
            "validation_job_id": validation_id, "commit_job_id": commit_id, "input_bytes": len(content)}


def main() -> None:
    parser = argparse.ArgumentParser(description="격리 스택의 실제 HTTP 업로드·워커 적재 검증")
    parser.add_argument("--initialize", action="store_true", help="임시 DB 이관과 최초 관리자 생성")
    args = parser.parse_args()
    password = _guard()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.initialize:
        _initialize(password)
    else:
        print(json.dumps(_probe(password), ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
