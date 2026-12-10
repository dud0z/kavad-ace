"""결과 이력은 추가하고 현재 포인터만 교체한다. 분석 계산에는 관여하지 않는다."""
from sqlalchemy.orm import Session
from models import AnalysisRun, EpitopePrediction, ResultBatch


def current_predictions(db: Session, run_id: int, kind: str | None = None):
    query = db.query(EpitopePrediction).join(ResultBatch, EpitopePrediction.batch_id == ResultBatch.id).filter(
        EpitopePrediction.run_id == run_id, ResultBatch.is_current.is_(True))
    return query.filter(EpitopePrediction.epitope_type == kind) if kind else query


def new_batch(db: Session, run_id: int, kind: str, **provenance) -> ResultBatch:
    db.query(AnalysisRun.id).filter_by(id=run_id).with_for_update().one()
    db.query(ResultBatch).filter_by(run_id=run_id, epitope_type=kind, is_current=True).update({"is_current": False})
    batch = ResultBatch(run_id=run_id, epitope_type=kind, **provenance)
    db.add(batch)
    db.flush()
    return batch
