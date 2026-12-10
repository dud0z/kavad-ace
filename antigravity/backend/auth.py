"""로컬 계정 인증, 서버 세션, CSRF 및 사용자별 감사 기록."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from contextvars import ContextVar
from datetime import timedelta
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as StarletteRequest
from starlette.routing import Match, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from config import settings
from database import SessionLocal
from models import (AccountRequest, AnalysisRun, AppUser, Approval, AuditEvent, AuthSession,
                    Job, Notice, Project, SessionPresence, UploadFile, utcnow)
from services.access_security import client_context

COOKIE_NAME = "kavad_session"
PUBLIC_AUTH_PATHS = {"/api/auth/login", "/api/auth/register", "/api/auth/account-requests"}
PASSWORD_ITERATIONS = 600_000
current_actor: ContextVar[dict[str, Any] | None] = ContextVar("current_actor", default=None)
current_targets: ContextVar[dict[str, Any] | None] = ContextVar("current_targets", default=None)


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 128:
        raise ValueError("비밀번호는 12~128자로 입력해주세요.")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PASSWORD_ITERATIONS).hex()
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or not 1 <= int(iterations) <= 2_000_000 or len(password) > 128:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token: str) -> str:
    return hmac.new(token.encode(), b"kavad-session-csrf-v1", hashlib.sha256).hexdigest()


def user_view(user: AppUser) -> dict[str, Any]:
    return {"id": user.id, "username": user.username, "role": user.role,
            "active": user.active, "created_at": user.created_at.isoformat() + "Z"}


def authenticate(token: str, state: dict | None = None) -> dict[str, Any] | None:
    if not token or len(token) > 128:
        return None
    with SessionLocal() as db:
        session = db.get(AuthSession, token_hash(token))
        if session is None or session.expires_at <= utcnow():
            if state is not None:
                state["security_reason"] = "session_expired" if session else "session_invalid"
            return None
        user = db.get(AppUser, session.user_id)
        if user is None or not user.active:
            return None
        actor = user_view(user)
        presence = db.query(SessionPresence).filter_by(token_hash=session.token_hash).first()
        now = utcnow()
        if presence is None:
            presence = SessionPresence(token_hash=session.token_hash, last_seen_at=now, session_ref=uuid4().hex)
            db.add(presence)
            try:
                db.commit()
            except IntegrityError:
                # 기존 세션의 첫 동시 요청들이 같은 관리 ID를 추가한 경우만 무시한다.
                db.rollback()
                saved_presence = db.query(SessionPresence).filter_by(token_hash=session.token_hash).first()
                if saved_presence is None:
                    return None
                presence = saved_presence
        elif presence.last_seen_at <= now - timedelta(seconds=60) or presence.session_ref is None:
            context = (state or {}).get("client_context", {})
            db.query(SessionPresence).filter(SessionPresence.id == presence.id).update({SessionPresence.last_seen_at: now,
                                                       SessionPresence.last_ip: context.get("client_ip"),
                                                       SessionPresence.session_ref: presence.session_ref or uuid4().hex})
            db.commit()
        if state is not None:
            state["session_ref"] = presence.session_ref
        return actor


def revoke_sessions(db: Session, *, user_id: int | None = None, session_hash: str | None = None,
                    expired: bool = False) -> None:
    sessions = select(AuthSession.token_hash)
    if user_id is not None:
        sessions = sessions.where(AuthSession.user_id == user_id)
    elif session_hash is not None:
        sessions = sessions.where(AuthSession.token_hash == session_hash)
    elif expired:
        sessions = sessions.where(AuthSession.expires_at <= utcnow())
    else:
        raise ValueError("폐기할 세션 조건이 필요합니다.")
    # SQLite 격리 테스트에서도 외래키 CASCADE 설정에 의존하지 않고 정리한다.
    db.query(SessionPresence).filter(SessionPresence.token_hash.in_(sessions)).delete(synchronize_session=False)
    db.query(AuthSession).filter(AuthSession.token_hash.in_(sessions)).delete(synchronize_session=False)


def create_session(db: Session, user: AppUser, previous: str | None = None, context: dict | None = None) -> str:
    if previous:
        revoke_sessions(db, session_hash=token_hash(previous))
    revoke_sessions(db, expired=True)
    token = secrets.token_urlsafe(48)
    db.add(AuthSession(token_hash=token_hash(token), user_id=user.id,
                       expires_at=utcnow() + timedelta(hours=settings.AUTH_SESSION_HOURS)))
    db.flush()
    context = context or {}
    db.add(SessionPresence(token_hash=token_hash(token), last_seen_at=utcnow(), session_ref=uuid4().hex,
                           login_ip=context.get("client_ip"), last_ip=context.get("client_ip"),
                           user_agent=context.get("user_agent")))
    return token


def require_admin(request: Request) -> dict[str, Any]:
    actor = getattr(request.state, "actor", None)
    if actor is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    if actor["role"] != "admin":
        request.state.security_reason = "admin_role_required"
        raise HTTPException(403, "관리자 권한이 필요합니다.")
    return actor


@event.listens_for(Session, "before_flush")
def bind_authenticated_actor(db: Session, _context, _instances):
    """승인자·업로더·소유자는 요청 본문이 아닌 인증된 계정으로 기록한다."""
    actor = current_actor.get()
    if actor is None:
        return
    for row in db.new:
        if isinstance(row, Approval):
            row.user_name = actor["username"]
            row.user_id = actor["id"]
        elif isinstance(row, UploadFile):
            row.uploaded_by = actor["username"]
            row.uploaded_by_user_id = actor["id"]
        elif isinstance(row, Project):
            row.owner_name = actor["username"]
            row.owner_user_id = actor["id"]


@event.listens_for(Session, "after_flush")
def record_created_targets(db: Session, _context):
    targets = current_targets.get()
    if targets is None:
        return
    for row in db.new:
        if isinstance(row, (AccountRequest, AppUser, Notice, Project, AnalysisRun, Job, UploadFile, Approval)):
            created = targets.setdefault("created", [])
            if len(created) < 20:
                created.append({"type": row.__tablename__, "id": row.id})


def append_audit(scope: Scope, actor: dict[str, Any] | None, status: int) -> None:
    state = scope.get("state", {})
    route = state.get("audit_route", getattr(scope.get("route"), "path", "unmatched"))
    if scope["path"].startswith("/api/") and route != "unmatched" and not route.startswith("/api/"):
        route = "/api" + route
    # 본문/쿠키/검색어/파일명은 저장하지 않는다. 실패한 로그인도 이 형식만 기록한다.
    params = state.get("audit_path_params", scope.get("path_params", {}))
    targets = {key: value for key, value in params.items()
               if key.endswith("_id") and isinstance(value, (str, int))}
    targets.update(state.get("audit_target", {}))
    with SessionLocal() as db:
        db.add(AuditEvent(user_id=actor["id"] if actor else None,
                          username=actor["username"] if actor else None,
                          method=scope["method"], route=route, target_json=targets,
                          status_code=status, request_id=scope.get("state", {}).get("request_id", uuid4().hex)))
        db.commit()


class AuthenticationMiddleware:
    def __init__(self, app: ASGIApp, api_routers: tuple[APIRouter, ...]):
        self.app = app
        # 등록된 라우트만 실행 없이 대조하여 인증에서 차단된 요청의 대상도 식별한다.
        self.audit_routes = [Route(settings.API_V1_STR + route.path, endpoint=route.endpoint,
                                   methods=route.methods)
                             for router in api_routers for route in router.routes
                             if hasattr(route, "path") and hasattr(route, "methods") and hasattr(route, "endpoint")]

    def resolve_audit_route(self, scope: Scope) -> None:
        state = scope.setdefault("state", {})
        if scope["path"] in ("/docs", "/redoc", "/openapi.json"):
            state["audit_route"] = scope["path"]
            return
        for route in self.audit_routes:
            match, child_scope = route.matches(scope)
            if match in (Match.FULL, Match.PARTIAL):
                state["audit_route"] = route.path
                state["audit_path_params"] = child_scope.get("path_params", {})
                return

    @staticmethod
    def should_audit(scope: Scope) -> bool:
        # 상태 폴링 대신 변경 작업과 파일 조회·반출을 영속 감사에 기록한다.
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            return True
        path = scope["path"].rstrip("/")
        return path.rsplit("/", 1)[-1] in ("download", "export", "file", "pdb-file") or path in (
            "/api/auth/audit-events", "/api/auth/users", "/api/auth/sessions", "/api/auth/account-requests",
            "/api/admin/security/access-events", "/api/admin/security/overview",
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or not scope["path"].startswith(("/api", "/docs", "/redoc", "/openapi.json")):
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        if path == "/api/health" or method == "OPTIONS":
            return await self.app(scope, receive, send)
        request = StarletteRequest(scope)
        raw_token = request.cookies.get(COOKIE_NAME, "")
        state = scope.setdefault("state", {})
        state["client_context"] = client_context(scope)
        actor = await run_in_threadpool(authenticate, raw_token, state)
        state["actor"] = actor
        self.resolve_audit_route(scope)
        mutation = method not in ("GET", "HEAD", "OPTIONS")
        public_request = (method == "POST" and path in PUBLIC_AUTH_PATHS) or (method == "GET" and path == "/api/notices")
        origin = request.headers.get("origin")
        error = None
        if mutation and origin is not None and origin not in settings.CORS_ORIGINS:
            error = (403, "허용되지 않은 요청 출처입니다.")
            state["security_reason"] = "origin_rejected"
        elif actor is None and not public_request:
            error = (401, "로그인이 필요합니다.")
            state.setdefault("security_reason", "authentication_required")
        elif actor is not None and mutation and path != "/api/auth/login" and not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), csrf_token(raw_token).encode()):
            error = (403, "요청 검증 토큰이 올바르지 않습니다. 다시 로그인해주세요.")
            state["security_reason"] = "csrf_rejected"
        elif actor is not None and actor["role"] != "admin" and (
            (mutation and any(path.rstrip("/") == prefix or path.startswith(prefix + "/")
                              for prefix in ("/api/antigen-profiles", "/api/pathogen-profiles")))
            or path.rstrip("/") == "/api/admin/profiles" or path.startswith("/api/admin/profiles/")
        ):
            error = (403, "프로파일 관리는 관리자 권한이 필요합니다.")
            state["security_reason"] = "admin_role_required"
        if error:
            await run_in_threadpool(append_audit, scope, actor, error[0])
            return await JSONResponse({"detail": error[1]}, status_code=error[0],
                                      headers={"Cache-Control": "no-store"})(scope, receive, send)
        context_token = current_actor.set(actor)
        state.setdefault("audit_target", {})
        targets_token = current_targets.set(state["audit_target"])
        audited = False

        async def audited_send(message: Message):
            nonlocal audited
            if message["type"] == "http.response.start":
                audit_actor = state.get("actor")
                if self.should_audit(scope) or message["status"] >= 400:
                    await run_in_threadpool(append_audit, scope, audit_actor, message["status"])
                audited = True
                headers = [(key, value) for key, value in message.get("headers", []) if key.lower() != b"cache-control"]
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(message)

        try:
            await self.app(scope, receive, audited_send)
        except Exception:
            if not audited:
                await run_in_threadpool(append_audit, scope, state.get("actor"), 500)
            raise
        finally:
            current_actor.reset(context_token)
            current_targets.reset(targets_token)
