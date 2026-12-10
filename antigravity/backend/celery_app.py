"""API와 별도 워커가 공유하는 Celery 설정. Job 상태와 결과는 DB에 보관한다."""
from celery import Celery, bootsteps
from celery.signals import worker_process_init
import logging
import os
import uuid
from config import settings

# 워커가 NCBI 수집을 실행한다. httpx는 쿼리 문자열이 포함된 요청 URL을 INFO로 남기고
# NCBI는 api_key·email을 쿼리로 받으므로, 그대로 두면 워커 로그에 자격정보가 평문으로 적힌다.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# pool을 만들기 전에 정해 prefork 감독자도 같은 워커 시도를 식별한다.
os.environ.setdefault("KAVAD_WORKER_INSTANCE", uuid.uuid4().hex)

celery_app = Celery("kavad", broker=settings.CELERY_BROKER_URL, include=["tasks"])
celery_app.conf.update(
    task_default_queue="kavad",
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=3,
    task_publish_retry=False,
    broker_transport_options={"visibility_timeout": 86400, "socket_connect_timeout": 3, "socket_timeout": 3},
    timezone="Asia/Seoul",
    enable_utc=True,
)


class ValidateSchema(bootsteps.StartStopStep):
    def __init__(self, _worker, **_kwargs):
        from database import ensure_schema
        ensure_schema()


celery_app.steps["worker"].add(ValidateSchema)


@worker_process_init.connect
def reset_child_database_pool(**_kwargs):
    from database import engine
    engine.dispose(close=False)


class ExecutionGuardian(bootsteps.StartStopStep):
    requires = {"celery.worker.components:Pool"}

    def __init__(self, _worker, **_kwargs):
        self.handle = None

    def start(self, worker):
        from services.process_runtime import start_guardian
        self.handle = start_guardian(worker.hostname, concurrency=int(worker.concurrency))

    def stop(self, _worker):
        if self.handle is not None:
            from services.process_runtime import stop_guardian
            stop_guardian(self.handle)


celery_app.steps["worker"].add(ExecutionGuardian)
