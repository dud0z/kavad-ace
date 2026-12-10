"""로그인·로그아웃, 관리자 계정 관리 및 감사 이력 조회 API."""
import hashlib
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import (COOKIE_NAME, create_session, csrf_token, hash_password,
                  require_admin, revoke_sessions, token_hash, user_view, verify_password)
from config import settings
from database import get_db
from models import AccessEvent, AccountRequest, AppUser, AuditEvent, AuthSession, LoginThrottle, SessionPresence, utcnow
from services.access_security import client_context
from services.admin_filters import utc_range

router = APIRouter(prefix="/auth", tags=["계정·감사"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: SecretStr

    @field_validator("username")
    @classmethod
    def normalized_username(cls, value: str) -> str:
        return value.lower()


class UserCreate(LoginRequest):
    role: Literal["admin", "researcher"] = "researcher"


class UserUpdate(BaseModel):
    role: Literal["admin", "researcher"] | None = None
    active: bool | None = None
    password: SecretStr | None = None


class AccountChangeRequest(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    kind: Literal["password_reset", "username_change"]
    requested_username: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    new_password: SecretStr | None = None

    @field_validator("username", "requested_username")
    @classmethod
    def normalize_names(cls, value: str | None) -> str | None:
        return value.lower() if value is not None else None


class AccountReview(BaseModel):
    verification_confirmed: bool = False
    note: str | None = Field(default=None, max_length=1000)


ACCEPTED_MESSAGE = {"message": "신청을 접수했습니다. 관리자 확인 후 처리합니다."}


def _account_request_view(row: AccountRequest) -> dict:
    return {"id": row.id, "kind": row.kind, "status": row.status, "username": row.username,
            "requested_username": row.requested_username, "requested_by_user_id": row.requested_by_user_id,
            "target_user_id": row.target_user_id,
            "requires_identity_verification": row.kind != "signup" and row.requested_by_user_id is None,
            "verification_confirmed": row.verification_confirmed,
            "created_at": row.created_at.isoformat() + "Z",
            "processed_at": row.processed_at.isoformat() + "Z" if row.processed_at else None,
            "processed_by_user_id": row.processed_by_user_id, "admin_note": row.admin_note}


def _limit_public_requests(request: Request, db: Session, bucket: str) -> None:
    peer = client_context(request.scope)["client_ip"] or "unknown"
    key = hashlib.sha256(f"{bucket}:{peer}".encode()).hexdigest()
    now = utcnow()
    throttle = db.query(LoginThrottle).filter_by(key=key).with_for_update().first()
    if throttle is None:
        throttle = LoginThrottle(key=key, failed_count=0, window_started_at=now)
        db.add(throttle)
    elif throttle.window_started_at <= now - timedelta(minutes=15):
        throttle.window_started_at, throttle.failed_count = now, 0
    if throttle.failed_count >= 10:
        raise HTTPException(429, "신청이 반복되었습니다. 15분 뒤 다시 시도해주세요.")
    throttle.failed_count += 1
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        db.query(LoginThrottle).filter_by(key=key).update({LoginThrottle.failed_count: LoginThrottle.failed_count + 1})
        db.commit()


def _password_hash(password: SecretStr) -> str:
    try:
        return hash_password(password.get_secret_value())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _close_other_change_requests(db: Session, user_id: int, reviewer_id: int, keep_id: int | None = None) -> None:
    query = db.query(AccountRequest).filter(AccountRequest.target_user_id == user_id,
                                           AccountRequest.status == "pending",
                                           AccountRequest.kind != "signup")
    if keep_id is not None:
        query = query.filter(AccountRequest.id != keep_id)
    query.update({AccountRequest.status: "rejected", AccountRequest.password_hash: None,
                  AccountRequest.processed_at: utcnow(), AccountRequest.processed_by_user_id: reviewer_id,
                  AccountRequest.admin_note: "다른 계정 변경이 처리되어 이전 신청을 취소했습니다."}, synchronize_session=False)


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    # 명시적으로 신뢰한 프록시 경계 안에서만 전달 주소를 사용한다.
    request.state.attempted_username = body.username
    peer = client_context(request.scope)["client_ip"] or "unknown"
    key = hashlib.sha256(peer.encode()).hexdigest()
    throttle = db.query(LoginThrottle).filter_by(key=key).with_for_update().first()
    now = utcnow()
    if throttle is not None and throttle.window_started_at <= now - timedelta(minutes=15):
        throttle.failed_count = 0
        throttle.window_started_at = now
    if throttle is not None and throttle.failed_count >= 10:
        raise HTTPException(429, "로그인 실패가 반복되었습니다. 15분 뒤 다시 시도해주세요.")
    user = db.query(AppUser).filter_by(username=body.username).first()
    encoded = user.password_hash if user else "pbkdf2_sha256$600000$dummy$" + "0" * 64
    valid = verify_password(body.password.get_secret_value(), encoded)
    if user is None or not valid or not user.active:
        if throttle is None:
            throttle = LoginThrottle(key=key, failed_count=0, window_started_at=now)
            db.add(throttle)
        throttle.failed_count += 1
        try:
            db.commit()
        except IntegrityError:
            # 첫 실패 동시 요청이 같은 키를 생성한 경우 기존 카운터를 원자적으로 증가시킨다.
            db.rollback()
            db.query(LoginThrottle).filter_by(key=key).update({LoginThrottle.failed_count: LoginThrottle.failed_count + 1})
            db.commit()
        raise HTTPException(401, "계정 또는 비밀번호가 올바르지 않습니다.")
    # 성공한 계정으로 제한을 초기화한 뒤 다른 계정을 공격하는 우회를 막는다.
    token = create_session(db, user, request.cookies.get(COOKIE_NAME), client_context(request.scope))
    db.commit()
    presence = db.query(SessionPresence).filter_by(token_hash=token_hash(token)).one()
    request.state.session_ref = presence.session_ref
    actor = user_view(user)
    request.state.actor = actor
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=settings.AUTH_COOKIE_SECURE,
                        samesite="lax", max_age=settings.AUTH_SESSION_HOURS * 3600, path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"user": actor, "csrf_token": csrf_token(token)}


@router.get("/me")
def me(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"user": request.state.actor, "csrf_token": csrf_token(request.cookies[COOKIE_NAME])}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    revoke_sessions(db, session_hash=token_hash(request.cookies[COOKIE_NAME]))
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=settings.AUTH_COOKIE_SECURE)
    response.headers["Cache-Control"] = "no-store"


@router.get("/users", dependencies=[Depends(require_admin)])
def list_users(db: Session = Depends(get_db)):
    return [user_view(row) for row in db.query(AppUser).order_by(AppUser.id).all()]


@router.post("/users", status_code=201, dependencies=[Depends(require_admin)])
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db)):
    user = AppUser(username=body.username, password_hash=_password_hash(body.password), role=body.role)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "이미 사용 중인 계정 이름입니다.") from None
    db.refresh(user)
    request.state.audit_target = {"user_id": user.id}
    return user_view(user)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request,
                actor: dict = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(AppUser, user_id)
    if user is None:
        raise HTTPException(404, "계정을 찾을 수 없습니다.")
    if user.id == actor["id"] and (body.active is False or body.role == "researcher"):
        raise HTTPException(409, "현재 관리자는 자신의 권한을 제거하거나 계정을 비활성화할 수 없습니다.")
    request.state.audit_target = {"user_id": user.id, "account_changes": {
        "role_before": user.role, "role_after": body.role if body.role is not None else user.role,
        "active_before": user.active, "active_after": body.active if body.active is not None else user.active,
        "password_changed": body.password is not None,
    }}
    if body.password is not None:
        user.password_hash = _password_hash(body.password)
    if body.role is not None:
        user.role = body.role
    if body.active is not None:
        user.active = body.active
    # 비밀번호·역할·활성 상태를 바꾸면 이전에 발급한 세션은 모두 폐기한다.
    if body.model_fields_set:
        revoke_sessions(db, user_id=user.id)
        _close_other_change_requests(db, user.id, actor["id"])
    db.commit()
    db.refresh(user)
    return user_view(user)


