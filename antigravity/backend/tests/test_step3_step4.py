"""
Step 3 (ColabFold 구조 예측) 및 Step 4 (DiscoTope-3.0 B-cell + MHC Class I T-cell 에피토프 분석) 테스트
"""
from pathlib import Path
from adapters.discotope_parser import parse_discotope_csv
from adapters.structure_predictor import get_structure_predictor
from adapters.mhc_predictor import get_mhc_predictor


def test_discotope_parser_with_fixture():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "discotope" / "7c4s_A_discotope3.csv"
    assert fixture_path.exists(), "DiscoTope fixture file must exist"

    content = fixture_path.read_bytes()
    records, summary = parse_discotope_csv(content, filename="7c4s_A_discotope3.csv", threshold=0.25)
    assert len(records) > 0

    # 14번 잔기(첫 유효 잔기) 확인 (gap 잔기 번호 보존)
    first = records[0]
    assert first["residue_number"] == 14
    assert first["chain"] == "A"
    assert first["residue_code_1"] == "G"
    assert first["score"] is not None

    assert summary["total_residues"] == len(records)
    assert summary["predicted_epitopes"] > 0
    assert "A" in summary["chains"]


def test_structure_predictor_mock(tmp_path):
    seq = "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG"
    predictor = get_structure_predictor("mock")
    res = predictor.predict(
        sequence=seq,
        out_dir=tmp_path,
        job_name="test_pred",
        num_models=1,
        num_recycles=1,
    )

    assert len(res.plddt_list) > 0
    assert 0.0 <= res.mean_plddt <= 100.0
    assert res.pdb_path.exists()
    assert res.scores_path.exists()


def test_mhc_predictor_mock():
    seq = "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG"
    alleles = ["HLA-A*02:01", "HLA-A*24:02"]
    predictor = get_mhc_predictor("mock")
    res = predictor.predict(sequence=seq, alleles=alleles, peptide_length=9, threshold_nm=500.0)

    assert len(res) > 0
    # 모든 결과가 9-mer인지 검증
    for row in res:
        assert len(row.peptide) == 9
        assert row.allele in alleles
        assert row.affinity_nm > 0


def test_pipeline_step3_step4_api_e2e(client, wait):
    # 1. 프로젝트 및 분석 Run 생성 (첫 번째 시드 프로파일)
    profiles = client.get("/api/pathogen-profiles").json()
    primary = profiles[0]
    project = client.post("/api/projects", json={"name": "Step3-4 Test", "pathogen_profile_id": primary["id"]}).json()
    run = client.post(f"/api/projects/{project['id']}/runs", json={"label": "s3s4"}).json()
    run_id = run["id"]
    assert run_id > 0

    # 2. Step 3: ColabFold 구조 예측 요청 (mock 모드)
    pred_req = client.post(
        f"/api/runs/{run_id}/structure-predict",
        json={"sequence_source": "profile_cvv", "num_models": 1, "num_recycles": 1},
    )
    assert pred_req.status_code in (200, 202)
    job_id = pred_req.json()["job_id"]

    # 작업 완료 대기
    job = wait(client, job_id, timeout=30.0)
    assert job["status"] == "SUCCEEDED"

    # 예측 구조 조회
    pred_struct = client.get(f"/api/runs/{run_id}/predicted-structure").json()
    assert pred_struct is not None
    assert pred_struct["mean_plddt"] > 50.0
    assert pred_struct["num_residues"] > 0
    assert len(pred_struct["plddt_scores"]) == pred_struct["num_residues"]

    # 3. Step 4: DiscoTope CSV 업로드
    fixture_csv = Path(__file__).resolve().parents[1] / "fixtures" / "discotope" / "7c4s_A_discotope3.csv"
    with open(fixture_csv, "rb") as f:
        upload_res = client.post(
            f"/api/runs/{run_id}/uploads/discotope",
            files={"file": ("7c4s_A_discotope3.csv", f, "text/csv")},
            data={"threshold": "0.25"},
        )
    assert upload_res.status_code == 200
    upload_data = upload_res.json()
    assert upload_data["total_residues"] > 0
    assert upload_data["predicted_epitopes"] > 0
    assert upload_data["validation_status"] == "VALIDATED"
    commit_res = client.post(f"/api/runs/{run_id}/uploads/discotope/{upload_data['upload_id']}/commit", json={})
    assert commit_res.status_code == 200
    assert commit_res.json()["validation_status"] == "COMMITTED"

    # 4. Step 4: T-cell 친화도 예측 요청
    tcell_req = client.post(
        f"/api/runs/{run_id}/tcell-predict",
        json={
            "sequence_source": "profile_cvv",
            "alleles": ["HLA-A*02:01", "HLA-A*24:02"],
            "peptide_length": 9,
            "threshold_nm": 500.0,
        },
    )
    assert tcell_req.status_code in (200, 202)
    tcell_job_id = tcell_req.json()["job_id"]
    tcell_job = wait(client, tcell_job_id, timeout=30.0)
    assert tcell_job["status"] == "SUCCEEDED"

    # 5. Step 4: 통합 에피토프 결과 조회
    epitopes_res = client.get(f"/api/runs/{run_id}/epitopes")
    assert epitopes_res.status_code == 200
    epitopes = epitopes_res.json()
    assert len(epitopes) > 0

    # B-cell 또는 T-cell 정보가 포함되어 있는지 검증
    has_bcell = any(row["bcell_score"] is not None for row in epitopes)
    has_tcell = any(row["tcell_best_affinity"] is not None for row in epitopes)
    assert has_bcell, "Should have B-cell scores from DiscoTope"
    assert has_tcell, "Should have T-cell affinity from MHC predictor"

    # 6. RunSummary에 예측 및 에피토프 통계가 반영되었는지 검증
    summary = client.get(f"/api/runs/{run_id}/summary").json()
    assert summary["prediction"] is not None
    assert summary["prediction"]["mean_plddt"] > 0
    assert summary["epitopes"] is not None
    assert summary["epitopes"]["total"] > 0
    assert summary["epitopes"]["bcell_count"] > 0
    assert summary["epitopes"]["tcell_count"] > 0


