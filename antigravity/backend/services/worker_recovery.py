"""호스트 운영 CLI의 종료 근거를 검증한다. 공개 API나 원격 증명 기능이 아니다."""
from __future__ import annotations

import datetime
from pathlib import Path
import re
import socket
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from database import SessionLocal
from models import AuditEvent, Job, JobExecution, ResourceDevice, ResourcePool, ResourceReservation, utcnow

HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")
BOOT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,50}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
IDENTITY_KEYS = ("host_boot_id", "container_hostname", "host_machine_id")


class RecoveryRefused(ValueError):
    """모호한 종료 근거로 장부를 변경하지 않는다."""


def claim_host_identity() -> dict[str, str | None]:
    machine_id = None
    try:
        with Path("/run/kavad-host-id").open(encoding="ascii") as stream:
            raw = stream.read(65)
        value = raw.strip()
        if len(raw) < 65 and HEX32.fullmatch(value):
            machine_id = value
    except (OSError, UnicodeError):
        pass
    return {"container_hostname": socket.gethostname(), "host_machine_id": machine_id}


def stamp(value: datetime.datetime) -> str:
    return value.isoformat() + "Z"


def timestamp(value: Any) -> datetime.datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise RecoveryRefused("종료 근거의 시각 형식이 올바르지 않습니다.")
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except ValueError as exc:
        raise RecoveryRefused("UTC 시각을 포함한 종료 근거가 필요합니다.") from exc


def describe(job_id: str) -> dict[str, Any]:
    if not JOB_ID.fullmatch(job_id):
        raise RecoveryRefused("작업 식별자가 올바르지 않습니다.")
    with SessionLocal() as db:
        job, execution = db.get(Job, job_id), db.get(JobExecution, job_id)
        reservation, pool = db.get(ResourceReservation, job_id), db.get(ResourcePool, "default")
        if job is None or execution is None or reservation is None or pool is None:
            raise RecoveryRefused("작업·실행·예약·풀 기록이 모두 필요합니다.")
        device = db.get(ResourceDevice, reservation.gpu_uuid) if reservation.gpu_uuid else None
        return {"job_id": job.id, "job_status": job.status, "attempt_token": execution.attempt_token,
            "state": execution.state, "started_at": stamp(execution.started_at),
            "worker_instance": execution.worker_instance,
            "identity": {key: execution.identity_json.get(key) for key in IDENTITY_KEYS},
            "pool_paused": pool.paused, "reservation_state": reservation.state,
            "reservation_token": reservation.attempt_token, "gpu_uuid": reservation.gpu_uuid,
            "gpu_enabled": device.enabled if device else None,
            "recovered": isinstance(execution.result_json.get("host_recovery"), dict)}


