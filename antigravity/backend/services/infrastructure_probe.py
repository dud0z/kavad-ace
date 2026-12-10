"""계산 도구 없이 DB·큐·실행 수명을 확인하는 고정 소프트웨어 검증 핸들러."""
import asyncio
import re

from job_engine import JobError, job_engine


@job_engine.register("INFRA_PROBE")
async def probe(ctx):
    token = str(ctx.params.get("token", ""))
    delay = float(ctx.params.get("delay", 0.5))
    if not re.fullmatch(r"[0-9a-f]{32}", token) or not 0 <= delay <= 2:
        raise JobError("INFRA_INVALID", "소프트웨어 검증 입력이 올바르지 않습니다.")
    ctx.progress(25, "실제 Redis 배송과 PostgreSQL 상태 저장 확인")
    await asyncio.sleep(delay)
    ctx.set_result(token=token, database="postgresql", broker="redis")


@job_engine.register("INFRA_EXPECTED_FAILURE")
async def fail(_ctx):
    raise JobError("INFRA_EXPECTED_FAILURE", "실패·재시도 상태 저장 검증")
