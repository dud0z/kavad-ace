"""공개 출력 레코드의 좌표를 추정하거나 다른 체인과 합치지 않는지 검사한다."""
from database import SessionLocal, ensure_schema
from models import AnalysisRun, EpitopePrediction, Project
from routers.prediction_pipeline import get_integrated_epitopes
from adapters.discotope_parser import parse_discotope_csv
from routers.profiles import seed_profiles
from services.result_batches import new_batch


def test_missing_chain_is_not_assumed_to_be_a():
    rows, _ = parse_discotope_csv(b"res_id,residue,score\n7,A,0.1\n", "public.csv")
    assert rows[0]["chain"] == ""


def test_public_file_coordinates_remain_separate():
    ensure_schema()
    with SessionLocal() as db:
        seed_profiles(db)
        project = Project(name="좌표 메타데이터 검사", pathogen_profile_id=1)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={})
        db.add(run)
        db.flush()
        batch = new_batch(db, run.id, "B_CELL")
        for chain, insertion in (("A", ""), ("B", ""), ("A", "B"), ("", "")):
            db.add(EpitopePrediction(run_id=run.id, batch_id=batch.id, epitope_type="B_CELL", method="파일 파싱", residue_number=7,
                                    residue_code_1="A", score=0.1, is_epitope=False,
                                    metadata_json={"chain": chain, "insertion_code": insertion}))
        db.commit()
        rows = get_integrated_epitopes(run.id, db)
        assert len(rows) == 4
        assert {(row.pos, row.chain_id, row.insertion_code) for row in rows} == {
            (7, "A", None), (7, "B", None), (7, "A", "B"), (7, None, None),
        }
