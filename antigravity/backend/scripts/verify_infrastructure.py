"""실제 PostgreSQL·Redis·Celery를 검증한다. 별도 임시 DB·큐만 사용하며 분석 도구는 실행하지 않는다."""
import json
import os
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from celery import Celery
from celery.contrib.testing.worker import start_worker
from kombu import Queue
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from config import settings


@contextmanager
def _verified_worker(app: Celery, queue_name: str, hostname: str,
                     shutdown: dict[str, Any]) -> Iterator[Any]:
    """내장 워커의 실제 소유 스레드와 실행기가 끝나야 임시 DB 삭제를 허용한다."""
    from celery_app import ExecutionGuardian
    from services.process_runtime import stop_guardian

    before = set(threading.enumerate())
    owned: set[threading.Thread] = set()
    worker = None
    guardians = []
    shutdown.update(started=True, verified=False)
    try:
        with start_worker(app, pool="threads", concurrency=settings.RESOURCE_POOL_SLOTS, queues=[queue_name],
                          hostname=hostname, perform_ping_check=False, shutdown_timeout=15) as worker:
            owned.update(set(threading.enumerate()) - before)
            guardians = [step.handle for step in worker.steps
                         if isinstance(step, ExecutionGuardian) and step.handle is not None]
            for guardian in guardians:
                owned.update((guardian.thread, guardian.telemetry_thread))
            try:
                yield worker
            finally:
                owned.update(set(threading.enumerate()) - before)
                # start_worker는 cold terminate를 사용한다. 해당 경로는 이 bootstep의 stop을 호출하지 않는다.
                for guardian in guardians:
                    stop_guardian(guardian)
    finally:
        # cold terminate의 스레드 풀은 executor.shutdown을 호출하지 않으므로 소유 풀을 명시적으로 닫는다.
        if worker is not None:
            executor = getattr(worker.pool, "executor", None)
            if executor is not None:
                owned.update(executor._threads)
                executor.shutdown(wait=False, cancel_futures=True)
        owned.update(set(threading.enumerate()) - before)
        deadline = time.monotonic() + 15
        for thread in owned:
            if thread.is_alive():
                thread.join(timeout=max(0, deadline - time.monotonic()))
        alive = sorted(thread.name for thread in owned if thread.is_alive())
        if alive:
            raise RuntimeError(f"임시 DB 삭제 전 소유 워커 스레드 종료를 확인하지 못했습니다: {alive}")
        from database import SessionLocal
        from models import JobExecution
        with SessionLocal() as db:
            executions = db.query(JobExecution.state).all()
            if any(state != "EXITED" for (state,) in executions):
                raise RuntimeError("임시 DB 삭제 전 작업 실행기의 종료가 확인되지 않았습니다.")
        observer_threads = [guardian.telemetry_thread for guardian in guardians]
        assert all(not thread.is_alive() for thread in observer_threads)
        shutdown.update(verified=True, guardian_threads_stopped=len(guardians),
                        resource_observer_threads_stopped=len(observer_threads),
                        worker_threads_joined=len(owned), active_threads=0,
                        executions_exited=len(executions))


