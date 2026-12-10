"""접속 메타데이터 수집과 신뢰 프록시 경계. 인증 토큰과 요청 내용은 읽지 않는다."""
import logging
from ipaddress import ip_address, ip_network
from uuid import uuid4

from starlette.requests import Request
from starlette.types import Scope

from config import settings
from database import SessionLocal
from models import AccessEvent, utcnow

logger = logging.getLogger("kavad.security")
capture_health: dict = {"last_success_at": None, "last_failure_at": None, "failures": 0}


def clean_agent(value: str | None) -> str | None:
    return "".join(char for char in (value or "") if char.isprintable())[:256] or None


def client_context(scope: Scope) -> dict:
    request = Request(scope)
    try:
        peer = ip_address(scope["client"][0])
    except (KeyError, ValueError, TypeError):
        return {"client_ip": None, "ip_source": "unknown", "user_agent": clean_agent(request.headers.get("user-agent"))}
    networks = [ip_network(value, strict=False) for value in settings.SECURITY_TRUSTED_PROXY_CIDRS]
    def trusted(addr):
        return any(addr in network for network in networks)
    address, source = peer, "peer"
    forwarded = request.headers.get("x-forwarded-for", "")
    if trusted(peer) and forwarded and len(forwarded) <= 1024:
        try:
            chain = [ip_address(value.strip()) for value in forwarded.split(",")]
            if len(chain) > 20:
                raise ValueError("프록시 홉 수 초과")
            for candidate in reversed(chain):
                if not trusted(address):
                    break
                address, source = candidate, "forwarded"
        except ValueError:
            address, source = peer, "peer"
    return {"client_ip": str(address), "ip_source": source, "user_agent": clean_agent(request.headers.get("user-agent"))}


def event_type(scope: Scope, status: int) -> str:
    state = scope.get("state", {})
    path = scope.get("path", "").rstrip("/")
    if path == "/api/auth/login":
        return "login_success" if status < 400 else "login_throttled" if status == 429 else "login_failure"
    if path == "/api/auth/logout" and status < 400:
        return "logout"
    if state.get("security_reason") in ("csrf_rejected", "origin_rejected"):
        return state["security_reason"]
    if status in (401, 403):
        return "access_denied"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "server_error"
    if scope.get("method") == "DELETE" and path.startswith("/api/auth/sessions/") and status < 400:
        return "session_revoked"
    if path.rsplit("/", 1)[-1] in ("download", "export", "file", "pdb-file"):
        return "file_access"
    return "request"


def record_access(scope: Scope, status: int, duration_ms: float) -> None:
    state = scope.get("state", {})
    actor = state.get("actor") or {}
    context = state.get("client_context") or client_context(scope)
    route = state.get("audit_route", getattr(scope.get("route"), "path", "unmatched"))
    # 존재하지 않는 경로 원문에는 임의 식별자·비밀이 들어갈 수 있어 보관하지 않는다.
    if route != "unmatched" and scope["path"].startswith("/api/") and not route.startswith("/api/"):
        route = "/api" + route
    try:
        with SessionLocal() as db:
            db.add(AccessEvent(request_id=state.get("request_id", uuid4().hex),
                               user_id=actor.get("id"), username=actor.get("username"),
                               attempted_username=state.get("attempted_username"),
                               session_ref=state.get("session_ref"), **context,
                               method=scope["method"][:12], route=route[:255], status_code=status,
                               duration_ms=max(0, duration_ms), event_type=event_type(scope, status),
                               reason=state.get("security_reason")))
            db.commit()
        capture_health["last_success_at"] = utcnow().isoformat() + "Z"
    except Exception:
        # 관측 장애가 업무 응답을 바꾸지 않게 하고 운영자에게 수집 공백을 표시한다.
        capture_health["failures"] += 1
        capture_health["last_failure_at"] = utcnow().isoformat() + "Z"
        logger.error("접속 기록 저장 실패: 관리자 수집 상태 확인 필요")