@router.get("/audit-events", dependencies=[Depends(require_admin)])
def list_audit_events(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                      username: str = Query("", max_length=64), route: str = Query("", max_length=255),
                      request_id: str = Query("", max_length=64),
                      method: Literal["GET", "POST", "PATCH", "PUT", "DELETE"] | None = None,
                      outcome: Literal["success", "error"] | None = None,
                      since: datetime | None = None, until: datetime | None = None,
                      db: Session = Depends(get_db)):
    query = db.query(AuditEvent)
    start, end = utc_range(since, until)
    for column, value in ((AuditEvent.username, username), (AuditEvent.route, route), (AuditEvent.request_id, request_id)):
        if value.strip():
            query = query.filter(column.contains(value.strip(), autoescape=True))
    if method:
        query = query.filter(AuditEvent.method == method)
    if outcome:
        query = query.filter(AuditEvent.status_code < 400 if outcome == "success" else AuditEvent.status_code >= 400)
    if start:
        query = query.filter(AuditEvent.created_at >= start)
    if end:
        query = query.filter(AuditEvent.created_at < end)
    rows = query.order_by(AuditEvent.id.desc()).offset(offset).limit(limit).all()
    contexts = {row.request_id: row for row in db.query(AccessEvent).filter(
        AccessEvent.request_id.in_([row.request_id for row in rows]),
        AccessEvent.created_at >= utcnow() - timedelta(days=settings.ACCESS_RETENTION_DAYS)).all()}
    return {"total": query.count(), "offset": offset, "limit": limit, "items": [
        {"id": row.id, "user_id": row.user_id, "username": row.username,
         "method": row.method, "route": row.route, "target_json": row.target_json,
         "status_code": row.status_code, "request_id": row.request_id,
         "access_context": ({key: getattr(contexts[row.request_id], key) for key in
                             ("client_ip", "ip_source", "user_agent", "session_ref", "attempted_username", "event_type", "reason")}
                            if row.request_id in contexts else None),
         "created_at": row.created_at.isoformat() + "Z"} for row in rows]}


