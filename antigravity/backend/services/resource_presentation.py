"""요청·예약·관측 메모리와 관리자 용량을 서로 다른 필드로 전달한다."""
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from config import settings
from models import Job, JobDispatch, JobExecution, ResourceDevice, ResourcePool, ResourceReservation, utcnow
from services.resources import MIB, _fresh, stamp, worker_gate
from services.storage_status import storage_status


def job_resource_view(db: Session, job: Job, execution: JobExecution | None = None) -> dict | None:
    reservation = db.get(ResourceReservation, job.id)
    if reservation is None:
        return None
    pool = db.get(ResourcePool, reservation.pool_id)
    device = db.get(ResourceDevice, reservation.gpu_uuid) if reservation.gpu_uuid else None
    measured = execution.result_json if execution else {}
    reason = reservation.wait_reason
    delivery = db.get(JobDispatch, job.id)
    if job.status == "QUEUED" and reservation.state == "HELD" and delivery and delivery.last_error_code:
        reason = "BROKER_UNAVAILABLE"
    elif job.status == "QUEUED" and reservation.state == "HELD" and pool:
        reason = worker_gate(pool)
    return {
        "request": {"ram_grade": reservation.ram_grade, "ram_bytes": reservation.ram_bytes,
                    "gpu_required": reservation.gpu_required, "resolved_platform": reservation.resolved_platform},
        "reservation": {"state": reservation.state, "ram_bytes": reservation.ram_bytes if reservation.state == "HELD" else 0,
            "gpu_slots": int(reservation.state == "HELD" and reservation.gpu_uuid is not None),
            "gpu_device_alias": device.name if device else None, "gpu_uuid": reservation.gpu_uuid,
            "reserved_at": stamp(reservation.reserved_at), "released_at": stamp(reservation.released_at)},
        "observation": {"state": "KNOWN" if measured.get("peak_rss_bytes") is not None else "UNKNOWN",
            "rss_bytes": measured.get("rss_bytes"), "peak_rss_bytes": measured.get("peak_rss_bytes"),
            "observed_at": measured.get("observed_at")},
        "queue": {"reason": reason, "reason_since": stamp(reservation.reason_since), "checked_at": stamp(utcnow())},
        "retry_grades": [{"name": name, "ram_bytes": amount, "available": amount <= (pool.ram_capacity_bytes if pool else 0)}
                         for name, amount in (pool.grades_json.items() if pool else [])],
    }


def capacity_view(db: Session) -> dict:
    pool = db.get(ResourcePool, "default")
    if pool is None:
        raise HTTPException(503, "자원 정책 초기화를 기다리고 있습니다.")
    runtime = pool.runtime_json or {}
    devices = db.query(ResourceDevice).order_by(ResourceDevice.uuid).all()
    held = dict(db.query(ResourceReservation.gpu_uuid, ResourceReservation.job_id).filter(
        ResourceReservation.state == "HELD", ResourceReservation.gpu_uuid.is_not(None)).all())
    counts = {reason or "UNKNOWN": count for reason, count in db.query(ResourceReservation.wait_reason,
        func.count(ResourceReservation.job_id)).filter(ResourceReservation.state.in_(("WAITING", "UNRUNNABLE")))
        .group_by(ResourceReservation.wait_reason).all()}
    return {"pool": {"id": pool.id, "ram_capacity_bytes": pool.ram_capacity_bytes,
        "ram_reserved_bytes": pool.ram_reserved_bytes, "slot_capacity": pool.slot_capacity,
        "slots_reserved": pool.slots_reserved, "paused": pool.paused, "policy_version": pool.policy_version,
        "grades": [{"name": name, "ram_bytes": amount} for name, amount in pool.grades_json.items()],
        "default_grade": pool.default_grade, "worker": {
            "state": runtime.get("state", "UNKNOWN") if _fresh(runtime.get("observed_at")) else "UNKNOWN",
            "observed_at": runtime.get("observed_at"), "memory_limit_bytes": runtime.get("memory_limit_bytes"),
            "memory_current_bytes": runtime.get("memory_current_bytes"), "concurrency": runtime.get("concurrency"),
            # 정책 저장이 허용하는 최댓값(강제 상한 - 운영 여유)을 화면에서 미리 보여 주기 위한 설정값이다.
            "headroom_bytes": settings.RESOURCE_WORKER_HEADROOM_MB * MIB,
            "reason": worker_gate(pool)}},
        "devices": [{"uuid": item.uuid, "name": item.name, "enabled": item.enabled,
            "reserved_slots": item.reserved_slots, "job_id": held.get(item.uuid), "observed_at": stamp(item.observed_at),
            "telemetry_state": item.telemetry_json.get("telemetry_state", "UNKNOWN")
                if _fresh(stamp(item.observed_at)) else "UNKNOWN",
            "vram_total_bytes": item.telemetry_json.get("vram_total_bytes"),
            "vram_used_bytes": item.telemetry_json.get("vram_used_bytes")} for item in devices],
        "queue_counts": dict(counts), "storage": storage_status(db)}
