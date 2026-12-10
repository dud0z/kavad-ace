"""업로드 논리 예약과 저장소 파일시스템의 실제 여유를 구분해 관측한다."""
import shutil

from sqlalchemy.orm import Session

from config import settings
from models import utcnow


def storage_status(db: Session) -> dict:
    from services.upload_sessions import sum_upload_reservations
    budget = settings.UPLOAD_STAGING_BUDGET_MB * 1024 ** 2
    floor = settings.UPLOAD_MIN_FREE_MB * 1024 ** 2
    result = {"state": "UNKNOWN", "budget_bytes": budget, "min_free_bytes": floor,
        "index_budget_bytes": settings.UPLOAD_INDEX_BUDGET_MB * 1024 ** 2,
        "session_ttl_seconds": settings.UPLOAD_SESSION_TTL_SECONDS,
        "reserved_bytes": None, "outstanding_bytes": None, "reservation_count": None,
        "filesystem_total_bytes": None, "filesystem_free_bytes": None, "admission_available_bytes": None,
        "checked_at": utcnow().isoformat() + "Z", "error_code": None}
    try:
        reserved, outstanding, count = sum_upload_reservations(db)
        if min(reserved, outstanding, count) < 0:
            raise ValueError("저장 예약 장부의 음수 값")
        usage = shutil.disk_usage(settings.UPLOAD_STAGING_DIR)
        result.update(state="KNOWN", reserved_bytes=reserved, outstanding_bytes=outstanding, reservation_count=count,
            filesystem_total_bytes=usage.total, filesystem_free_bytes=usage.free,
            admission_available_bytes=max(0, min(budget - reserved, usage.free - floor - outstanding)))
    except (OSError, ValueError, TypeError, OverflowError):
        result["error_code"] = "STORAGE_OBSERVATION_UNAVAILABLE"
    return result
