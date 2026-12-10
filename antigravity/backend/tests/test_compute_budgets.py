"""작은 설치 예산과 공개 fixture로 큰 할당 이전의 공통 경계를 검증한다."""
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from adapters import alignment_engine, mhc_predictor
from adapters.alignment_engine import AlignInput, PairStats
from config import settings
from job_engine import JobContext, JobError
from models import AnalysisRun
from routers import prediction_pipeline
from routers.profiles import load_default_profiles
from schemas import TCellPredictRequest


def public_sequence():
    return load_default_profiles()[0]["cvv_config_json"]["sequence"]


def unexpected(*_args, **_kwargs):
    raise AssertionError("예산 초과 입력이 할당·도구 호출 경계에 도달했습니다.")


def test_direct_pairwise_rejects_before_native_or_copy(monkeypatch):
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_PAIR_CELLS", 24)
    monkeypatch.setattr(alignment_engine, "make_aligner", unexpected)
    with pytest.raises(JobError) as error:
        alignment_engine.pairwise_stats("W" * 4, "W" * 4)
    assert error.value.code == "RESOURCE_BUDGET_EXCEEDED"


def test_pairwise_exact_budget_preserves_public_input(monkeypatch):
    sequence = public_sequence()[:20]
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_PAIR_CELLS", (len(sequence) + 1) ** 2)
    result = alignment_engine.pairwise_stats(sequence, sequence)
    assert result.identity == 100 and result.ref_aligned == sequence


def test_raw_input_budget_applies_before_normalization(monkeypatch):
    monkeypatch.setattr(settings, "COMPUTE_MAX_INPUT_CHARS", 8)
    monkeypatch.setattr(alignment_engine.re, "sub", unexpected)
    with pytest.raises(JobError, match="입력 예산"):
        alignment_engine.clean_sequence(" " * 9)


def test_alignment_aggregate_rejects_before_first_pair(monkeypatch):
    sequence = public_sequence()[:20]
    one_pair = (len(sequence) + 1) ** 2
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_TOTAL_CELLS", 2 * one_pair - 1)
    monkeypatch.setattr(alignment_engine, "make_aligner", unexpected)
    with pytest.raises(JobError, match="합계"):
        alignment_engine.align([AlignInput(str(i), "공개", sequence) for i in range(2)], "공개", sequence)


def test_alignment_consensus_counts_toward_total_budget(monkeypatch):
    sequence = public_sequence()[:20]
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_TOTAL_CELLS", 2 * (len(sequence) + 1) ** 2)
    calls = []

    def fake_pair(reference, query, _aligner=None):
        calls.append((reference, query))
        return PairStats(100.0, 100.0, len(reference), len(reference), reference, query)

    monkeypatch.setattr(alignment_engine, "pairwise_stats", fake_pair)
    with pytest.raises(JobError, match="합계"):
        alignment_engine.align([AlignInput(str(i), "공개", sequence) for i in range(2)], "공개", sequence)
    assert len(calls) == 2


def test_alignment_result_minimum_rejected_before_native(monkeypatch):
    sequence = public_sequence()[:20]
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_OUTPUT_CHARS", len(sequence) * 2 - 1)
    monkeypatch.setattr(alignment_engine, "make_aligner", unexpected)
    with pytest.raises(JobError, match="출력 예산"):
        alignment_engine.align([AlignInput("1", "공개", sequence)], "공개", sequence)


def test_star_merge_insertion_bound_checked_before_rows(monkeypatch):
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_OUTPUT_CHARS", 7)
    with pytest.raises(JobError, match="출력 예산"):
        alignment_engine.star_merge("AB", [("A--B", "AXXB")])


@pytest.mark.parametrize("predictor_type", [mhc_predictor.MockMhcPredictor, mhc_predictor.RealMhcPredictor])
def test_mhc_combination_budget_guards_both_adapter_entries(monkeypatch, predictor_type):
    sequence = public_sequence()[:20]
    monkeypatch.setattr(settings, "MHC_MAX_BINDINGS", 23)
    predictor = predictor_type()
    if isinstance(predictor, mhc_predictor.RealMhcPredictor):
        monkeypatch.setattr(predictor, "_load_predictor", unexpected)
    with pytest.raises(JobError) as error:
        predictor.predict(sequence, ["TEST-A", "TEST-B"], peptide_length=9)
    assert error.value.code == "RESOURCE_BUDGET_EXCEEDED"


