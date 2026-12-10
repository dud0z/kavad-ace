"""공개 단백질 fixture로 결과 확정 직전의 취소·완료 경계를 확인한다."""
import asyncio
import hashlib
import uuid
from copy import deepcopy

import pytest

from config import settings
from database import SessionLocal
from job_engine import JobCancelled, JobContext, JobError, job_engine
from models import (
    AnalysisRun, Artifact, EpitopePrediction, Job, PathogenProfile, Project,
    ResultBatch, Sequence, SequenceOccurrence, Structure, UploadFile,
)
from routers import structure_pipeline
from services.external_md_io import inspect_pdb
from services.runs import build_profile_snapshot
from services.upload_sessions import expiry, set_transfer
from storage import job_artifact_dir, register_artifact


KINDS = (
    "NCBI_COLLECT", "ALIGNMENT", "RCSB_SEARCH", "CHAIN_EXTRACT", "STRUCTURE_PREDICT",
    "BCELL_PREDICT", "TCELL_PREDICT", "MD_SIMULATION", "UPLOAD_VALIDATE", "UPLOAD_COMMIT",
)
PUBLIC_PDB = settings.FIXTURE_DIR / "colabfold" / "H5N1" / "H5N1_predicted_rank_001.pdb"


async def _execute(ctx: JobContext) -> None:
    await job_engine._handlers[ctx.job_type](ctx)


def _case(kind: str) -> JobContext:
    suffix = uuid.uuid4().hex
    with SessionLocal() as db:
        profile = db.query(PathogenProfile).filter_by(code="H5N1").one()
        sequence = profile.cvv_config_json["sequence"]
        project = Project(name="최종 확정 경계 검증", pathogen_profile_id=profile.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json=build_profile_snapshot(profile),
                          parameters_json={"label": "보존할 설정"}, status="INITIALIZED")
        db.add(run)
        db.flush()
        old_structure_job = Job(id=f"OLD-PRED-{suffix}", run_id=run.id, job_type="STRUCTURE_PREDICT",
                                status="SUCCEEDED", result_json={})
        old_md_job = Job(id=f"OLD-MD-{suffix}", run_id=run.id, job_type="MD_SIMULATION", status="SUCCEEDED",
                         result_json={"structure_source": "representative" if kind == "CHAIN_EXTRACT" else "predicted"})
        db.add_all([old_structure_job, old_md_job])
        db.flush()
        source = job_artifact_dir(run.id, old_structure_job.id) / "public_7LKH.pdb"
        source.write_bytes(PUBLIC_PDB.read_bytes())
        artifact = register_artifact(db, old_structure_job.id, "PREDICTED_STRUCTURE_PDB", source,
                                     mime_type="chemical/x-pdb")
        structure = Structure(run_id=run.id, source="COLABFOLD", pdb_id="7LKH", chain_id="A",
                              is_representative=True, artifact_path=str(source), artifact_id=artifact.id,
                              file_format="pdb", is_mock=True,
                              metadata_json={"chains": [{"id": "A"}], "extracted": {"이전": "추출 이력"}})
        db.add(structure)
        db.flush()
        old_structure_job.result_json = {"structure_id": structure.id}
        run.parameters_json = {**run.parameters_json, "latest_alignment_job": old_structure_job.id,
                               "latest_prediction_job": old_structure_job.id, "predicted_structure_id": structure.id,
                               "latest_md_job": old_md_job.id}
        db.add(Sequence(run_id=run.id, accession="7LKH", source="NCBI", sequence=sequence,
                        sequence_hash=hashlib.sha256(sequence.encode()).hexdigest(),
                        host_raw="chicken", host_normalized="Avian-Domestic", restricted=False, is_mock=True))
        batch = ResultBatch(run_id=run.id, epitope_type="T_CELL", is_current=True)
        db.add(batch)
        db.flush()
        db.add(EpitopePrediction(run_id=run.id, batch_id=batch.id, epitope_type="T_CELL", method="이전 fixture",
                                 residue_number=1, residue_code_1=sequence[0], score=100.0, is_epitope=True))
        params: dict[str, dict] = {
            "NCBI_COLLECT": {"query": "7LKH SCAP", "max_results": 3},
            "ALIGNMENT": {"engine": "builtin", "reference": {"type": "profile"}},
            "RCSB_SEARCH": {"query": "7LKH SCAP", "max_results": 3},
            "CHAIN_EXTRACT": {"structure_id": structure.id, "pdb_id": "7LKH", "chain_id": "A"},
            "STRUCTURE_PREDICT": {"sequence": sequence, "num_models": 1, "num_recycles": 1},
            "BCELL_PREDICT": {"structure_source": "predicted", "struc_type": "alphafold",
                              "structure_id": structure.id, "input_artifact_id": artifact.id,
                              "pdb_sha256": inspect_pdb(source.read_bytes())["pdb_sha256"],
                              "threshold": 0.90},
            "TCELL_PREDICT": {"sequence": sequence, "alleles": ["HLA-A*02:01"], "peptide_length": 9},
            "MD_SIMULATION": {**inspect_pdb(source.read_bytes()), "structure_source": "predicted",
                              "structure_id": structure.id, "input_artifact_id": artifact.id,
                              "duration_ns": 0.01, "steps": 5000, "temperature_k": 300.0},
        }
        job_id = f"FINAL-{suffix}"
        if kind.startswith("UPLOAD_"):
            content = f">7LKH\n{sequence}\n".encode()
            path = settings.UPLOAD_STAGING_DIR / f"{suffix}.fasta"
            path.write_bytes(content)
            validated = kind == "UPLOAD_COMMIT"
            upload = UploadFile(run_id=run.id, type="GISAID", original_name="public_7LKH.fasta",
                                saved_path=str(path), size_bytes=len(content),
                                sha256=hashlib.sha256(content).hexdigest() if validated else "",
                                validation_status="VALIDATED" if validated else "PENDING", restricted=True)
            set_transfer(upload, version=1, state="VALIDATED" if validated else "SEALED",
                         expected_bytes=len(content), received_bytes=len(content), chunk_bytes=1024,
                         reserved_bytes=len(content) + 1024 ** 2, expires_at=expiry(), job_id=job_id)
            db.add(upload)
            db.flush()
            params[kind] = {"upload_id": upload.id}
        db.add(Job(id=job_id, run_id=run.id, job_type=kind, status="RUNNING", params_json=params[kind],
                   result_json={"existing": "보존할 중간 결과"}))
        db.commit()
        return JobContext(job_id, run.id, kind, params[kind])