@router.post("/register", status_code=202)
def register(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    _limit_public_requests(request, db, "signup")
    encoded = _password_hash(body.password)
    existing = db.query(AppUser).filter_by(username=body.username).first()
    pending = db.query(AccountRequest).filter_by(kind="signup", username=body.username, status="pending").first()
    # 등록·심사 중인 계정에도 같은 응답을 반환하며 동일 가입 신청은 중복 생성하지 않는다.
    if existing is None and pending is None:
        db.add(AccountRequest(kind="signup", username=body.username, password_hash=encoded))
        db.commit()
    return ACCEPTED_MESSAGE


@router.post("/account-requests", status_code=202)
def request_account_change(body: AccountChangeRequest, request: Request, db: Session = Depends(get_db)):
    _limit_public_requests(request, db, "account-change")
    actor = getattr(request.state, "actor", None)
    username = body.username or (actor["username"] if actor else None)
    if username is None:
        raise HTTPException(422, "계정 이름을 입력해주세요.")
    if actor and username != actor["username"]:
        raise HTTPException(403, "로그인한 계정의 수정만 신청할 수 있습니다.")
    encoded = None
    if body.kind == "password_reset":
        if body.new_password is None:
            raise HTTPException(422, "사용할 새 비밀번호를 입력해주세요.")
        encoded = _password_hash(body.new_password)
    elif body.requested_username is None:
        raise HTTPException(422, "변경할 계정 이름을 입력해주세요.")
    user = db.query(AppUser).filter_by(username=username).first()
    # 존재하지 않는 계정에도 동일한 응답을 반환하고 관리 대상에는 추가하지 않는다.
    if user is not None:
        db.add(AccountRequest(kind=body.kind, username=username, target_user_id=user.id,
                              requested_username=body.requested_username if body.kind == "username_change" else None,
                              password_hash=encoded, requested_by_user_id=actor["id"] if actor else None))
        db.commit()
    return ACCEPTED_MESSAGE


@router.get("/account-requests", dependencies=[Depends(require_admin)])
def list_account_requests(kind: Literal["signup", "password_reset", "username_change"] | None = None,
                          status: Literal["pending", "approved", "rejected"] | None = None,
                          offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                          db: Session = Depends(get_db)):
    query = db.query(AccountRequest)
    if kind is not None:
        query = query.filter_by(kind=kind)
    if status is not None:
        query = query.filter_by(status=status)
    rows = query.order_by(AccountRequest.id.desc()).offset(offset).limit(limit).all()
    return {"total": query.count(), "offset": offset, "limit": limit,
            "items": [_account_request_view(row) for row in rows]}


def _pending_request(db: Session, request_id: int) -> AccountRequest:
    row = db.query(AccountRequest).filter_by(id=request_id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "신청을 찾을 수 없습니다.")
    if row.status != "pending":
        raise HTTPException(409, "이미 처리한 신청입니다.")
    return row


@router.post("/account-requests/{request_id}/approve")
def approve_account_request(request_id: int, body: AccountReview, actor: dict = Depends(require_admin),
                             db: Session = Depends(get_db)):
    row = _pending_request(db, request_id)
    needs_verification = row.kind != "signup" and row.requested_by_user_id is None
    if needs_verification and not body.verification_confirmed:
        raise HTTPException(409, "공개 계정 수정 신청은 별도 경로로 신청자 본인을 확인한 후 승인해야 합니다.")
    user: AppUser | None
    if row.kind == "signup":
        if db.query(AppUser).filter_by(username=row.username).first():
            raise HTTPException(409, "이미 생성된 계정 이름입니다. 중복 신청을 거부해주세요.")
        if not row.password_hash:
            raise HTTPException(409, "가입 신청에 필요한 비밀번호 정보가 없습니다.")
        user = AppUser(username=row.username, password_hash=row.password_hash, role="researcher", active=True)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "같은 계정의 가입 승인이 진행 중입니다. 새로고침 후 확인해주세요.") from None
        row.target_user_id = user.id
    else:
        user = db.get(AppUser, row.target_user_id) if row.target_user_id is not None else None
        if user is None or user.username != row.username:
            raise HTTPException(409, "신청 이후 계정이 변경되었습니다. 현재 계정으로 다시 신청해주세요.")
        if row.kind == "password_reset":
            if not row.password_hash:
                raise HTTPException(409, "새 비밀번호 정보가 없는 신청입니다.")
            user.password_hash = row.password_hash
        else:
            if not row.requested_username:
                raise HTTPException(409, "변경할 계정 이름이 없는 신청입니다.")
            if db.query(AppUser).filter_by(username=row.requested_username).first():
                raise HTTPException(409, "이미 사용 중인 계정 이름입니다.")
            user.username = row.requested_username
        revoke_sessions(db, user_id=user.id)
        _close_other_change_requests(db, user.id, actor["id"], keep_id=row.id)
    row.status, row.processed_at, row.processed_by_user_id = "approved", utcnow(), actor["id"]
    row.admin_note, row.verification_confirmed = body.note, body.verification_confirmed
    row.password_hash = None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 계정의 변경이 진행 중입니다. 새로고침 후 확인해주세요.") from None
    db.refresh(row)
    return _account_request_view(row)