def main() -> None:
    token = uuid.uuid4().hex
    db_name = f"kavad_infra_{token}"
    queue_name = f"kavad-infra-{token}"
    original_url = make_url(settings.DATABASE_URL)
    if original_url.get_backend_name() != "postgresql":
        raise RuntimeError("이 검증은 실제 PostgreSQL 연결이 필요합니다.")
    if not settings.CELERY_BROKER_URL.startswith(("redis://", "rediss://")):
        raise RuntimeError("이 검증은 실제 Redis 브로커가 필요합니다.")
    admin = create_engine(original_url, isolation_level="AUTOCOMMIT")
    redis = Redis.from_url(settings.CELERY_BROKER_URL, decode_responses=True)
    production = Celery("kavad-infra-health", broker=settings.CELERY_BROKER_URL, set_as_current=False)
    key = f"kavad:infra:{token}"
    report: dict[str, Any] = {}
    created = False
    app = None
    test_engine = None
    worker_shutdown: dict[str, Any] = {"started": False, "verified": False}
    inherited = {key: os.environ.get(key) for key in ("DATABASE_URL", "KAVAD_STORAGE_DIR", "KAVAD_VERIFY_SCOPE")}
    try:
        assert redis.ping()
        redis.set(key, token, ex=60)
        assert redis.get(key) == token
        assert redis.ttl(key) > 0
        report["redis"] = {"ping": "PONG", "set_get_ttl": True, "version": redis.info("server")["redis_version"]}
        with admin.connect() as conn:
            report["postgresql"] = {"version": conn.scalar(text("SELECT version()")), "connected": True}
            # 검증 이름은 고정 접두사와 UUID만 포함하므로 SQL 식별자로 안전하다.
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
            created = True
        deadline = time.monotonic() + 20
        workers: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not workers:
            workers = production.control.ping(timeout=2)
        if not workers:
            raise RuntimeError("실행 중인 서비스 워커가 Redis를 통한 ping에 응답하지 않았습니다.")
        report["service_workers"] = sorted(name for response in workers for name in response)

        with tempfile.TemporaryDirectory(prefix="kavad-infra-") as storage:
            password = os.environ["KAVAD_RUNTIME_PASSWORD"]
            settings.DATABASE_URL = original_url.set(database=db_name, username="kavad_runtime", password=password).render_as_string(hide_password=False)
            os.environ["DATABASE_URL"] = settings.DATABASE_URL
            os.environ["KAVAD_STORAGE_DIR"] = storage
            # 이 도구는 고정 인프라 핸들러만 사용하며 별도 native 시험 레지스트리를 가져오지 않는다.
            os.environ.pop("KAVAD_VERIFY_SCOPE", None)
            settings.STORAGE_DIR = Path(storage)
            # DB 모듈은 임시 DB 설정 이후에 로드해 서비스 DB와 분리한다.
            from database import SessionLocal, engine
            from scripts.migrate_schema import upgrade, apply_runtime_policy
            from models import AnalysisRun, Job, JobExecution, PathogenProfile, Project
            from job_engine import job_engine
            from services import infrastructure_probe  # noqa: F401
            from celery_app import celery_app
            from tasks import execute_job  # noqa: F401
            test_engine, app = engine, celery_app
            app.conf.task_default_queue = queue_name
            app.conf.task_queues = (Queue(queue_name),)

            migration = create_engine(original_url.set(database=db_name), hide_parameters=True)
            try:
                upgrade(migration)
                apply_runtime_policy(migration, password)
            finally:
                migration.dispose()
            from services.resources import initialize_resources
            initialize_resources()
            with SessionLocal() as db:
                profile = PathogenProfile(name="인프라 검증", code="INFRA", target_protein="software-only")
                db.add(profile)
                db.flush()
                project = Project(name="임시 연결 검증", pathogen_profile_id=profile.id)
                db.add(project)
                db.flush()
                run = AnalysisRun(project_id=project.id, profile_snapshot_json={}, parameters_json={})
                db.add(run)
                db.commit()
                run_id = run.id

            def wait(job_id, wanted=None):
                states: list[str] = []
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    with SessionLocal() as db:
                        job = db.get(Job, job_id)
                        if job is None:
                            raise RuntimeError("검증 작업 레코드가 없습니다.")
                        if not states or states[-1] != job.status:
                            states.append(job.status)
                        execution = db.get(JobExecution, job_id)
                        terminal = job.status in ("SUCCEEDED", "FAILED", "CANCELLED")
                        exited = execution is not None and execution.state == "EXITED"
                        if job.status == wanted and (not terminal or exited) or (wanted is None and terminal and exited):
                            return job, states
                    time.sleep(0.02)
                raise RuntimeError(f"검증 작업 완료 시간 초과: {job_id}, {states}")

            # 워커 시작 전에 넣어 QUEUED 상태와 실제 Redis 배송을 모두 확인한다.
            with SessionLocal() as db:
                queued = job_engine.enqueue(db, run_id, "INFRA_PROBE", {"token": token})
                assert queued.status == "QUEUED"
                job_id = queued.id
            with _verified_worker(app, queue_name, f"infra-{token}@local", worker_shutdown):
                done, states = wait(job_id)
                assert done.status == "SUCCEEDED", (done.error_class, done.error_message)
                assert done.result_json["token"] == token and done.progress == 100
                assert done.worker and done.worker != "celery"
                assert "RUNNING" in states
                assert done.heartbeat_at and done.started_at and done.ended_at
                report["job"] = {"states": list(dict.fromkeys(["QUEUED", *states])), "progress": done.progress,
                                 "result_persisted": True, "worker": done.worker}

                with SessionLocal() as db:
                    failed_id = job_engine.enqueue(db, run_id, "INFRA_EXPECTED_FAILURE", {"token": token}).id
                failed, _ = wait(failed_id)
                assert failed.status == "FAILED" and failed.error_class == "INFRA_EXPECTED_FAILURE"
                with SessionLocal() as db:
                    retry_id = job_engine.retry(db, failed_id).id
                retried, _ = wait(retry_id)
                assert retried.status == "FAILED" and retried.retry_of == failed_id
                assert retried.params_json["token"] == token
                report["failure_retry"] = True

                with SessionLocal() as db:
                    cancel_id = job_engine.enqueue(db, run_id, "INFRA_PROBE", {"token": token, "delay": 1}).id
                running, _ = wait(cancel_id, "RUNNING")
                assert running.status == "RUNNING"
                with SessionLocal() as db:
                    assert job_engine.cancel(db, cancel_id)
                cancelled, _ = wait(cancel_id)
                assert cancelled.status == "CANCELLED"
                report["running_cancel"] = True
            report["isolated_database"] = True
            report["worker_shutdown"] = worker_shutdown
    finally:
        try:
            redis.delete(key)
            # 검증 전용 큐만 지운다. 서비스 큐와 데이터는 건드리지 않는다.
            if app is not None:
                with app.connection_for_write() as connection:
                    connection.default_channel.queue_delete(queue=queue_name)
                app.close()
            if test_engine is not None:
                test_engine.dispose()
            if created:
                if worker_shutdown["started"] and not worker_shutdown["verified"]:
                    raise RuntimeError("워커 종료 증거가 없어 임시 DB 삭제를 보류합니다.")
                with admin.connect() as conn:
                    conn.execute(text(f'DROP DATABASE "{db_name}"'))
        finally:
            production.close()
            admin.dispose()
            redis.close()
            for name, value in inherited.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    report["temporary_resources_removed"] = True
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