def _domain_state(db, ctx):
    run = db.get(AnalysisRun, ctx.run_id)
    structures = db.query(Structure).filter_by(run_id=ctx.run_id).order_by(Structure.id).all()
    uploads = db.query(UploadFile).filter_by(run_id=ctx.run_id).order_by(UploadFile.id).all()
    batches = db.query(ResultBatch).filter_by(run_id=ctx.run_id).order_by(ResultBatch.id).all()
    return deepcopy({
        "run": (run.status, run.parameters_json),
        "structures": [(row.id, row.artifact_id, row.artifact_path, row.metadata_json) for row in structures],
        "sequences": db.query(Sequence).filter_by(run_id=ctx.run_id).count(),
        "occurrences": db.query(SequenceOccurrence).join(Sequence).filter(Sequence.run_id == ctx.run_id).count(),
        "artifacts": db.query(Artifact).filter_by(job_id=ctx.job_id).count(),
        "batches": [(row.id, row.is_current) for row in batches],
        "predictions": db.query(EpitopePrediction).filter_by(run_id=ctx.run_id).count(),
        "uploads": [(row.id, row.validation_status, row.committed_at, row.sha256,
                     row.validation_report_json) for row in uploads],
    })


@pytest.mark.parametrize("kind", KINDS)
def test_final_cancellation_rolls_back_all_domain_results(client, monkeypatch, kind):
    # SQLite에서는 트랜잭션 원자성만 확인한다. 행 잠금 경합은 PostgreSQL 검증 대상이다.
    ctx = _case(kind)
    with SessionLocal() as db:
        before = _domain_state(db, ctx)
    reached = []

    def cancel_at_completion(db, result, message):
        db.flush()
        assert _domain_state(db, ctx) != before, "실제 도메인 변경 이후의 최종 경계를 확인해야 합니다."
        assert db.get(Job, ctx.job_id).status == "RUNNING"
        reached.append(result)
        raise JobCancelled()

    monkeypatch.setattr(ctx, "complete", cancel_at_completion)
    with pytest.raises(JobCancelled):
        asyncio.run(_execute(ctx))
    assert len(reached) == 1
    with SessionLocal() as db:
        assert _domain_state(db, ctx) == before
        job = db.get(Job, ctx.job_id)
        assert job is not None
        assert job.status == "RUNNING" and job.ended_at is None


@pytest.mark.parametrize("kind", KINDS)
def test_success_commits_results_once_and_late_cancel_preserves_them(client, kind):
    ctx = _case(kind)
    with SessionLocal() as db:
        before = _domain_state(db, ctx)
    asyncio.run(_execute(ctx))
    with SessionLocal() as db:
        job = db.get(Job, ctx.job_id)
        assert job is not None
        assert job.status == "SUCCEEDED" and job.progress == 100 and job.ended_at is not None
        assert job.result_json["existing"] == "보존할 중간 결과"
        after = _domain_state(db, ctx)
        assert after != before
        result = deepcopy(job.result_json)
        job_engine.cancel(db, ctx.job_id)
    with SessionLocal() as db:
        job = db.get(Job, ctx.job_id)
        assert job is not None
        assert job.status == "SUCCEEDED" and job.result_json == result
        assert _domain_state(db, ctx) == after


def test_structure_prediction_preserves_cancellation_exception(client, monkeypatch):
    ctx = _case("STRUCTURE_PREDICT")

    async def cancelled(*args, **kwargs):
        raise JobCancelled()

    monkeypatch.setattr(ctx, "run_blocking", cancelled)
    with pytest.raises(JobCancelled):
        asyncio.run(_execute(ctx))


@pytest.mark.parametrize("changed", ["chain", "integrity"])
def test_chain_extraction_rechecks_source_before_registering_results(client, monkeypatch, changed):
    ctx = _case("CHAIN_EXTRACT")
    with SessionLocal() as db:
        before = _domain_state(db, ctx)
    original = structure_pipeline.extract_chain

    def changed_after_extraction(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal() as db:
            structure = db.get(Structure, ctx.params["structure_id"])
            assert structure is not None
            if changed == "chain":
                structure.chain_id = "B"
            else:
                artifact = db.get(Artifact, structure.artifact_id)
                assert artifact is not None
                artifact.integrity_status = "LEGACY_MISMATCH"
            db.commit()
        return result

    monkeypatch.setattr(structure_pipeline, "extract_chain", changed_after_extraction)
    with pytest.raises(JobError) as error:
        asyncio.run(_execute(ctx))
    assert error.value.code == ("STRUCTURE_SOURCE_CHANGED" if changed == "chain" else "STRUCTURE_INPUT_INVALID")
    with SessionLocal() as db:
        assert _domain_state(db, ctx) == before
        job = db.get(Job, ctx.job_id)
        assert job is not None and job.status == "RUNNING"
