"""기존 RAM 등급 값을 보존하며 운영자가 새 등급을 추가한다."""
import re
from uuid import uuid4

from sqlalchemy.orm import Session

from models import AuditEvent, utcnow
from services.resources import MIB, lock_resources, request_lock_timeout


def add_ram_grade(db: Session, name: str, ram_mb: int, expected_version: int, *, make_default: bool = False) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", name):
        raise ValueError("RAM 등급 이름은 영문·숫자·밑줄·하이픈 1~32자로 지정하세요.")
    if isinstance(ram_mb, bool) or not isinstance(ram_mb, int) or ram_mb < 16:
        raise ValueError("RAM 등급은 16MiB 이상의 정수로 지정하세요.")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        raise ValueError("현재 정책 버전을 양의 정수로 지정하세요.")
    request_lock_timeout(db)
    pool = lock_resources(db)
    if pool.policy_version != expected_version:
        raise ValueError("정책 버전이 변경되었습니다. 관리자 화면을 새로 조회하고 다시 실행하세요.")
    if name in pool.grades_json:
        raise ValueError("기존 등급은 변경하지 않습니다. 다른 이름으로 새 등급을 추가하세요.")
    if len(pool.grades_json) >= 16:
        raise ValueError("한 설치에서 사용할 수 있는 RAM 등급은 최대 16개입니다.")
    amount = ram_mb * MIB
    if amount > pool.ram_capacity_bytes:
        raise ValueError("먼저 워커 강제 상한·운영 여유를 확인하고 관리자 화면에서 풀 용량을 늘리세요.")
    before = {"grades": dict(pool.grades_json), "default_grade": pool.default_grade, "policy_version": pool.policy_version}
    pool.grades_json = {**pool.grades_json, name: amount}
    if make_default:
        pool.default_grade = name
    pool.policy_version += 1
    pool.updated_at = utcnow()
    after = {"grades": dict(pool.grades_json), "default_grade": pool.default_grade, "policy_version": pool.policy_version}
    db.add(AuditEvent(user_id=None, username="운영 CLI", method="CLI", route="resource/add-ram-grade",
        status_code=200, request_id=uuid4().hex,
        target_json={"atomic_policy_event": True, "source": "operator_cli", "resource_pool_id": pool.id,
                     "action": "add_ram_grade", "before": before, "after": after}))
    result = {"name": name, "ram_bytes": amount, "default_grade": pool.default_grade, "policy_version": pool.policy_version}
    db.commit()
    return result