def test_mhc_exact_output_and_blank_fallback_preserve_placeholder(monkeypatch, tmp_path):
    sequence = public_sequence()[:12]
    monkeypatch.setattr(settings, "MHC_MAX_BINDINGS", 4)
    predictor = mhc_predictor.MockMhcPredictor()
    predictor.fixture_file = tmp_path / "없는_녹화본.json"
    result = predictor.predict(sequence, ["  "], peptide_length=9)
    assert len(result) == 4
    assert all(row.is_placeholder and row.allele == "HLA-A*02:01" for row in result)
    assert predictor.predict(sequence[:8], []) == []


def test_fixture_actual_rows_cannot_bypass_result_budget(monkeypatch, tmp_path):
    sequence = public_sequence()[:9]
    row = {"pos": 1, "length": 9, "peptide": sequence, "allele": "HLA-A*02:01",
           "affinity_nm": 100.0, "percentile_rank": 1.0}
    fixture = tmp_path / "공개_녹화본.json"
    fixture.write_text(json.dumps([row, row]), encoding="utf-8")
    predictor = mhc_predictor.MockMhcPredictor()
    predictor.fixture_file = fixture
    monkeypatch.setattr(settings, "MHC_MAX_BINDINGS", 1)
    with pytest.raises(JobError, match="녹화본 결과 수"):
        predictor.predict(sequence, ["HLA-A*02:01"])


@pytest.mark.parametrize("alleles", [["A", "B", "C"], ["A", 3], {"A": "B"}])
def test_mhc_list_shape_and_count_rejected_before_normalization(monkeypatch, alleles):
    monkeypatch.setattr(settings, "MHC_MAX_ALLELES", 2)
    with pytest.raises(JobError):
        mhc_predictor.validate_mhc_workload(public_sequence()[:20], alleles)


def test_mhc_combined_input_budget_and_unicode_expansion(monkeypatch):
    monkeypatch.setattr(settings, "COMPUTE_MAX_INPUT_CHARS", 12)
    with pytest.raises(JobError, match="입력 합계"):
        mhc_predictor.validate_mhc_workload("W" * 12, ["A"])
    monkeypatch.setattr(settings, "COMPUTE_MAX_INPUT_CHARS", 5)
    with pytest.raises(JobError, match="정규화된 입력"):
        mhc_predictor.check_sequence_budget("ﬃ" * 3)


class EmptyStructureDatabase:
    def query(self, _model):
        return self

    def filter(self, *_conditions):
        return self

    def first(self):
        return None


@pytest.mark.parametrize("source", ["custom", "profile_cvv", "representative_chain"])
def test_api_checks_final_resolved_sequence_before_enqueue(monkeypatch, source):
    sequence = public_sequence()
    run = SimpleNamespace(id=1, profile_snapshot_json={"cvv_config": {"sequence": sequence}}, parameters_json={})
    monkeypatch.setattr(settings, "MHC_MAX_BINDINGS", 1)
    monkeypatch.setattr(prediction_pipeline, "get_run_or_404", lambda *_args: run)
    monkeypatch.setattr(prediction_pipeline.job_engine, "enqueue", unexpected)
    request = TCellPredictRequest(sequence_source=source, custom_sequence=sequence)
    with pytest.raises(HTTPException) as error:
        prediction_pipeline.trigger_tcell_prediction(1, request, cast(Session, EmptyStructureDatabase()))
    assert error.value.status_code == 422 and "RESOURCE_BUDGET_EXCEEDED" in error.value.detail


def test_api_checks_snapshot_list_fallback_before_enqueue(monkeypatch):
    run = SimpleNamespace(id=1, profile_snapshot_json={
        "cvv_config": {"sequence": public_sequence()}, "hla": {"alleles": ["A", "B"]},
    }, parameters_json={})
    monkeypatch.setattr(settings, "MHC_MAX_ALLELES", 1)
    monkeypatch.setattr(prediction_pipeline, "get_run_or_404", lambda *_args: run)
    monkeypatch.setattr(prediction_pipeline.job_engine, "enqueue", unexpected)
    with pytest.raises(HTTPException) as error:
        prediction_pipeline.trigger_tcell_prediction(1, TCellPredictRequest(), cast(Session, EmptyStructureDatabase()))
    assert error.value.status_code == 422