def validate_host_proof(db: Session, pool: ResourcePool, job: Job, execution: JobExecution,
                        proof: dict[str, Any], *, now: datetime.datetime | None = None) -> dict[str, Any]:
    """동일 종료 트랜잭션의 잠금 아래 재검사한다. 수신자는 호스트 CLI 권한을 신뢰한다."""
    now = now or utcnow()
    required = {"version", "kind", "job_id", "attempt_token", "started_at", "worker_instance", "identity",
                "project", "host_boot_id", "host_machine_id", "checked_at", "worker"}
    if set(proof) != required or type(proof.get("version")) is not int or proof.get("version") != 1:
        raise RecoveryRefused("지원하지 않는 종료 근거 형식입니다.")
    if (proof["job_id"] != job.id or proof["attempt_token"] != execution.attempt_token
            or proof["worker_instance"] != execution.worker_instance
            or timestamp(proof["started_at"]) != execution.started_at):
        raise RecoveryRefused("종료 근거와 현재 실행 시도가 다릅니다.")
    identity = {key: execution.identity_json.get(key) for key in IDENTITY_KEYS}
    if proof["identity"] != identity or not pool.paused:
        raise RecoveryRefused("실행 신원이 바뀌었거나 풀의 새 배정을 중지하지 않았습니다.")
    age = (now - timestamp(proof["checked_at"])).total_seconds()
    if not -5 <= age <= 60:
        raise RecoveryRefused("종료 근거가 오래되었거나 미래 시각입니다. 호스트에서 다시 확인하세요.")
    if not isinstance(proof["project"], str) or not PROJECT.fullmatch(proof["project"]):
        raise RecoveryRefused("Compose 프로젝트 근거가 올바르지 않습니다.")
    if not isinstance(proof["host_boot_id"], str) or not BOOT_ID.fullmatch(proof["host_boot_id"]):
        raise RecoveryRefused("현재 호스트 부팅 식별자가 필요합니다.")
    if not isinstance(proof["host_machine_id"], str) or not HEX32.fullmatch(proof["host_machine_id"]):
        raise RecoveryRefused("현재 호스트 machine-id 형식이 올바르지 않습니다.")
    if not isinstance(identity["host_boot_id"], str) or not BOOT_ID.fullmatch(identity["host_boot_id"]):
        raise RecoveryRefused("실행 당시 호스트 부팅 식별자가 없습니다.")
    reservation = db.query(ResourceReservation).filter_by(job_id=job.id).populate_existing().with_for_update().one_or_none()
    repeated = execution.state == "EXITED" and isinstance(execution.result_json.get("host_recovery"), dict)
    if (reservation is None or reservation.attempt_token != execution.attempt_token
            or reservation.pool_id != pool.id or execution.state not in ("UNVERIFIED", "EXITED")
            or (not repeated and execution.state != "UNVERIFIED")
            or reservation.state != ("RELEASED" if repeated else "HELD")):
        raise RecoveryRefused("미확인 실행과 같은 시도의 보유 예약만 회복할 수 있습니다.")
    if reservation.gpu_uuid:
        device = db.query(ResourceDevice).filter_by(uuid=reservation.gpu_uuid).populate_existing().with_for_update().one_or_none()
        if device is None or device.enabled:
            raise RecoveryRefused("예약 GPU의 신규 사용을 먼저 중지해야 합니다.")
    if proof["kind"] == "HOST_REBOOT":
        machine_id = identity["host_machine_id"]
        if (not isinstance(machine_id, str) or not HEX32.fullmatch(machine_id)
                or proof["host_machine_id"] != machine_id or proof["host_boot_id"] == identity["host_boot_id"]
                or proof["worker"] is not None):
            raise RecoveryRefused("같은 호스트의 명시적 식별자와 다른 부팅 기록이 필요합니다.")
    elif proof["kind"] == "CONTAINER_CGROUP_EMPTY":
        worker = proof["worker"]
        if not isinstance(worker, dict) or set(worker) != {
            "id", "hostname", "project", "service", "created_at", "finished_at", "status", "pid",
            "running", "paused", "restarting", "safe_topology", "cgroup_driver", "cgroup_path", "cgroup_state",
        }:
            raise RecoveryRefused("표준 Docker 종료 근거가 필요합니다.")
        container_id, hostname = worker["id"], identity["container_hostname"]
        if (not isinstance(container_id, str) or not HEX64.fullmatch(container_id)
                or not isinstance(hostname, str) or not re.fullmatch(r"[0-9a-f]{12}", hostname)
                or not container_id.startswith(hostname) or worker["hostname"] != hostname
                or worker["project"] != proof["project"] or worker["service"] != "worker"
                or worker["status"] != "exited" or type(worker["pid"]) is not int or worker["pid"] != 0
                or worker["running"] is not False or worker["paused"] is not False or worker["restarting"] is not False
                or worker["safe_topology"] is not True or proof["host_boot_id"] != identity["host_boot_id"]):
            raise RecoveryRefused("다른 컨테이너·부팅이거나 실행이 남아 있는 종료 근거입니다.")
        if identity["host_machine_id"] is not None and proof["host_machine_id"] != identity["host_machine_id"]:
            raise RecoveryRefused("실행 당시와 현재 호스트 식별자가 다릅니다.")
        if not timestamp(worker["created_at"]) <= execution.started_at <= timestamp(worker["finished_at"]) <= now + datetime.timedelta(seconds=5):
            raise RecoveryRefused("컨테이너 생성·실행 시작·종료 시각의 순서가 올바르지 않습니다.")
        expected = (f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope" if worker["cgroup_driver"] == "systemd"
                    else f"/sys/fs/cgroup/docker/{container_id}" if worker["cgroup_driver"] == "cgroupfs" else None)
        if expected is None or worker["cgroup_path"] != expected or worker["cgroup_state"] not in ("EMPTY", "ABSENT"):
            raise RecoveryRefused("기본 cgroup v2의 비어 있는 실행 하위 트리 근거가 필요합니다.")
    else:
        raise RecoveryRefused("지원하지 않는 종료 근거 종류입니다.")
    return dict(proof)


def append_recovery_audit(db: Session, job: Job, proof: dict[str, Any]) -> None:
    worker = proof["worker"] or {}
    db.add(AuditEvent(method="CLI", route="private/worker-recovery", user_id=None, username="운영CLI",
        status_code=200, request_id=uuid4().hex,
        target_json={"job_id": job.id, "attempt_token": proof["attempt_token"], "kind": proof["kind"],
                     "project": proof["project"], "host_boot_id": proof["host_boot_id"],
                     "container_id": worker.get("id"), "checked_at": proof["checked_at"]}))


def apply_proof(proof: dict[str, Any]) -> dict[str, Any]:
    from services.job_execution import finish_execution
    job_id, token = proof.get("job_id"), proof.get("attempt_token")
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id) or not isinstance(token, str) or not HEX32.fullmatch(token):
        raise RecoveryRefused("작업·실행 토큰 형식이 올바르지 않습니다.")
    # 여기서 자원 잠금을 잡지 않는다. 종료 함수가 같은 트랜잭션에서 검증·감사·반환한다.
    finish_execution(job_id, token, None, True, "WORKER_LOST", host_proof=proof)
    return describe(job_id)
