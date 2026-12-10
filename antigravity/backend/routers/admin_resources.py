"""기존 관리자 경계 안에서 신규 배정 정책과 변경의 원자적 감사를 처리한다."""
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from auth import require_admin
from config import settings
from database import get_db
from models import AuditEvent, ResourceDevice, ResourcePool, utcnow
from schemas import ResourceCapacityRequest, ResourceDeviceRequest, ResourceVersionRequest
from services.resource_presentation import capacity_view
from services.resources import MIB, _fresh, lock_resources, request_lock_timeout

router = APIRouter(prefix="/resources", tags=["관리자 자원"])


def _policy(db: Session, expected_version: int) -> ResourcePool:
    request_lock_timeout(db)
    pool = lock_resources(db)
    if pool.policy_version != expected_version:
        raise HTTPException(409, "정책이 변경되었습니다. 최신 용량을 확인하고 다시 적용하세요.")
    return pool


def _snapshot(pool: ResourcePool) -> dict:
    return {"ram_capacity_bytes": pool.ram_capacity_bytes, "slot_capacity": pool.slot_capacity,
            "grades_json": dict(pool.grades_json), "default_grade": pool.default_grade,
            "paused": pool.paused, "policy_version": pool.policy_version}


def _commit(db: Session, pool: ResourcePool, before: dict, request: Request, actor: dict, action: str, **extra) -> dict:
    pool.policy_version += 1
    pool.updated_at = utcnow()
    target = {"resource_pool_id": pool.id, "action": action, "before": before, "after": _snapshot(pool), **extra}
    # HTTP 접근 기록과 별도로 정책 변경 자체의 감사 행을 같은 트랜잭션에 넣는다.
    db.add(AuditEvent(user_id=actor["id"], username=actor["username"], method=request.method,
        route=request.url.path, status_code=200, request_id=getattr(request.state, "request_id", uuid4().hex),
        target_json={"atomic_policy_event": True, **target}))
    db.commit()
    request.state.audit_target = target
    return capacity_view(db)


@router.get("")
def resources(db: Session = Depends(get_db), actor: dict = Depends(require_admin)):
    return capacity_view(db)


@router.patch("/policy")
def policy(payload: ResourceCapacityRequest, request: Request, db: Session = Depends(get_db), actor: dict = Depends(require_admin)):
    pool = _policy(db, payload.expected_version)
    before, observed = _snapshot(pool), pool.runtime_json or {}
    target_grades = dict(payload.grades_json) if payload.grades_json is not None else dict(pool.grades_json)
    target_default = payload.default_grade if payload.default_grade is not None else pool.default_grade
    if target_default not in target_grades:
        raise HTTPException(422, "기본 RAM 등급이 등급 목록에 존재해야 합니다.")
    if payload.ram_capacity_bytes < pool.ram_reserved_bytes or payload.slot_capacity < pool.slots_reserved:
        raise HTTPException(409, "현재 예약량보다 작게 설정할 수 없습니다. 신규 배정을 중지하고 종료를 기다리세요.")
    if payload.ram_capacity_bytes < target_grades[target_default]:
        raise HTTPException(409, "새 작업의 기본 RAM 등급을 수용할 수 있는 용량이 필요합니다.")
    if observed.get("state") != "KNOWN" or not observed.get("runtime_supported") or not _fresh(observed.get("observed_at")):
        raise HTTPException(409, "워커의 최신 강제 상한과 동시성을 확인한 뒤 용량을 변경하세요.")
    cap, concurrency = observed.get("memory_limit_bytes"), observed.get("concurrency")
    if (not isinstance(cap, int) or isinstance(cap, bool) or not isinstance(concurrency, int) or isinstance(concurrency, bool)
            or payload.ram_capacity_bytes + settings.RESOURCE_WORKER_HEADROOM_MB * MIB > cap
            or payload.slot_capacity > concurrency):
        raise HTTPException(409, "워커 강제 상한·운영 여유 또는 실행 동시성을 초과합니다.")
    pool.ram_capacity_bytes, pool.slot_capacity = payload.ram_capacity_bytes, payload.slot_capacity
    pool.grades_json, pool.default_grade = target_grades, target_default
    return _commit(db, pool, before, request, actor, "capacity")


@router.post("/pause")
def pause(payload: ResourceVersionRequest, request: Request, db: Session = Depends(get_db), actor: dict = Depends(require_admin)):
    pool = _policy(db, payload.expected_version)
    before, pool.paused = _snapshot(pool), True
    return _commit(db, pool, before, request, actor, "pause")


@router.post("/resume")
def resume(payload: ResourceVersionRequest, request: Request, db: Session = Depends(get_db), actor: dict = Depends(require_admin)):
    pool = _policy(db, payload.expected_version)
    before, pool.paused = _snapshot(pool), False
    return _commit(db, pool, before, request, actor, "resume")


@router.patch("/devices/{uuid}")
def device(uuid: str, payload: ResourceDeviceRequest, request: Request, db: Session = Depends(get_db), actor: dict = Depends(require_admin)):
    pool = _policy(db, payload.expected_version)
    item = db.query(ResourceDevice).filter_by(uuid=uuid).with_for_update().one_or_none()
    if item is None:
        raise HTTPException(404, "관측된 GPU 장치를 찾을 수 없습니다.")
    before, old_enabled, old_name = _snapshot(pool), item.enabled, item.name
    item.enabled = payload.enabled
    if payload.name is not None and payload.name.strip():
        item.name = payload.name.strip()[:200]
        item.telemetry_json = {**(item.telemetry_json or {}), "custom_name": True}
    return _commit(db, pool, before, request, actor, "device", device_uuid=item.uuid,
                   device_before={"enabled": old_enabled, "name": old_name},
                   device_after={"enabled": item.enabled, "name": item.name})
