"""새 검증 DB에만 일반 텍스트·관계 메타데이터를 만든다. 분석 작업은 제출하지 않는다."""
import json
import os
import secrets
import sys
from pathlib import Path

from database import SessionLocal
from auth import create_session, hash_password
from models import (AccountRequest, AnalysisRun, AppUser, Artifact, AuditEvent, AuthSession,
                    Job, PathogenProfile, Project, SessionPresence, UploadFile, utcnow)
from storage import sha256_file
from services.tool_versions import capture_versions, read_versions

NAME = "BACKUP-VERIFY"
JOB = "BACKUP-VERIFY-DONE"
USERNAME_PREFIX = "backup-verify-test-"
AUDIT_REQUEST = "backup-verify-fixture"
CONTENT = "소프트웨어 백업 검증용 일반 텍스트\n".encode()
ROOT = Path("/app/storage")

if os.environ.get("ADAPTER_MODE") != "mock":
    raise RuntimeError("검증 자료는 새 mock 환경에서만 사용할 수 있습니다.")

with SessionLocal() as db:
    action = sys.argv[1]
    if action == "seed":
        if db.query(Project).count() or db.query(AnalysisRun).count() or db.query(Job).count() or db.query(AppUser).count():
            raise RuntimeError("기존 데이터가 있어 검증 자료를 만들 수 없습니다.")
        profile = PathogenProfile(code=NAME, name=NAME, target_protein="소프트웨어 검증 자료")
        db.add(profile)
        db.flush()
        project = Project(name=NAME, pathogen_profile_id=profile.id, description="한글 메타데이터 보존")
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"code": NAME, "version": "1"})
        db.add(run)
        db.flush()
        # 이 일회성 계정은 새 mock DB에만 만든다. 원문 비밀번호는 호출자 메모리로만 전달한다.
        password = secrets.token_urlsafe(32)
        user = AppUser(username=USERNAME_PREFIX + secrets.token_hex(8), password_hash=hash_password(password), role="researcher")
        db.add(user)
        db.flush()
        create_session(db, user)
        db.flush()
        original_session = db.query(AuthSession).filter_by(user_id=user.id).one()
        original_presence = db.query(SessionPresence).filter_by(token_hash=original_session.token_hash).one()
        assert original_presence.token_hash == original_session.token_hash
        # 복구 전에 API 요청으로 갱신되지 않아야 하는 최근 접속 시각을 함께 보존한다.
        original_presence.last_seen_at = original_session.created_at
        db.add(AccountRequest(kind="username_change", status="pending", username=user.username,
                              requested_username=user.username + "-renamed", requested_by_user_id=user.id,
                              target_user_id=user.id, password_hash=None))
        db.add(AuditEvent(user_id=user.id, username=user.username, method="POST", route="/backup-verify/fixture",
                          target_json={"run_id": run.id}, status_code=200, request_id=AUDIT_REQUEST))
        capture_versions(db, "run_creation", run.id)
        db.add(Job(id=JOB, run_id=run.id, job_type="SOFTWARE_VERIFY", status="QUEUED"))
        db.flush()
        files = []
        for name, restricted in (("공개 메모.txt", False), ("제한 메모.txt", True)):
            path = ROOT / "artifacts" / "backup verify" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(CONTENT)
            artifact = Artifact(job_id=JOB, type="TEXT", name=name, path=str(path), sha256=sha256_file(path), size_bytes=len(CONTENT), restricted=restricted)
            db.add(artifact)
            db.flush()
            files.append(artifact.id)
        db.add(UploadFile(run_id=run.id, original_name="discarded.txt", saved_path=str(ROOT / "uploads/discarded.txt"), sha256="0" * 64, validation_status="DISCARDED"))
        db.commit()
        print(json.dumps({"public_id": files[0], "restricted_id": files[1], "run_id": run.id, "sha256": sha256_file(path),
                          "username": user.username, "password": password}))
    else:
        project = db.query(Project).filter_by(name=NAME).one()
        job = db.get(Job, JOB)
        assert job and job.run.project_id == project.id
        if action == "finish":
            job.status = "SUCCEEDED"
            db.commit()
        elif action == "corrupt":
            Path(job.artifacts[0].path).write_bytes(b"changed software marker")
        elif action == "check":
            assert job.status == "SUCCEEDED"
            assert project.description == "한글 메타데이터 보존"
            assert {file.restricted for file in job.artifacts} == {False, True}
            assert db.query(UploadFile).filter_by(validation_status="DISCARDED").count() == 1
            assert read_versions(db, "run_creation", job.run_id)["tools"]
            # API 요청으로 새 세션·감사가 추가되기 전에 복구한 관계를 검사한다.
            user = db.query(AppUser).filter(AppUser.username.startswith(USERNAME_PREFIX)).one()
            assert user.role == "researcher" and user.active
            assert user.password_hash.startswith("pbkdf2_sha256$")
            session = db.query(AuthSession).filter_by(user_id=user.id).one()
            assert len(session.token_hash) == 64 and session.expires_at > utcnow()
            presence = db.query(SessionPresence).one()
            assert presence.token_hash == session.token_hash
            assert presence.last_seen_at == session.created_at
            account_request = db.query(AccountRequest).one()
            assert account_request.kind == "username_change" and account_request.status == "pending"
            assert account_request.username == user.username
            assert account_request.requested_username == user.username + "-renamed"
            assert account_request.target_user_id == user.id and account_request.requested_by_user_id == user.id
            assert account_request.processed_at is None and account_request.processed_by_user_id is None
            assert account_request.password_hash is None and account_request.admin_note is None
            assert account_request.verification_confirmed is False and account_request.created_at is not None
            audit = db.query(AuditEvent).filter_by(request_id=AUDIT_REQUEST).one()
            assert audit.user_id == user.id and audit.username == user.username
            assert audit.target_json == {"run_id": job.run_id} and audit.status_code == 200
            for file in job.artifacts:
                assert Path(file.path).read_bytes() == CONTENT
                assert sha256_file(Path(file.path)) == file.sha256
            # 덤프에 담긴 ID 시퀀스가 복구 후 충돌하지 않는지 확인한다.
            next_project = Project(name=NAME + "-NEXT", pathogen_profile_id=project.pathogen_profile_id)
            db.add(next_project)
            db.commit()
            assert next_project.id > project.id
            print(json.dumps({"relationships": True, "checksums": True, "sequence_ids": True,
                              "account_preserved": True, "session_preserved": True, "audit_preserved": True,
                              "account_request_preserved": True, "session_presence_preserved": True}))
        else:
            raise ValueError("지원하지 않는 검증 단계")
