"""승인된 실행 토큰으로만 핸들러를 가져오는 독립 작업 프로세스 진입점."""
from __future__ import annotations

import ctypes
import json
import os
import select
import signal
import sys
import time

from services.process_identity import identity_alive, read_process, same_process


def bootstrap(parent: dict, ready_fd: int, timeout: float) -> bool:
    """부모 확인 → READY → 제한 시간 안의 GO 순서로 무거운 가져오기를 차단한다."""
    try:
        if identity_alive(parent) is not True or os.getppid() != int(parent["pid"]):
            return False
        library = ctypes.CDLL(None, use_errno=True)
        # 부모 사망 신호는 보조 장치이며 최종 종료 판정은 감독자가 담당한다.
        if library.prctl(1, getattr(signal, "SIGKILL", 9), 0, 0, 0) != 0:
            return False
        if os.getppid() != int(parent["pid"]) or not same_process(parent, read_process(int(parent["pid"]))):
            return False
        os.write(ready_fd, b"READY\n")
        os.close(ready_fd)
        deadline = time.monotonic() + max(0.01, timeout)
        data = b""
        while len(data) <= 3:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([sys.stdin.fileno()], [], [], remaining)[0]:
                return False
            piece = os.read(sys.stdin.fileno(), 4 - len(data))
            if not piece:
                return False
            data += piece
            if data.endswith(b"\n"):
                return data == b"GO\n" and identity_alive(parent) is True
        return False
    except (OSError, ValueError, KeyError):
        return False
    finally:
        try:
            os.close(ready_fd)
        except OSError:
            pass


def main() -> int:
    if len(sys.argv) != 7:
        return 64
    job_id, attempt_token, worker_hostname, parent_json, ready_fd, timeout = sys.argv[1:]
    if not bootstrap(json.loads(parent_json), int(ready_fd), float(timeout)):
        return 75
    # 승인 전에는 DB·라우터·도구 의존성을 가져오지 않는다.
    from database import SessionLocal
    from models import Job, JobExecution
    from services.execution_context import configure_attempt_temp
    with SessionLocal() as db:
        job, execution = db.get(Job, job_id), db.get(JobExecution, job_id)
        if (job is None or execution is None or job.status != "RUNNING"
                or execution.state != "RUNNING" or execution.attempt_token != attempt_token):
            return 75
        configure_attempt_temp(job.run_id, job.id, attempt_token)
    import asyncio
    from job_engine import job_engine
    from routers import sequence_pipeline, structure_pipeline, prediction_pipeline, md_pipeline  # noqa: F401
    from services import upload_jobs  # noqa: F401
    from services import infrastructure_probe  # noqa: F401
    if os.environ.get("KAVAD_VERIFY_SCOPE") == "isolated-execution":
        # 고정된 검증 레지스트리만 허용하며 일반 서비스에는 시험 API를 만들지 않는다.
        from tests import execution_registry  # noqa: F401
    asyncio.run(job_engine.execute(job_id, worker=worker_hostname, attempt_token=attempt_token))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
