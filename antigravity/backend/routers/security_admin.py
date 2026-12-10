"""보관 기한이 있는 접속 기록과 관리자 보안 현황."""
from datetime import datetime, timedelta
from ipaddress import ip_address
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from auth import require_admin
from config import settings
from database import get_db
from models import AccessEvent, utcnow
from services.access_security import capture_health
from services.admin_filters import utc_range

router = APIRouter(prefix="/admin/security", tags=["접속 보안"], dependencies=[Depends(require_admin)])
EventType = Literal["request", "login_success", "login_failure", "login_throttled", "login_problem", "logout", "access_denied",
                    "csrf_rejected", "origin_rejected", "rate_limited", "server_error", "session_revoked", "file_access"]


def access_view(row: AccessEvent) -> dict:
    return {key: getattr(row, key) for key in (
        "id", "request_id", "user_id", "username", "attempted_username", "session_ref", "client_ip", "ip_source",
        "user_agent", "method", "route", "status_code", "duration_ms", "event_type", "reason",
    )} | {"created_at": row.created_at.isoformat() + "Z"}


@router.get("/access-events")
def access_events(username: str = Query("", max_length=64), client_ip: str = Query("", max_length=45),
                  session_ref: str = Query("", max_length=32), request_id: str = Query("", max_length=64),
                  event_type: EventType | None = None, outcome: Literal["success", "error"] | None = None,
                  since: datetime | None = None, until: datetime | None = None,
                  offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)):
    start, end = utc_range(since, until)
    query = db.query(AccessEvent).filter(AccessEvent.created_at >= utcnow() - timedelta(days=settings.ACCESS_RETENTION_DAYS))
    if username.strip():
        query = query.filter(or_(AccessEvent.username.contains(username.strip(), autoescape=True),
                                 AccessEvent.attempted_username.contains(username.strip(), autoescape=True)))
    if client_ip.strip():
        try:
            address = str(ip_address(client_ip.strip()))
        except ValueError:
            raise HTTPException(422, "올바른 IPv4 또는 IPv6 주소를 입력해주세요.") from None
        query = query.filter(AccessEvent.client_ip == address)
    for column, value in ((AccessEvent.session_ref, session_ref), (AccessEvent.request_id, request_id)):
        if value.strip():
            query = query.filter(column == value.strip())
    if event_type == "login_problem":
        query = query.filter(AccessEvent.event_type.in_(["login_failure", "login_throttled"]))
    elif event_type:
        query = query.filter(AccessEvent.event_type == event_type)
    if outcome:
        query = query.filter(AccessEvent.status_code < 400 if outcome == "success" else AccessEvent.status_code >= 400)
    if start:
        query = query.filter(AccessEvent.created_at >= start)
    if end:
        query = query.filter(AccessEvent.created_at < end)
    rows = query.order_by(AccessEvent.id.desc()).offset(offset).limit(limit).all()
    return {"total": query.count(), "offset": offset, "limit": limit, "items": [access_view(row) for row in rows]}


@router.get("/overview")
def security_overview(db: Session = Depends(get_db)):
    now = utcnow()
    recent = db.query(AccessEvent).filter(AccessEvent.created_at >= now - timedelta(hours=24))
    counts = dict(recent.with_entities(AccessEvent.event_type, func.count(AccessEvent.id)).group_by(AccessEvent.event_type).all())
    failures = recent.filter(AccessEvent.event_type.in_(["login_failure", "login_throttled"]))
    sources = failures.with_entities(AccessEvent.client_ip, func.count(AccessEvent.id).label("count")).group_by(
        AccessEvent.client_ip).order_by(func.count(AccessEvent.id).desc()).limit(5).all()
    oldest = db.query(func.min(AccessEvent.created_at)).scalar()
    return {"checked_at": now.isoformat() + "Z", "period_hours": 24, "counts": counts,
            "failure_sources": [{"client_ip": address, "count": count} for address, count in sources],
            "retention_days": settings.ACCESS_RETENTION_DAYS,
            "expired_pending": db.query(AccessEvent).filter(AccessEvent.created_at < now - timedelta(days=settings.ACCESS_RETENTION_DAYS)).count(),
            "oldest_at": oldest.isoformat() + "Z" if oldest else None,
            "capture": dict(capture_health), "trusted_proxy_cidrs": settings.SECURITY_TRUSTED_PROXY_CIDRS}