def test_consensus_resolver_checks_stored_input_before_copy(monkeypatch):
    run = SimpleNamespace(id=1, profile_snapshot_json={}, parameters_json={"latest_alignment_job": "J-test"})
    monkeypatch.setattr(settings, "COMPUTE_MAX_INPUT_CHARS", 20)

    class ConsensusDatabase(EmptyStructureDatabase):
        def get(self, _model, _job_id):
            return SimpleNamespace(result_json={"consensus": public_sequence()})

    with pytest.raises(HTTPException) as error:
        prediction_pipeline._resolve_sequence(cast(Session, ConsensusDatabase()), cast(AnalysisRun, run), "consensus", None)
    assert error.value.status_code == 422


def test_worker_rechecks_saved_parameters_before_loading_tool(monkeypatch):
    monkeypatch.setattr(settings, "MHC_MAX_BINDINGS", 1)
    monkeypatch.setattr(prediction_pipeline, "get_mhc_predictor", unexpected)
    context = SimpleNamespace(run_id=1, params={"sequence": public_sequence(), "alleles": ["A"]}, progress=unexpected)
    execution = prediction_pipeline._tcell_predict_job(cast(JobContext, context))
    assert inspect.iscoroutine(execution)
    try:
        # 첫 비동기 구간 전에 거부되어야 하므로 이벤트 루프나 워커가 필요하지 않다.
        with pytest.raises(JobError) as error:
            execution.send(None)
        assert error.value.code == "RESOURCE_BUDGET_EXCEEDED"
    finally:
        execution.close()


def test_mafft_output_is_file_bounded_and_temporary_files_removed(monkeypatch, tmp_path):
    temporary_directory = alignment_engine.tempfile.TemporaryDirectory
    monkeypatch.setattr(alignment_engine.tempfile, "TemporaryDirectory", lambda: temporary_directory(dir=tmp_path))
    monkeypatch.setattr(settings, "ALIGNMENT_MAX_OUTPUT_CHARS", 8)

    def fake_run(_arguments, *, stdout, stderr, **kwargs):
        assert "capture_output" not in kwargs
        stdout.write(">REF\n" + public_sequence() + "\n")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(alignment_engine.subprocess, "run", fake_run)
    with pytest.raises(JobError, match="출력 예산"):
        alignment_engine._run_mafft("검증용_실행기", [("REF", public_sequence())])
    assert not list(tmp_path.iterdir())


def test_mafft_normal_public_output_is_preserved(monkeypatch):
    sequence = public_sequence()[:20]

    def fake_run(_arguments, *, stdout, stderr, **_kwargs):
        stdout.write(f">REF\n{sequence}\n>S0\n{sequence}\n")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(alignment_engine.subprocess, "run", fake_run)
    assert alignment_engine._run_mafft("검증용_실행기", [("REF", sequence)]) == {"REF": sequence, "S0": sequence}


def test_mafft_timeout_cleans_temporary_files(monkeypatch, tmp_path):
    temporary_directory = alignment_engine.tempfile.TemporaryDirectory
    monkeypatch.setattr(alignment_engine.tempfile, "TemporaryDirectory", lambda: temporary_directory(dir=tmp_path))

    def timed_out(*_args, **_kwargs):
        raise alignment_engine.subprocess.TimeoutExpired("검증용_실행기", 1)

    monkeypatch.setattr(alignment_engine.subprocess, "run", timed_out)
    with pytest.raises(JobError) as error:
        alignment_engine._run_mafft("검증용_실행기", [("REF", public_sequence())])
    assert error.value.code == "MAFFT_TIMEOUT" and not list(tmp_path.iterdir())


def test_representative_budget_failure_is_not_silently_replaced(monkeypatch):
    sequence = public_sequence()
    run = SimpleNamespace(id=1, profile_snapshot_json={"cvv_config": {"sequence": sequence[:10]}}, parameters_json={})
    pdb_path = settings.FIXTURE_DIR / "rcsb" / "H5N1" / "3S12.pdb"
    assert Path(pdb_path).exists()
    monkeypatch.setattr(settings, "COMPUTE_MAX_INPUT_CHARS", 20)

    class RepresentativeDatabase(EmptyStructureDatabase):
        def first(self):
            return SimpleNamespace(artifact_path=str(pdb_path), pdb_id="3S12", chain_id="A")

    with pytest.raises(HTTPException) as error:
        prediction_pipeline._resolve_sequence(cast(Session, RepresentativeDatabase()), cast(AnalysisRun, run), "representative_chain", None)
    assert error.value.status_code == 422
