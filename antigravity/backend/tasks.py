"""워크 프로세스에서만 기존 비동기 핸들러를 실행한다."""
from celery_app import celery_app
from celery.worker.control import inspect_command
from sqlalchemy.exc import OperationalError
from services.resources import ResourceNotReady


def supervise_job(job_id: str, worker: str, redelivered: bool = False) -> None:
    from services.process_runtime import supervise_job as supervise
    supervise(job_id, worker, redelivered)


@inspect_command()
def md_runtime_info(_state, **_kwargs):
    from services.md_runtime import inspect_local_md_runtime
    return inspect_local_md_runtime()


@celery_app.task(bind=True, name="kavad.execute_job", autoretry_for=(OperationalError, ResourceNotReady),
                 retry_backoff=True, retry_jitter=True, max_retries=None)
def execute_job(self, job_id: str) -> None:
    # 계산 모듈은 READY/GO 승인 뒤 별도 실행기에서 가져온다.
    supervise_job(job_id, self.request.hostname or "celery",
                  bool(self.request.delivery_info.get("redelivered")))