def test_predictors_fail_loudly_in_real_mode(monkeypatch):
    """real 모드에서 도구가 없으면 mock으로 대체하지 않고 실패해야 한다 (플랫폼 원칙)."""
    import shutil

    import pytest

    from adapters import mhc_predictor as mhc_mod
    from adapters import structure_predictor as sp_mod

    monkeypatch.setattr(sp_mod.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="ColabFold"):
        sp_mod.get_structure_predictor(mode="real")

    import builtins
    real_import = builtins.__import__
    def _deny_mhcflurry(name, *args, **kwargs):
        if name == "mhcflurry" or name.startswith("mhcflurry."):
            raise ImportError("No module named 'mhcflurry'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _deny_mhcflurry)
    with pytest.raises(RuntimeError, match="mhcflurry"):
        mhc_mod.get_mhc_predictor(mode="real")

    # mock 모드는 기존대로 동작
    assert sp_mod.get_structure_predictor(mode="mock").mode == "mock"
    assert mhc_mod.get_mhc_predictor(mode="mock").mode == "mock"
    assert shutil is not None


def test_mhc_placeholder_is_flagged():
    """녹화본이 덮지 못하는 서열은 자리표시자로 표시되어야 한다 (조용한 위조 금지)."""
    predictor = get_mhc_predictor(mode="mock")
    # fixture에 없는 임의 서열 → 자리표시자 경로
    results = predictor.predict("ACDEFGHIKLMNPQRSTVWY" * 2, alleles=["HLA-Z*99:99"], peptide_length=9)
    assert results, "자리표시자라도 결과 자체는 생성된다"
    assert all(r.is_placeholder for r in results), "자리표시자 값은 반드시 표시되어야 한다"


def test_epitopes_empty_without_predictions(client):
    """예측 결과가 없으면 가짜 자리표시자 행 대신 빈 목록을 돌려준다."""
    profiles = client.get("/api/pathogen-profiles").json()
    proj = client.post(
        "/api/projects",
        json={"name": "빈 에피토프 확인", "pathogen_profile_id": profiles[0]["id"]},
    ).json()
    run = client.post(f"/api/projects/{proj['id']}/runs", json={"label": "empty", "parameters": {}}).json()

    res = client.get(f"/api/runs/{run['id']}/epitopes")
    assert res.status_code == 200
    assert res.json() == []
