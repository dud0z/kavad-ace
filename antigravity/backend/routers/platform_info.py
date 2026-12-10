"""로그인 사용자에게 현재 API 환경의 기술 스택·버전을 제공한다."""
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from models import utcnow
from schemas import PlatformVersionsResponse
from services.tool_versions import collect_tools

router = APIRouter(tags=["Platform"])


@router.get("/system/versions", response_model=PlatformVersionsResponse)
def get_platform_versions(request: Request, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    # 연결된 DB 버전 메타데이터를 초기화한다. 스냅샷·분석 이력은 기록하지 않는다.
    db.connection()
    return {
        "application_version": request.app.version,
        "checked_at": utcnow(),
        "adapter_mode": settings.ADAPTER_MODE,
        "tools": [entry for entry in collect_tools(db, include_source=False)
                  if entry["category"] in ("runtime", "package", "database")],
    }