@router.post("/account-requests/{request_id}/reject")
def reject_account_request(request_id: int, body: AccountReview, actor: dict = Depends(require_admin),
                            db: Session = Depends(get_db)):
    row = _pending_request(db, request_id)
    row.status, row.processed_at, row.processed_by_user_id = "rejected", utcnow(), actor["id"]
    row.admin_note, row.password_hash = body.note, None
    db.commit()
    db.refresh(row)
    return _account_request_view(row)


@router.get("/sessions", dependencies=[Depends(require_admin)])
def list_sessions(request: Request, db: Session = Depends(get_db)):
    sessions = db.query(AuthSession, AppUser).join(AppUser, AppUser.id == AuthSession.user_id).filter(
        AuthSession.expires_at > utcnow(), AppUser.active.is_(True)).order_by(AuthSession.created_at.desc()).with_for_update(of=AuthSession).all()
    result = []
    for session, user in sessions:
        presence = db.query(SessionPresence).filter_by(token_hash=session.token_hash).first()
        if presence is None:
            presence = SessionPresence(token_hash=session.token_hash, last_seen_at=session.created_at)
            db.add(presence)
            db.flush()
        result.append({"id": presence.id, "user_id": user.id, "username": user.username, "role": user.role,
                       "login_ip": presence.login_ip, "last_ip": presence.last_ip,
                       "user_agent": presence.user_agent, "session_ref": presence.session_ref,
                       "created_at": session.created_at.isoformat() + "Z",
                       "last_seen_at": presence.last_seen_at.isoformat() + "Z",
                       "expires_at": session.expires_at.isoformat() + "Z",
                       "is_current": session.token_hash == token_hash(request.cookies[COOKIE_NAME])})
    db.commit()
    return result


@router.delete("/sessions/{session_id}", status_code=204, dependencies=[Depends(require_admin)])
def revoke_session(session_id: int, request: Request, db: Session = Depends(get_db)):
    presence = db.get(SessionPresence, session_id)
    if presence is None:
        raise HTTPException(404, "접속 세션을 찾을 수 없습니다.")
    session = db.get(AuthSession, presence.token_hash)
    request.state.audit_target = {"session_id": session_id, "revoked_session_ref": presence.session_ref,
                                  "user_id": session.user_id if session else None}
    revoke_sessions(db, session_hash=presence.token_hash)
    db.commit()
