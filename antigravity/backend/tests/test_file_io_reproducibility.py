"""일반 텍스트의 작업별 저장·DB 기록·다운로드가 같은 바이트를 보존하는지 검증한다."""
import hashlib
from pathlib import Path

import pytest

from database import SessionLocal
from job_engine import JobContext, job_engine
from models import AnalysisRun, Artifact, Project
from storage import job_artifact_dir, register_artifact, sha256_file, sha256_text


@pytest.mark.parametrize("content", [b"", "한글 파일 입출력\n".encode(), b"file-io-marker\x00\xff" * 150000], ids=["empty", "utf8", "multiple-chunks"])
def test_file_checksums_are_stable_across_reads(tmp_path, content):
    path = tmp_path / "record.bin"
    path.write_bytes(content)
    expected = hashlib.sha256(content).hexdigest()
    assert sha256_file(path) == sha256_file(path) == expected
    path.write_bytes(content + b"changed")
    assert sha256_file(path) != expected


def test_repeated_jobs_preserve_bytes_hashes_and_previous_artifacts(client, wait):
    async def store_record(ctx: JobContext) -> None:
        path = job_artifact_dir(ctx.run_id, ctx.job_id) / "record.txt"
        path.write_bytes(ctx.params["message"].encode("utf-8"))
        with SessionLocal() as db:
            artifact = register_artifact(db, ctx.job_id, "TEXT", path)
            db.commit()
            db.refresh(artifact)
            artifact_id = artifact.id
        ctx.set_result(artifact_id=artifact_id)

    job_engine.register("SOFTWARE_FILE_IO")(store_record)
    with SessionLocal() as db:
        project = Project(name="파일 I/O 재현성", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"code": "SOFTWARE_FILE_IO", "version": "1"})
        db.add(run)
        db.commit()
        run_id = run.id

    message = "일반 소프트웨어 메타데이터\n같은 입력의 바이트 보존\n"
    expected = hashlib.sha256(message.encode("utf-8")).hexdigest()
    assert sha256_text(message) == expected
    artifact_ids = []
    for value in (message, message, message + "변경된 입력\n"):
        with SessionLocal() as db:
            job = job_engine.enqueue(db, run_id, "SOFTWARE_FILE_IO", {"message": value})
            job_id = job.id
        result = wait(client, job_id)
        assert result["status"] == "SUCCEEDED"
        artifact_ids.append(result["result_json"]["artifact_id"])

    with SessionLocal() as db:
        artifacts = [db.get(Artifact, artifact_id) for artifact_id in artifact_ids]
        assert all(artifact is not None for artifact in artifacts)
        saved = [artifact for artifact in artifacts if artifact is not None]
        assert len({artifact.path for artifact in saved}) == 3
        assert len({artifact.job_id for artifact in saved}) == 3
        assert saved[0].sha256 == saved[1].sha256 == expected
        assert saved[2].sha256 != expected
        for artifact in saved[:2]:
            assert Path(artifact.path).read_bytes() == message.encode("utf-8")
            response = client.get(f"/api/artifacts/{artifact.id}/download")
            assert response.status_code == 200
            assert hashlib.sha256(response.content).hexdigest() == expected
