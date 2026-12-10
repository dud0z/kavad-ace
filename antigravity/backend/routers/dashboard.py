"""인증된 공동 연구 공간의 결과 대시보드 조회."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database import get_db
from schemas import ResultsDashboard
from services.dashboard import results_dashboard

router = APIRouter(prefix="/dashboard", tags=["결과 대시보드"])


@router.get("/results", response_model=ResultsDashboard)
def get_results_dashboard(q: str = Query("", max_length=150), profile_id: int | None = Query(None, ge=1),
                          state: Literal["all", "both", "partial", "none"] = "all",
                          offset: int = Query(0, ge=0), limit: int = Query(10, ge=1, le=50),
                          db: Session = Depends(get_db)):
    return results_dashboard(db, query=q, profile_id=profile_id, state=state, offset=offset, limit=limit)
