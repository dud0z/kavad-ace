import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from adapters.alignment_engine import find_mafft, mafft_version
from auth import AuthenticationMiddleware
from config import settings
from database import SessionLocal, ensure_schema
from job_engine import JobConflictError, job_engine
from observability import JsonLogFormatter, install_observability
from routers.jobs import router as jobs_router
from routers.auth import router as auth_router
from routers.admin import router as admin_router
from routers.security_admin import router as security_router
from routers.external_structure_io import router as external_structure_router
from routers.notices import router as notices_router
from routers.profiles import router as profiles_router, seed_profiles
from routers.projects import router as projects_router
from routers.sequence_pipeline import router as sequence_router
from routers.upload_sessions import router as upload_router
from services.upload_sessions import cleanup_expired
from services.resources import initialize_resources
from services.job_execution import reconcile_execution_scratch, reconcile_upload_reservations
from routers.structure_pipeline import router as structure_router
from routers.prediction_pipeline import router as prediction_router
from routers.md_pipeline import router as md_router
from routers.dashboard import router as dashboard_router
from routers.platform_info import router as platform_info_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx는 쿼리 문자열이 포함된 요청 URL을 INFO로 남긴다. NCBI는 api_key·email을 쿼리로 받으므로
# 기본 INFO 로깅을 그대로 두면 운영 로그에 자격정보가 평문으로 적힌다.
for noisy in ("httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
for handler in logging.getLogger().handlers:
    handler.setFormatter(JsonLogFormatter())
logger = logging.getLogger("kavad")


def _mafft_status() -> dict:
    path = find_mafft()
    return {"available": bool(path), "version": mafft_version(path) if path else None}


async def _monitor_stale_jobs() -> None:
    """생존 신호 지연을 주기 확인하되 실제 종료·재배정을 추정하지 않는다."""
    while True:
        await asyncio.sleep(settings.JOB_RECOVERY_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(job_engine.dispatch_pending)
            await asyncio.to_thread(reconcile_upload_reservations)
            await asyncio.to_thread(reconcile_execution_scratch)
            await asyncio.to_thread(cleanup_expired)
            warned = await asyncio.to_thread(job_engine.recover_stale_jobs)
            if warned:
                logger.warning("생존 신호가 지연된 작업 %d건에 실행 확인 경고를 기록했습니다.", warned)
        except Exception:
            logger.exception("작업 생존 신호 확인에 실패했습니다. 기존 작업 상태를 유지합니다.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    added = ensure_schema()
    if added:
        logger.info("DB schema upgraded: %s", ", ".join(added))
    with SessionLocal() as db:
        seed_profiles(db)
    await asyncio.to_thread(initialize_resources)
    await asyncio.to_thread(cleanup_expired)
    await asyncio.to_thread(job_engine.dispatch_pending)
    await asyncio.to_thread(reconcile_upload_reservations)
    await asyncio.to_thread(reconcile_execution_scratch)
    warned = await asyncio.to_thread(job_engine.recover_stale_jobs)
    if warned:
        logger.warning("생존 신호가 지연된 작업 %d건에 실행 확인 경고를 기록했습니다.", warned)
    app.state.mafft = await asyncio.to_thread(_mafft_status)
    logger.info("%s 백엔드 준비 완료 (ADAPTER_MODE=%s, alignment=%s, MAFFT=%s)",
                settings.PROJECT_NAME, settings.ADAPTER_MODE, settings.ALIGNMENT_ENGINE, app.state.mafft)
    monitor = asyncio.create_task(_monitor_stale_jobs())
    try:
        yield
    finally:
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)


app = FastAPI(
    title=settings.PROJECT_NAME,
    description=settings.PROJECT_DESCRIPTION,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


@app.exception_handler(JobConflictError)
async def job_conflict_handler(_request: Request, exc: JobConflictError):
    return JSONResponse(status_code=409, content={
        "detail": exc.message, "code": "JOB_ALREADY_ACTIVE", "active_job_id": exc.active_job_id,
    }, headers={"Cache-Control": "no-store"})


@app.exception_handler(OperationalError)
async def database_busy_handler(_request: Request, exc: OperationalError):
    busy = getattr(exc.orig, "sqlstate", None) == "55P03"
    return JSONResponse(status_code=409 if busy else 503, content={
        "detail": "다른 작업이 입력이나 정책을 갱신하고 있습니다. 잠시 후 다시 시도하세요." if busy
                  else "데이터베이스 연결을 확인하지 못했습니다. 잠시 후 다시 시도하세요.",
        "code": "RESOURCE_LOCK_BUSY" if busy else "DATABASE_UNAVAILABLE",
    }, headers={"Cache-Control": "no-store", "Retry-After": "2"})


api_routers = (auth_router, admin_router, security_router, notices_router, profiles_router, projects_router, jobs_router, sequence_router, upload_router, structure_router, prediction_router, external_structure_router, md_router, dashboard_router, platform_info_router)
app.add_middleware(AuthenticationMiddleware, api_routers=api_routers)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Excluded-Restricted", "X-Artifact-SHA256", "X-Structure-Format", "X-Request-ID"],
)
install_observability(app)

for router in api_routers:
    app.include_router(router, prefix=settings.API_V1_STR)

# NOTE: /static/artifacts 정적 공개 마운트는 제거됨 (SEC-05). 산출물은 /api/artifacts/{id}/download 로만 제공.


@app.get("/api/health")
def health_check():
    mafft = getattr(app.state, "mafft", None) or {"available": False, "version": None}
    return {
        "status": "healthy",
        "service": "kavad-backend",
        "version": app.version,
        "adapter_mode": settings.ADAPTER_MODE,
        "alignment_engine": settings.ALIGNMENT_ENGINE,
        "mafft": mafft,
        "ncbi_email_configured": bool(settings.NCBI_EMAIL),
        "ncbi_api_key_configured": bool(settings.NCBI_API_KEY),
        "max_upload_mb": settings.MAX_UPLOAD_MB,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True, proxy_headers=False)
