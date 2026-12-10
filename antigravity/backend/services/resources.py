"""단일 호스트의 고정 RAM·실행 슬롯·GPU 슬롯을 PostgreSQL 장부로 관리한다."""
from __future__ import annotations

import datetime
import json
import re
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import exists, or_, select, text
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal
from models import Job, JobDispatch, JobExecution, ResourceDevice, ResourcePool, ResourceReservation, utcnow

RESOURCE_LOCK = 2026110902
GPU_UUID = re.compile(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
MIB = 1024 ** 2


class ResourceNotReady(RuntimeError):
    """예약이 준비될 때까지 같은 큐 메시지를 재시도한다."""


def stamp(value: datetime.datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _date(value: Any) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def request_lock_timeout(db: Session) -> None:
    """짧은 요청의 잠금 대기만 제한하며 긴 적재의 statement timeout은 바꾸지 않는다."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"),
                   {"timeout": f"{settings.RESOURCE_REQUEST_LOCK_TIMEOUT_MS}ms"})


def lock_resources(db: Session) -> ResourcePool:
    """Run·입력을 보유하지 않은 자원 변경 트랜잭션에서 행 잠금보다 먼저 호출한다."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RESOURCE_LOCK})
    pool = db.query(ResourcePool).filter_by(id="default").populate_existing().with_for_update().one_or_none()
    if pool is None:
        grades = json.loads(settings.RESOURCE_RAM_GRADES_JSON)
        if (not isinstance(grades, dict) or not grades or len(grades) > 16
                or any(not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", name)
                       or not isinstance(mb, int) or isinstance(mb, bool) or not 16 <= mb <= 2 ** 30
                       for name, mb in grades.items())
                or settings.RESOURCE_DEFAULT_RAM_GRADE not in grades):
            raise ValueError("설치 RAM 등급 설정이 올바르지 않습니다.")
        if grades[settings.RESOURCE_DEFAULT_RAM_GRADE] > settings.RESOURCE_POOL_RAM_MB:
            raise ValueError("초기 예약 풀은 기본 RAM 등급을 수용해야 합니다.")
        pool = ResourcePool(id="default", ram_capacity_bytes=settings.RESOURCE_POOL_RAM_MB * MIB,
            slot_capacity=settings.RESOURCE_POOL_SLOTS, grades_json={k: v * MIB for k, v in grades.items()},
            default_grade=settings.RESOURCE_DEFAULT_RAM_GRADE)
        db.add(pool)
        db.flush()
    return pool


def initialize_resources() -> None:
    with SessionLocal() as db:
        lock_resources(db)
        db.commit()


def _platform(job: Job) -> str:
    if settings.ADAPTER_MODE == "mock":
        return "CPU"
    if job.job_type == "STRUCTURE_PREDICT":
        return "CUDA"
    if job.job_type != "MD_SIMULATION":
        return "CPU"
    requested = str((job.params_json or {}).get("compute_platform", "auto"))
    platform = settings.RESOURCE_MD_AUTO_PLATFORM if requested.lower() == "auto" else requested
    if platform not in ("CPU", "Reference", "CUDA"):
        raise HTTPException(422, "서버 작업은 CPU·Reference·NVIDIA CUDA 플랫폼을 지원합니다.")
    return platform


def add_request(db: Session, job: Job, grade: str | None = None, *, pool: ResourcePool | None = None) -> ResourceReservation:
    """제출은 정책을 읽고 요청만 쓴다. Run 잠금 아래 자원 잠금을 요청하지 않는다."""
    policy = pool or db.get(ResourcePool, "default")
    if policy is None:
        raise HTTPException(503, "자원 정책 초기화를 기다리고 있습니다. 잠시 후 다시 시도하세요.")
    if grade is None and job.job_type == "BCELL_PREDICT" and settings.ADAPTER_MODE == "real":
        default_bytes = policy.grades_json.get(policy.default_grade, 0)
        large_bytes = policy.grades_json.get("large")
        if default_bytes < 3072 * MIB and isinstance(large_bytes, int) and not isinstance(large_bytes, bool) and 0 < large_bytes <= policy.ram_capacity_bytes:
            grade = "large"
    name = grade or policy.default_grade
    amount = policy.grades_json.get(name)
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise HTTPException(422, "현재 설치에서 사용할 수 없는 RAM 등급입니다.")
    platform = _platform(job)
    reservation = ResourceReservation(job_id=job.id, pool_id=policy.id, ram_grade=name,
        ram_bytes=amount, gpu_required=platform == "CUDA", resolved_platform=platform,
        policy_version=policy.policy_version, state="WAITING", requested_at=job.queued_at or utcnow())
    db.add(reservation)
    return reservation


def _fresh(value: Any) -> bool:
    observed = _date(value)
    return observed is not None and -5 <= (utcnow() - observed).total_seconds() <= settings.RESOURCE_WORKER_STALE_SECONDS


def worker_gate(pool: ResourcePool) -> str | None:
    observed = pool.runtime_json or {}
    if observed.get("state") != "KNOWN" or not observed.get("runtime_supported") or not _fresh(observed.get("observed_at")):
        return "NO_WORKER_AVAILABLE"
    cap, concurrency = observed.get("memory_limit_bytes"), observed.get("concurrency")
    if (not isinstance(cap, int) or isinstance(cap, bool) or not isinstance(concurrency, int)
            or isinstance(concurrency, bool) or cap <= 0 or concurrency <= 0):
        return "NO_WORKER_AVAILABLE"
    if (pool.ram_capacity_bytes + settings.RESOURCE_WORKER_HEADROOM_MB * MIB > cap
            or pool.slot_capacity > concurrency):
        return "WORKER_CONFIGURATION_MISMATCH"
    return None


def record_worker_runtime(snapshot: dict) -> None:
    with SessionLocal() as db:
        pool = lock_resources(db)
        pool.runtime_json = dict(snapshot)
        pool.updated_at = utcnow()
        # 사라진 장치의 점유·설정은 보존하고 계측만 미확인으로 만든다.
        devices = {item.uuid: item for item in db.query(ResourceDevice).order_by(ResourceDevice.uuid).with_for_update().all()}
        for item in devices.values():
            item.telemetry_json = {**item.telemetry_json, "telemetry_state": "UNKNOWN"}
        for observed in snapshot.get("gpus", [])[:64]:
            uuid = observed.get("uuid")
            if not isinstance(uuid, str) or not GPU_UUID.fullmatch(uuid):
                continue
            device = devices.get(uuid)
            if device is None:
                device = ResourceDevice(uuid=uuid, pool_id=pool.id, name=str(observed.get("name") or uuid)[:200])
                db.add(device)
            custom_name = bool((device.telemetry_json or {}).get("custom_name"))
            if not custom_name:
                device.name = str(observed.get("name") or device.name)[:200]
            device.telemetry_json = {
                **{key: observed.get(key) for key in (
                    "telemetry_state", "vram_total_bytes", "vram_used_bytes", "observed_at")},
                **({"custom_name": True} if custom_name else {}),
            }
            device.observed_at = _date(observed.get("observed_at"))
        db.commit()


def _wait(reservation: ResourceReservation, reason: str | None, *, state: str = "WAITING") -> None:
    if reservation.wait_reason != reason:
        reservation.reason_since = utcnow() if reason else None
    reservation.state, reservation.wait_reason = state, reason


def _legacy_active(db: Session) -> bool:
    unfinished = exists(select(JobExecution.job_id).where(JobExecution.job_id == Job.id, JobExecution.state != "EXITED"))
    return db.query(Job.id).outerjoin(ResourceReservation, ResourceReservation.job_id == Job.id).filter(
        or_(ResourceReservation.job_id.is_(None), ResourceReservation.state != "HELD"),
        or_(Job.status.in_(("RUNNING", "CANCEL_REQUESTED")), unfinished)).first() is not None


def admit_pending(session_factory: Callable[[], Session] | None = None) -> int:
    admitted = 0
    with (session_factory or SessionLocal)() as db:
        pool = lock_resources(db)
        # 이전 대기는 현재 정책에 편입하되 이미 실행 중인 사용량은 추정하지 않는다.
        legacy = db.query(Job).join(JobDispatch, JobDispatch.job_id == Job.id).outerjoin(
            ResourceReservation, ResourceReservation.job_id == Job.id).filter(
            Job.status == "QUEUED", ResourceReservation.job_id.is_(None),
            ~exists(select(JobExecution.job_id).where(JobExecution.job_id == Job.id)))\
            .order_by(Job.queued_at, Job.id).limit(100).with_for_update(of=Job).all()
        for job in legacy:
            try:
                add_request(db, job, pool=pool)
            except HTTPException as exc:
                if exc.status_code != 422:
                    raise
                job.status, job.ended_at = "FAILED", utcnow()
                job.error_class, job.error_message = "UNSUPPORTED_PLATFORM", "이전 대기 작업의 플랫폼을 현재 설치에서 지원하지 않습니다."
                entry = db.get(JobDispatch, job.id)
                if entry is not None:
                    entry.sent_at = utcnow()
        db.flush()
        unprepared = db.query(Job.id).join(JobDispatch, JobDispatch.job_id == Job.id).outerjoin(
            ResourceReservation, ResourceReservation.job_id == Job.id).filter(Job.status == "QUEUED",
                ResourceReservation.job_id.is_(None),
                ~exists(select(JobExecution.job_id).where(JobExecution.job_id == Job.id))).first() is not None
        global_reason = ("LEGACY_EXECUTION_UNACCOUNTED" if _legacy_active(db)
                         else "UNKNOWN" if unprepared else "ADMIN_HOLD" if pool.paused else worker_gate(pool))
        waiting = db.query(Job, ResourceReservation).join(ResourceReservation).filter(
            Job.status == "QUEUED", or_(ResourceReservation.state == "WAITING",
                (ResourceReservation.state == "UNRUNNABLE") & (ResourceReservation.ram_bytes <= pool.ram_capacity_bytes)))\
            .order_by(Job.queued_at, Job.id).limit(128).with_for_update(of=(Job, ResourceReservation)).all()
        blocked = False
        for job, reservation in waiting:
            if reservation.ram_bytes > pool.ram_capacity_bytes:
                _wait(reservation, "UNSCHEDULABLE", state="UNRUNNABLE")
                continue
            reason = global_reason or ("WAITING_FIFO" if blocked else None)
            device = None
            if not reason and pool.slots_reserved >= pool.slot_capacity:
                reason = "WAITING_EXECUTION_SLOT"
            if not reason and pool.ram_reserved_bytes + reservation.ram_bytes > pool.ram_capacity_bytes:
                reason = "WAITING_RAM"
            if not reason and reservation.gpu_required:
                for candidate in db.query(ResourceDevice).filter_by(enabled=True, reserved_slots=0)\
                        .order_by(ResourceDevice.uuid).with_for_update().all():
                    if candidate.telemetry_json.get("telemetry_state") == "KNOWN" and _fresh(stamp(candidate.observed_at)):
                        device = candidate
                        break
                if device is None:
                    reason = "WAITING_GPU_SLOT"
            if reason:
                _wait(reservation, reason)
                blocked = True
                continue
            pool.ram_reserved_bytes += reservation.ram_bytes
            pool.slots_reserved += 1
            if device is not None:
                device.reserved_slots = 1
                reservation.gpu_uuid = device.uuid
            reservation.reserved_at, reservation.released_at = utcnow(), None
            _wait(reservation, None, state="HELD")
            entry = db.get(JobDispatch, job.id)
            if entry is None:
                entry = JobDispatch(job_id=job.id)
                db.add(entry)
            entry.sent_at, entry.next_attempt_at = None, utcnow()
            # 다음 GPU 조회가 이번 점유를 보도록 반영한다(세션은 autoflush=False).
            db.flush()
            admitted += 1
        db.commit()
    return admitted


def allocation_for_job(job_id: str) -> dict | None:
    with SessionLocal() as db:
        job, reservation = db.get(Job, job_id), db.get(ResourceReservation, job_id)
        if job is None or job.status != "QUEUED" or db.get(JobExecution, job_id) is not None:
            return None
        if reservation is None or reservation.state != "HELD":
            raise ResourceNotReady("작업 자원 예약을 기다리고 있습니다.")
        return {"ram_limit_bytes": reservation.ram_bytes, "gpu_uuid": reservation.gpu_uuid,
                "resolved_platform": reservation.resolved_platform}


def bind_claim(db: Session, pool: ResourcePool, job: Job, token: str, limits: dict, identity: dict) -> None:
    reservation = db.query(ResourceReservation).filter_by(job_id=job.id).populate_existing().with_for_update().one_or_none()
    if (reservation is None or reservation.state != "HELD" or reservation.attempt_token is not None
            or worker_gate(pool) is not None or limits.get("ram_limit_bytes") != reservation.ram_bytes
            or not identity.get("worker_instance") or pool.runtime_json.get("instance") != identity["worker_instance"]):
        raise ResourceNotReady("실행 가능한 자원 예약·워커 구성을 다시 확인하고 있습니다.")
    reservation.attempt_token = token
    limits.update(gpu_uuid=reservation.gpu_uuid, resolved_platform=reservation.resolved_platform)


def release_locked(db: Session, pool: ResourcePool, job_id: str, token: str | None = None) -> bool:
    reservation = db.query(ResourceReservation).filter_by(job_id=job_id).populate_existing().with_for_update().one_or_none()
    if reservation is None or reservation.state == "RELEASED":
        return False
    if reservation.attempt_token != token:
        raise ResourceNotReady("다른 실행 시도의 예약을 반환할 수 없습니다.")
    if reservation.state == "HELD":
        pool.ram_reserved_bytes -= reservation.ram_bytes
        pool.slots_reserved -= 1
        if reservation.gpu_uuid:
            device = db.query(ResourceDevice).filter_by(uuid=reservation.gpu_uuid).with_for_update().one()
            device.reserved_slots -= 1
    reservation.state, reservation.released_at = "RELEASED", utcnow()
    reservation.wait_reason, reservation.reason_since = None, None
    return True
