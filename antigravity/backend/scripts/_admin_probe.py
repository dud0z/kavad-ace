"""관리자 실환경 검증 전용 진입점. 일반 API·워커에서는 가져오지 않는다."""
import asyncio

from config import settings

# 검증 핸들러가 기존 서비스 DB에 등록되지 않도록 먼저 확인한다.
from sqlalchemy.engine import make_url

if not (make_url(settings.DATABASE_URL).database or "").startswith("kavad_admin_check_"):
    raise RuntimeError("관리자 검증 전용 임시 DB에서만 실행할 수 있습니다.")

from celery_app import celery_app  # noqa: E402,F401
from database import SessionLocal  # noqa: E402
from job_engine import JobError, job_engine  # noqa: E402
from main import app as api  # noqa: E402,F401
from models import Job  # noqa: E402


@job_engine.register("ADMIN_SOFTWARE_PROBE")
async def software_probe(ctx):
    """일반 메타데이터만 기록하며 외부 분석 도구·생물학 데이터는 사용하지 않는다."""
    ctx.progress(25, "관리자 검증: 별도 워커 실행 확인")
    with SessionLocal() as db:
        job = db.get(Job, ctx.job_id)
        retry = bool(job and job.retry_of)
    if ctx.params.get("fail_once") and not retry:
        raise JobError("ADMIN_EXPECTED_FAILURE", "관리자 실패·재시도 검증용 오류")
    await asyncio.sleep(min(float(ctx.params.get("delay", 1)), 10))
    ctx.check_cancelled()
    ctx.set_result(software_probe=True, separate_worker=True)
