"""공개 벤치마크 입력으로 업로드 워커의 상태·원자성 경계를 검증한다."""
import asyncio
import hashlib
import json
import threading
import uuid
from contextlib import closing

import pytest

from adapters import gisaid_parser
from config import settings
from database import SessionLocal
from job_engine import JobCancelled, JobContext, JobError, job_engine
from models import AnalysisRun, Job, JobExecution, Project, Sequence, SequenceOccurrence, UploadFile
from routers.profiles import load_default_profiles
from services import upload_jobs
from services.upload_sessions import expiry, set_transfer, transfer


@pytest.fixture
def worker_run(client):
    with SessionLocal() as db:
        project = Project(name="업로드 워커 검증", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
        db.add(run)
        db.commit()
        return run.id


def _input() -> str:
    return load_default_profiles()[0]["cvv_config_json"]["sequence"]


async def _execute(ctx: JobContext) -> None:
    await job_engine._handlers[ctx.job_type](ctx)


def _sealed(run_id, body=None):
    content = (body or f">1UBQ\n{_input()}\n").encode("utf-8")
    path = settings.UPLOAD_STAGING_DIR / f"{uuid.uuid4().hex}.fasta"
    path.write_bytes(content)
    with SessionLocal() as db:
        upload = UploadFile(run_id=run_id, type="GISAID", original_name="public.fasta", saved_path=str(path),
                            sha256="", size_bytes=len(content), validation_status="PENDING", restricted=True)
        set_transfer(upload, version=1, state="SEALED", expected_bytes=len(content), received_bytes=len(content),
                     chunk_bytes=1024, reserved_bytes=len(content) + 1024 ** 2, expires_at=expiry())
        db.add(upload)
        db.commit()
        return upload.id, path


def _attempt(run_id, upload_id, job_type):
    job_id = f"UPLOAD-TEST-{uuid.uuid4().hex}"
    with SessionLocal() as db:
        db.add(Job(id=job_id, run_id=run_id, job_type=job_type, status="RUNNING", params_json={"upload_id": upload_id}))
        upload = db.query(UploadFile).filter_by(id=upload_id).one()
        set_transfer(upload, job_id=job_id)
        db.commit()
    return JobContext(job_id, run_id, job_type, {"upload_id": upload_id})


def _validated(run_id):
    upload_id, path = _sealed(run_id)
    ctx = _attempt(run_id, upload_id, "UPLOAD_VALIDATE")
    asyncio.run(_execute(ctx))
    return upload_id, path


def test_validation_runs_off_thread_and_persists_bounded_metadata(worker_run, monkeypatch):
    body = "".join(f">1UBQ_{index}\n{_input()}\n" for index in range(35))
    body += "".join(f">invalid_{index}\nX\n" for index in range(40))
    upload_id, path = _sealed(worker_run, body)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_VALIDATE")
    caller_thread = threading.get_ident()
    original = gisaid_parser.iter_validated_file

    def checked_parser(*args, **kwargs):
        assert threading.get_ident() != caller_thread
        assert kwargs["max_index_bytes"] == settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2
        return original(*args, **kwargs)

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", checked_parser)
    asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        upload = db.query(UploadFile).filter_by(id=upload_id).one()
        report = upload.validation_report_json
        assert transfer(upload)["state"] == "VALIDATED"
        assert upload.validation_status == "VALIDATED" and upload.valid_rows == 35
        assert len(report["preview_items"]) == 60
        assert [item["row"] for item in report["preview_items"]] == list(range(1, 31)) + list(range(36, 66))
        assert _input() not in json.dumps(report)
        assert all("sequence" not in item and "length" in item for item in report["preview_items"])
        assert upload.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
        job = db.query(Job).filter_by(id=ctx.job_id).one()
        assert job.status == "SUCCEEDED" and job.progress == 100 and job.ended_at
        assert job.result_json["validation_report"]["upload_id"] == upload.id
    assert path.exists()


def test_commit_preserves_source_and_retry_does_not_repeat_occurrences(worker_run):
    upload_id, path = _validated(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_COMMIT")
    asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        upload = db.query(UploadFile).filter_by(id=upload_id).one()
        assert upload.saved_path == str(path)
        assert upload.validation_status == "COMMITTED" and upload.committed_at
        assert transfer(upload)["state"] == "COMMITTED" and transfer(upload)["reserved_bytes"] == 0
        assert db.query(Job).filter_by(id=ctx.job_id).one().status == "SUCCEEDED"
        sequences = db.query(Sequence).filter_by(run_id=worker_run).all()
        assert len(sequences) == 1 and sequences[0].origin_job_id == ctx.job_id
        count = db.query(SequenceOccurrence).filter_by(sequence_id=sequences[0].id).count()
    retry = _attempt(worker_run, upload_id, "UPLOAD_COMMIT")
    asyncio.run(_execute(retry))
    with SessionLocal() as db:
        assert db.query(SequenceOccurrence).filter_by(sequence_id=sequences[0].id).count() == count
        assert db.query(Job).filter_by(id=retry.job_id).one().result_json["status"] == "ALREADY_COMMITTED"
    assert path.exists()


def test_commit_final_cancellation_rolls_back_rows_and_upload_state(worker_run, monkeypatch):
    upload_id, path = _validated(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_COMMIT")
    original = upload_jobs.ensure_active_job
    checks = []

    def cancelled_before_finalization(db, context):
        checks.append(context.job_id)
        if len(checks) == 2:
            assert db.query(Sequence).filter_by(run_id=worker_run).count() == 1
            assert db.query(SequenceOccurrence).join(Sequence).filter(Sequence.run_id == worker_run).count() == 1
            raise JobCancelled()
        return original(db, context)

    monkeypatch.setattr(upload_jobs, "ensure_active_job", cancelled_before_finalization)
    with pytest.raises(JobCancelled):
        asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        upload = db.query(UploadFile).filter_by(id=upload_id).one()
        assert upload.validation_status == "VALIDATED" and transfer(upload)["state"] == "VALIDATED"
        assert upload.committed_at is None
        assert db.query(Sequence).filter_by(run_id=worker_run).count() == 0
        assert db.query(SequenceOccurrence).join(Sequence).filter(Sequence.run_id == worker_run).count() == 0
        assert db.query(Job).filter_by(id=ctx.job_id).one().status == "RUNNING"
    assert path.exists()


def test_validation_cancelled_after_parsing_does_not_publish_report(worker_run, monkeypatch):
    upload_id, path = _sealed(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_VALIDATE")
    original = upload_jobs.ensure_active_job
    checks = 0
    def cancelled_before_report(db, context):
        nonlocal checks
        checks += 1
        if checks == 2:
            # 파일 파싱 후 최종 결과 잠금을 얻기 전에 다른 연결의 취소가 먼저 확정된다.
            with SessionLocal() as cancelling:
                job = cancelling.query(Job).filter_by(id=context.job_id).one()
                job.status = "CANCEL_REQUESTED"
                cancelling.commit()
        return original(db, context)
    monkeypatch.setattr(upload_jobs, "ensure_active_job", cancelled_before_report)
    with pytest.raises(JobCancelled):
        asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        upload = db.query(UploadFile).filter_by(id=upload_id).one()
        assert upload.validation_status == "PENDING" and upload.sha256 == ""
        assert transfer(upload)["state"] == "SEALED" and "preview_items" not in upload.validation_report_json
        assert db.query(Job).filter_by(id=ctx.job_id).one().status == "CANCEL_REQUESTED"
    assert path.exists() and checks == 2


def test_commit_rehash_rejects_same_size_source_changes_before_parsing(worker_run, monkeypatch):
    upload_id, path = _validated(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_COMMIT")
    content = path.read_bytes()
    path.write_bytes(content.replace(b">1UBQ", b">7LKH", 1))

    def forbidden_parser(*args, **kwargs):
        pytest.fail("해시 불일치 원본은 파싱할 수 없습니다.")

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", forbidden_parser)
    with pytest.raises(JobError, match="원본이 변경"):
        asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        assert db.query(Sequence).filter_by(run_id=worker_run).count() == 0
        assert transfer(db.query(UploadFile).filter_by(id=upload_id).one())["state"] == "VALIDATED"


@pytest.mark.parametrize("execution_state", [None, "RUNNING", "UNVERIFIED"])
def test_other_active_upload_attempt_blocks_parser(worker_run, monkeypatch, execution_state):
    upload_id, _ = _sealed(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_VALIDATE")
    with SessionLocal() as db:
        conflict_id = f"CONFLICT-{uuid.uuid4().hex}"
        db.add(Job(id=conflict_id, run_id=worker_run, job_type="UPLOAD_COMMIT",
                   status="SUCCEEDED" if execution_state else "QUEUED", params_json={"upload_id": upload_id}))
        if execution_state:
            db.flush()
            db.add(JobExecution(job_id=conflict_id, attempt_token=uuid.uuid4().hex,
                                state=execution_state, worker_instance="test-instance"))
        db.commit()

    def forbidden_parser(*args, **kwargs):
        pytest.fail("다른 활성 작업이 있으면 파서를 실행할 수 없습니다.")

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", forbidden_parser)
    with pytest.raises(JobError, match="다른 작업"):
        asyncio.run(_execute(ctx))


def test_worker_error_does_not_expose_exception_paths(worker_run, monkeypatch):
    upload_id, _ = _sealed(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_VALIDATE")

    def broken_parser(*args, **kwargs):
        raise RuntimeError("private C:/secret/source.fasta")

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", broken_parser)
    with pytest.raises(JobError) as error:
        asyncio.run(_execute(ctx))
    assert "secret" not in error.value.message
    with SessionLocal() as db:
        assert transfer(db.query(UploadFile).filter_by(id=upload_id).one())["state"] == "SEALED"


@pytest.mark.parametrize("wrong_scope", ["run", "type"])
def test_worker_rejects_wrong_run_or_upload_type_before_parsing(worker_run, monkeypatch, wrong_scope):
    upload_id, _ = _sealed(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_VALIDATE")
    if wrong_scope == "run":
        ctx.run_id += 100_000
    else:
        with SessionLocal() as db:
            db.query(UploadFile).filter_by(id=upload_id).one().type = "REFERENCE"
            db.commit()

    def forbidden_parser(*args, **kwargs):
        pytest.fail("분석 회차·파일 종류가 다르면 원본을 파싱할 수 없습니다.")

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", forbidden_parser)
    # 잘못된 회차의 실행 컨텍스트는 공통 소유권 확인에서 먼저 차단된다.
    expected_error = JobCancelled if wrong_scope == "run" else JobError
    with pytest.raises(expected_error) as error:
        asyncio.run(_execute(ctx))
    if isinstance(error.value, JobError):
        assert error.value.code == "UPLOAD_NOT_FOUND"


def test_parser_failure_after_first_import_rolls_back_every_row(worker_run, monkeypatch):
    upload_id, path = _validated(worker_run)
    ctx = _attempt(worker_run, upload_id, "UPLOAD_COMMIT")
    original = gisaid_parser.iter_validated_file

    def failed_after_row(*args, **kwargs):
        with closing(original(*args, **kwargs)) as records:
            yield next(records)
            raise ValueError("설치된 처리 예산이 변경되었습니다.")

    monkeypatch.setattr(gisaid_parser, "iter_validated_file", failed_after_row)
    with pytest.raises(JobError) as error:
        asyncio.run(_execute(ctx))
    assert error.value.code == "UPLOAD_VALIDATION_FAILED"
    with SessionLocal() as db:
        assert db.query(Sequence).filter_by(run_id=worker_run).count() == 0
        assert db.query(SequenceOccurrence).join(Sequence).filter(Sequence.run_id == worker_run).count() == 0
        assert transfer(db.query(UploadFile).filter_by(id=upload_id).one())["state"] == "VALIDATED"
    assert path.exists()
