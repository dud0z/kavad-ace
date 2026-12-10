"""운영 구성 요소의 읽기 전용 상태 확인. 주소·자격 증명·예외 원문은 반환하지 않는다."""
from typing import Any

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait

from sqlalchemy import text
from celery_app import celery_app
from config import settings
from database import SessionLocal
from models import utcnow

_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="admin-health")
_lock = threading.Lock()
_pending: dict[str, Future[dict[str, Any]]] = {}
_cached = None
_expires = 0.0


def probe_database():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"state": "healthy", "message": "DB 조회 응답 확인"}


def probe_broker():
    if not settings.CELERY_BROKER_URL.startswith(("redis://", "rediss://")):
        return {"state": "unknown", "message": "Redis 상태 확인을 지원하지 않는 브로커 구성"}
    from redis import Redis
    with Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=1, socket_timeout=1) as client:
        client.ping()
    return {"state": "healthy", "message": "Redis PING 응답 확인"}


def probe_workers():
    with celery_app.connection_for_read(connect_timeout=1, transport_options={
        "socket_connect_timeout": 1, "socket_timeout": 1,
    }) as connection:
        replies = celery_app.control.inspect(timeout=1, connection=connection).ping() or {}
    count = sum(isinstance(reply, dict) and reply.get("ok") == "pong" for reply in replies.values())
    return {"state": "healthy" if count else "unknown", "message": f"워커 {count}개 응답" if count else "제한 시간 내 응답한 워커 없음", "worker_count": count}


def system_status():
    """확인 결과는 10초 캐시하고, 지연 중인 확인을 중복 제출하지 않는다."""
    global _cached, _expires
    with _lock:
        if _cached is not None and time.monotonic() < _expires:
            return _cached
        probes = {"database": probe_database, "broker": probe_broker, "workers": probe_workers}
        for name, probe in probes.items():
            if name not in _pending:
                _pending[name] = _executor.submit(probe)
        wait(list(_pending.values()), timeout=2.5)
        components = [{"key": "api", "state": "healthy", "message": "관리자 API 응답 확인"}]
        for name in probes:
            future = _pending[name]
            if not future.done():
                result = {"state": "unknown", "message": "상태 확인 시간 초과 · 다음 확인에서 재조회"}
            else:
                try:
                    result = future.result()
                except Exception:
                    result = {"state": "unavailable", "message": "연결 또는 상태 확인 실패"}
                del _pending[name]
            components.append({"key": name, **result})
        _cached = {"checked_at": utcnow().isoformat() + "Z", "cache_seconds": 10, "components": components}
        _expires = time.monotonic() + 10
        return _cached
