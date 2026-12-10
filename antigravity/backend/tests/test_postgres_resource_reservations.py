"""실제 PostgreSQL의 자원 장부·경합·실행 토큰·발행 대기 계약을 검증한다."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from queue import Queue
from threading import Barrier, Thread
import time
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from config import settings
import job_engine as engine_module
from job_engine import JobConflictError, JobContext, job_engine
from models import AnalysisRun, AppUser, Job, JobDispatch, JobExecution, PathogenProfile, Project, ResourceDevice, ResourcePool, ResourceReservation, utcnow
from services import job_execution, resources
from tasks import execute_job
from tests.test_postgres_job_submission import PostgresSandbox, postgres_sandbox as postgres_sandbox


GIB = 1024**3
GPU_A = "GPU-00000000-0000-0000-0000-000000000001"
GPU_B = "GPU-00000000-0000-0000-0000-000000000002"
WAIT_SECONDS = 10


def known_worker(**changes: Any) -> dict[str, Any]:
    # 계측 입력의 계약만 주입한다. 실제 GPU·워커 프로세스를 사용하지 않는다.
    return {"state": "KNOWN", "runtime_supported": True, "memory_limit_bytes": 8 * GIB, "instance": "contract-worker",
            "concurrency": 4, "observed_at": resources.stamp(utcnow()), **changes}


@dataclass
class ResourceCase:
    sandbox: PostgresSandbox
    sessions: sessionmaker[Session]
    run_id: int
    deliveries: list[str]

    def make_job(self, job_id: str, grade: str = "small", *, gpu: bool = False,
                 queued_at: datetime | None = None, status: str = "QUEUED",
                 with_request: bool = True, with_dispatch: bool = True) -> str:
        with self.sessions() as db:
            job = Job(id=job_id, run_id=self.run_id, job_type="MD_SIMULATION" if gpu else "RESOURCE_CONTRACT",
                status=status, queued_at=queued_at or utcnow(),
                params_json={"public_benchmark": "1UBQ", "compute_platform": "CUDA" if gpu else "CPU"})
            db.add(job)
            db.flush()
            if with_request:
                resources.add_request(db, job, grade)
            if with_dispatch:
                db.add(JobDispatch(job_id=job.id))
            db.commit()
        return job_id

    def device(self, uuid: str = GPU_A, *, observed_at: datetime | None = None) -> None:
        with self.sessions() as db:
            db.add(ResourceDevice(uuid=uuid, pool_id="default", name="계약 검증 장치", enabled=True,
                telemetry_json={"telemetry_state": "KNOWN"}, observed_at=observed_at or utcnow()))
            db.commit()

    def pool(self, **changes: Any) -> None:
        with self.sessions() as db:
            pool = resources.lock_resources(db)
            for name, value in changes.items():
                setattr(pool, name, value)
            db.commit()


@pytest.fixture
def resource_case(postgres_sandbox: PostgresSandbox, monkeypatch: pytest.MonkeyPatch) -> ResourceCase:
    sessions = sessionmaker(bind=postgres_sandbox.engine, autoflush=False, expire_on_commit=False)
    for module in (resources, job_execution, engine_module):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    monkeypatch.setattr(settings, "ADAPTER_MODE", "real")
    monkeypatch.setattr(settings, "RESOURCE_POOL_RAM_MB", 3072)
    monkeypatch.setattr(settings, "RESOURCE_POOL_SLOTS", 4)
    monkeypatch.setattr(settings, "RESOURCE_RAM_GRADES_JSON", '{"small":1024,"standard":2048,"large":3072}')
    monkeypatch.setattr(settings, "RESOURCE_DEFAULT_RAM_GRADE", "standard")
    monkeypatch.setattr(settings, "RESOURCE_WORKER_HEADROOM_MB", 512)
    monkeypatch.setattr(settings, "RESOURCE_WORKER_STALE_SECONDS", 30)
    monkeypatch.setattr(settings, "RESOURCE_REQUEST_LOCK_TIMEOUT_MS", 10000)
    monkeypatch.setattr(job_execution, "cleanup_scratch", lambda *_args: True)
    monkeypatch.setattr(job_execution, "release_upload_reservation", lambda *_args: True)
    deliveries: list[str] = []

    def publish(*, args: list[str], task_id: str) -> None:
        assert args == [task_id]
        with sessions() as observer:
            assert observer.get(Job, task_id) is not None
            request = observer.get(ResourceReservation, task_id)
            assert request is not None and request.state == "HELD"
            assert observer.get(JobDispatch, task_id) is not None
        deliveries.append(task_id)

    async def unused_handler(_context: JobContext) -> None:
        """스케줄링 계약을 확인하므로 실제 분석 핸들러는 실행하지 않는다."""

    monkeypatch.setattr(execute_job, "apply_async", publish)
    monkeypatch.setitem(job_engine._handlers, "RESOURCE_CONTRACT", unused_handler)
    resources.initialize_resources()
    with sessions() as db:
        user = AppUser(username="resource-contract", password_hash="test-only", role="admin")
        profile = PathogenProfile(name="공개 예약 계약", code="RESOURCE-PG-1UBQ", target_protein="Ubiquitin")
        db.add_all([user, profile])
        db.flush()
        project = Project(name="실제 PG 자원 계약", pathogen_profile_id=profile.id, owner_user_id=user.id)
        db.add(project)
        db.flush()
        run = AnalysisRun(project_id=project.id, profile_snapshot_json={"public_benchmark": "1UBQ"})
        db.add(run)
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        assert (pool.ram_capacity_bytes, pool.slot_capacity, pool.default_grade) == (3 * GIB, 4, "standard")
        assert pool.grades_json == {"small": GIB, "standard": 2 * GIB, "large": 3 * GIB}
        pool.runtime_json = known_worker()
        db.commit()
        return ResourceCase(postgres_sandbox, sessions, run.id, deliveries)


def assert_ledger(case: ResourceCase, ram: int, slots: int) -> None:
    with case.sessions() as db:
        pool = db.get(ResourcePool, "default")
        assert pool is not None
        held = db.scalars(select(ResourceReservation).where(ResourceReservation.state == "HELD")).all()
        assert pool.ram_reserved_bytes == sum(row.ram_bytes for row in held) == ram
        assert pool.slots_reserved == len(held) == slots
        assert 0 <= ram <= pool.ram_capacity_bytes and 0 <= slots <= pool.slot_capacity
        for device in db.scalars(select(ResourceDevice)).all():
            assert device.reserved_slots == sum(row.gpu_uuid == device.uuid for row in held)


def state(case: ResourceCase, job_id: str) -> tuple[str, str | None]:
    with case.sessions() as db:
        row = db.get(ResourceReservation, job_id)
        assert row is not None
        return row.state, row.wait_reason


def tagged_session(case: ResourceCase, name: str, pids: Queue[tuple[str, int]]) -> Session:
    db = case.sessions()
    db.execute(text("SELECT set_config('application_name', :name, false)"), {"name": name})
    pid = db.scalar(text("SELECT pg_backend_pid()"))
    assert isinstance(pid, int)
    pids.put((name, pid))
    return db


def observe_advisory_waiters(case: ResourceCase, pids: Queue[tuple[str, int]],
                             names: list[str], errors: Queue[BaseException]) -> None:
    expected = dict(pids.get(timeout=WAIT_SECONDS) for _ in names)
    assert set(expected) == set(names) and len(set(expected.values())) == len(names)
    observed: dict[str, int] = {}
    deadline = time.monotonic() + WAIT_SECONDS
    with case.sandbox.admin.connect() as observer:
        while time.monotonic() < deadline:
            rows = observer.execute(text("""SELECT pid,application_name,wait_event_type,query
                FROM pg_stat_activity WHERE datname=:database_name AND application_name IN (:first,:second)"""),
                {"database_name": case.sandbox.database_name, "first": names[0], "second": names[1]}).mappings().all()
            observed = {row["application_name"]: row["pid"] for row in rows
                        if row["wait_event_type"] == "Lock" and "pg_advisory_xact_lock" in row["query"]}
            if observed == expected or not errors.empty():
                break
            time.sleep(0.02)
    assert errors.empty(), f"경합 시험 실행 실패: {list(errors.queue)!r}"
    assert observed == expected, "서로 다른 두 연결의 자원 advisory 잠금 대기를 관측하지 못했습니다."


def join_threads(threads: list[Thread], errors: Queue[BaseException]) -> None:
    deadline = time.monotonic() + 20
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
    assert not any(thread.is_alive() for thread in threads), "자원 경합 시험의 스레드 종료 시간 초과"
    assert errors.empty(), f"자원 경합 시험 실패: {list(errors.queue)!r}"


def test_admission_serializes_two_postgres_connections_and_never_overbooks(resource_case: ResourceCase) -> None:
    case = resource_case
    for index in range(4):
        case.make_job(f"serial-{index}", queued_at=utcnow() + timedelta(microseconds=index))
    names = [f"resource_admit_{uuid4().hex}_{index}" for index in range(2)]
    pids: Queue[tuple[str, int]] = Queue()
    errors: Queue[BaseException] = Queue()
    outcomes: Queue[int] = Queue()
    start = Barrier(3, timeout=WAIT_SECONDS)

    def admit(name: str) -> None:
        try:
            start.wait()
            outcomes.put(resources.admit_pending(lambda: tagged_session(case, name, pids)))
        except BaseException as error:
            errors.put(error)

    threads = [Thread(target=admit, args=(name,), daemon=True) for name in names]
    with case.sessions() as holder:
        resources.lock_resources(holder)
        try:
            for thread in threads:
                thread.start()
            start.wait()
            observe_advisory_waiters(case, pids, names, errors)
            assert outcomes.empty()
        finally:
            holder.rollback()
            join_threads(threads, errors)
    assert sorted(outcomes.get_nowait() for _ in threads) == [0, 3]
    assert_ledger(case, 3 * GIB, 3)
    assert state(case, "serial-3") == ("WAITING", "WAITING_RAM")


def test_one_gpu_is_exclusive_and_two_gpus_admit_two_jobs_in_one_batch(resource_case: ResourceCase) -> None:
    case = resource_case
    case.device()
    case.make_job("gpu-first", gpu=True)
    case.make_job("gpu-second", gpu=True)
    assert resources.admit_pending() == 1
    assert state(case, "gpu-first") == ("HELD", None)
    assert state(case, "gpu-second") == ("WAITING", "WAITING_GPU_SLOT")
    assert_ledger(case, GIB, 1)
    with case.sessions() as db:
        assert job_engine.cancel(db, "gpu-first")
    case.device(GPU_B)
    case.make_job("gpu-third", gpu=True)
    assert resources.admit_pending() == 2
    with case.sessions() as db:
        held = db.scalars(select(ResourceReservation).where(ResourceReservation.state == "HELD")).all()
        assert {row.job_id for row in held} == {"gpu-second", "gpu-third"}
        assert {row.gpu_uuid for row in held} == {GPU_A, GPU_B}
    assert_ledger(case, 2 * GIB, 2)


def test_fifo_blocks_smaller_followers_but_skips_an_unrunnable_head(resource_case: ResourceCase) -> None:
    case = resource_case
    case.make_job("fifo-running")
    assert resources.admit_pending() == 1
    case.pool(grades_json={"small": GIB, "standard": 2 * GIB, "large": 3 * GIB, "oversized": 4 * GIB})
    case.make_job("fifo-impossible", "oversized")
    case.make_job("fifo-large", "large")
    case.make_job("fifo-small")
    assert resources.admit_pending() == 0
    assert state(case, "fifo-impossible") == ("UNRUNNABLE", "UNSCHEDULABLE")
    assert state(case, "fifo-large") == ("WAITING", "WAITING_RAM")
    assert state(case, "fifo-small") == ("WAITING", "WAITING_FIFO")
    with case.sessions() as db:
        assert job_engine.cancel(db, "fifo-running")
    assert resources.admit_pending() == 1
    assert state(case, "fifo-large") == ("HELD", None)
    assert state(case, "fifo-small") == ("WAITING", "WAITING_RAM")
    assert_ledger(case, 3 * GIB, 1)


def test_pause_unknown_stale_and_headroom_mismatch_preserve_waiting_requests(resource_case: ResourceCase) -> None:
    case = resource_case
    case.make_job("gate-cpu")
    for changes, reason in (
        ({"paused": True}, "ADMIN_HOLD"),
        ({"paused": False, "runtime_json": {}}, "NO_WORKER_AVAILABLE"),
        ({"runtime_json": known_worker(observed_at=resources.stamp(utcnow() - timedelta(seconds=60)))}, "NO_WORKER_AVAILABLE"),
        ({"runtime_json": known_worker(memory_limit_bytes=3 * GIB)}, "WORKER_CONFIGURATION_MISMATCH"),
        ({"runtime_json": known_worker(concurrency=3)}, "WORKER_CONFIGURATION_MISMATCH"),
    ):
        case.pool(**changes)
        assert resources.admit_pending() == 0
        assert state(case, "gate-cpu") == ("WAITING", reason)
        assert_ledger(case, 0, 0)
    case.pool(runtime_json=known_worker(memory_limit_bytes=3 * GIB + 512 * 1024**2))
    assert resources.admit_pending() == 1
    assert_ledger(case, GIB, 1)


def test_stale_gpu_and_unaccounted_legacy_execution_hold_new_work(resource_case: ResourceCase) -> None:
    case = resource_case
    case.device(observed_at=utcnow() - timedelta(seconds=60))
    case.make_job("gate-gpu", gpu=True)
    assert resources.admit_pending() == 0
    assert state(case, "gate-gpu") == ("WAITING", "WAITING_GPU_SLOT")
    case.make_job("legacy-active", status="RUNNING", with_request=False, with_dispatch=False)
    case.make_job("legacy-queued", with_request=False)
    assert resources.admit_pending() == 0
    assert state(case, "gate-gpu") == ("WAITING", "LEGACY_EXECUTION_UNACCOUNTED")
    assert state(case, "legacy-queued") == ("WAITING", "LEGACY_EXECUTION_UNACCOUNTED")
    with case.sessions() as db:
        assert db.get(ResourceReservation, "legacy-active") is None
        active = db.get(Job, "legacy-active")
        device = db.get(ResourceDevice, GPU_A)
        assert active is not None and device is not None
        active.status, active.ended_at = "FAILED", utcnow()
        device.observed_at = utcnow()
        db.commit()
    assert resources.admit_pending() == 2
    assert_ledger(case, 3 * GIB, 2)


def test_claim_and_queued_cancel_race_preserves_one_owner_and_correct_release(
    resource_case: ResourceCase, monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = resource_case
    case.make_job("claim-cancel")
    assert resources.admit_pending() == 1
    names = [f"resource_claim_{uuid4().hex}", f"resource_cancel_{uuid4().hex}"]
    pids: Queue[tuple[str, int]] = Queue()
    errors: Queue[BaseException] = Queue()
    results: Queue[tuple[str, Any]] = Queue()
    start = Barrier(3, timeout=WAIT_SECONDS)
    monkeypatch.setattr(job_execution, "SessionLocal", lambda: tagged_session(case, names[0], pids))

    def claim() -> None:
        try:
            start.wait()
            results.put(("claim", job_execution.claim_execution("claim-cancel", "계약 워커",
                {"worker_instance": "contract-worker"}, {"ram_limit_bytes": GIB})))
        except BaseException as error:
            errors.put(error)

    def cancel() -> None:
        try:
            start.wait()
            with tagged_session(case, names[1], pids) as db:
                results.put(("cancel", job_engine.cancel(db, "claim-cancel")))
        except BaseException as error:
            errors.put(error)

    threads = [Thread(target=claim, daemon=True), Thread(target=cancel, daemon=True)]
    with case.sessions() as holder:
        resources.lock_resources(holder)
        try:
            for thread in threads:
                thread.start()
            start.wait()
            observe_advisory_waiters(case, pids, names, errors)
            assert results.empty()
        finally:
            holder.rollback()
            join_threads(threads, errors)
    outcomes = dict(results.get_nowait() for _ in threads)
    assert outcomes["cancel"] is True
    monkeypatch.setattr(job_execution, "SessionLocal", case.sessions)
    token = outcomes["claim"]
    with case.sessions() as db:
        job, execution = db.get(Job, "claim-cancel"), db.get(JobExecution, "claim-cancel")
        assert job is not None
        if token is None:
            assert job.status == "CANCELLED" and execution is None
            assert state(case, job.id) == ("RELEASED", None)
        else:
            assert job.status == "CANCEL_REQUESTED" and execution is not None
            assert execution.attempt_token == token and execution.state == "STOPPING"
    if token is not None:
        assert_ledger(case, GIB, 1)
        job_execution.finish_execution("claim-cancel", token, -15, True, "CANCELLED")
    assert_ledger(case, 0, 0)
    case.make_job("cancel-before-claim")
    assert resources.admit_pending() == 1
    with case.sessions() as db:
        assert job_engine.cancel(db, "cancel-before-claim")
    assert job_execution.claim_execution("cancel-before-claim", "지연 배송", {"worker_instance": uuid4().hex},
        {"ram_limit_bytes": GIB}) is None
    assert_ledger(case, 0, 0)


def test_claim_token_fence_and_verified_exit_return_capacity_exactly_once(
    resource_case: ResourceCase, monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = resource_case
    case.make_job("token-exit")
    assert resources.admit_pending() == 1
    limits = resources.allocation_for_job("token-exit")
    assert limits is not None and limits["ram_limit_bytes"] == GIB
    with pytest.raises(resources.ResourceNotReady):
        job_execution.claim_execution("token-exit", "잘못된 한도", {"worker_instance": uuid4().hex}, {"ram_limit_bytes": 2 * GIB})
    assert_ledger(case, GIB, 1)
    with pytest.raises(resources.ResourceNotReady):
        job_execution.claim_execution("token-exit", "다른 워커", {"worker_instance": "foreign-worker"}, limits)
    with case.sessions() as db:
        assert db.get(JobExecution, "token-exit") is None
        request = db.get(ResourceReservation, "token-exit")
        assert request is not None and request.attempt_token is None
    token = job_execution.claim_execution("token-exit", "계약 워커", {"worker_instance": "contract-worker"}, limits)
    assert token is not None
    assert job_execution.claim_execution("token-exit", "중복 워커", {"worker_instance": uuid4().hex}, limits) is None
    with case.sessions() as db:
        pool = resources.lock_resources(db)
        with pytest.raises(resources.ResourceNotReady):
            resources.release_locked(db, pool, "token-exit", "wrong-token")
        db.rollback()
    assert_ledger(case, GIB, 1)
    job_execution.finish_execution("token-exit", "wrong-token", -9, True, "PROCESS_EXIT")
    assert_ledger(case, GIB, 1)
    release = resources.release_locked

    def interrupted_release(db: Session, pool: ResourcePool, job_id: str, attempt: str | None = None) -> bool:
        release(db, pool, job_id, attempt)
        raise RuntimeError("검증용 종료 커밋 전 중단")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(resources, "release_locked", interrupted_release)
        with pytest.raises(RuntimeError, match="종료 커밋 전 중단"):
            job_execution.finish_execution("token-exit", token, 0, True, "PROCESS_EXIT")
    assert_ledger(case, GIB, 1)
    with case.sessions() as db:
        before_commit = db.get(JobExecution, "token-exit")
        assert before_commit is not None and before_commit.state == "STARTING" and before_commit.ended_at is None
    job_execution.finish_execution("token-exit", token, 0, True, "PROCESS_EXIT")
    job_execution.finish_execution("token-exit", token, 0, True, "PROCESS_EXIT")
    assert_ledger(case, 0, 0)
    with case.sessions() as db:
        execution = db.get(JobExecution, "token-exit")
        reservation = db.get(ResourceReservation, "token-exit")
        assert execution is not None and reservation is not None
        assert execution.state == "EXITED" and execution.ended_at is not None
        assert reservation.state == "RELEASED" and reservation.attempt_token == token
        assert reservation.released_at is not None


def test_unverified_exit_keeps_capacity_and_rejects_retry_until_verified(resource_case: ResourceCase) -> None:
    case = resource_case
    case.make_job("unverified")
    assert resources.admit_pending() == 1
    token = job_execution.claim_execution("unverified", "계약 워커", {"worker_instance": "contract-worker"}, {"ram_limit_bytes": GIB})
    assert token is not None
    assert job_execution.start_execution("unverified", token, {})
    with case.sessions() as db:
        job = db.get(Job, "unverified")
        assert job is not None
        job.status, job.error_class = "FAILED", "RESOURCE_LIMIT_RAM"
        db.commit()
    job_execution.finish_execution("unverified", token, -9, False, "RESOURCE_LIMIT_RAM")
    assert_ledger(case, GIB, 1)
    with case.sessions() as db:
        execution = db.get(JobExecution, "unverified")
        assert execution is not None and execution.state == "UNVERIFIED" and execution.ended_at is None
        with pytest.raises(JobConflictError):
            job_engine.retry(db, "unverified", "standard")
        db.rollback()
    job_execution.finish_execution("unverified", token, -9, True, "RESOURCE_LIMIT_RAM")
    assert_ledger(case, 0, 0)


def test_retry_uses_new_larger_request_without_mutating_original_and_publishes_after_commit(resource_case: ResourceCase) -> None:
    case = resource_case
    case.make_job("retry-original")
    assert resources.admit_pending() == 1
    token = job_execution.claim_execution("retry-original", "계약 워커", {"worker_instance": "contract-worker"}, {"ram_limit_bytes": GIB})
    assert token is not None
    job_execution.finish_execution("retry-original", token, -9, True, "RESOURCE_LIMIT_RAM")
    with case.sessions() as db:
        original = db.get(Job, "retry-original")
        previous = db.get(ResourceReservation, "retry-original")
        assert original is not None and previous is not None
        original.result_json = {"preserved": True}
        db.commit()
        original_params = dict(original.params_json or {})
        original_released_at = previous.released_at
        retried = job_engine.retry(db, original.id, "standard")
        new_id = retried.id
    assert new_id != "retry-original" and case.deliveries == []
    assert job_engine.dispatch_pending(new_id, session_factory=case.sessions) == 1
    assert case.deliveries == [new_id]
    with case.sessions() as db:
        original, saved_retry = db.get(Job, "retry-original"), db.get(Job, new_id)
        previous, request = db.get(ResourceReservation, "retry-original"), db.get(ResourceReservation, new_id)
        assert original is not None and saved_retry is not None and previous is not None and request is not None
        assert original.status == "FAILED" and original.error_class == "RESOURCE_LIMIT_RAM"
        assert original.result_json == {"preserved": True}
        assert original.params_json == saved_retry.params_json == original_params
        assert (previous.ram_grade, previous.ram_bytes, previous.state, previous.released_at) == (
            "small", GIB, "RELEASED", original_released_at)
        assert previous.attempt_token == token
        assert saved_retry.retry_of == original.id
        assert (request.ram_grade, request.ram_bytes, request.state) == ("standard", 2 * GIB, "HELD")
    assert_ledger(case, 2 * GIB, 1)


def test_outbox_publishes_only_held_and_keeps_reservation_during_broker_retry(
    resource_case: ResourceCase, monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = resource_case
    case.make_job("outbox-held", "large")
    case.make_job("outbox-waiting")

    def unavailable(**_kwargs: Any) -> None:
        raise ConnectionError("검증용 발행 실패")

    monkeypatch.setattr(execute_job, "apply_async", unavailable)
    assert job_engine.dispatch_pending(session_factory=case.sessions) == 0
    assert state(case, "outbox-held") == ("HELD", None)
    assert state(case, "outbox-waiting") == ("WAITING", "WAITING_RAM")
    assert_ledger(case, 3 * GIB, 1)
    with case.sessions() as db:
        held, waiting = db.get(JobDispatch, "outbox-held"), db.get(JobDispatch, "outbox-waiting")
        assert held is not None and waiting is not None
        assert (held.attempts, held.sent_at, held.last_error_code) == (1, None, "QUEUE_UNAVAILABLE")
        assert (waiting.attempts, waiting.sent_at) == (0, None)
        held.next_attempt_at = utcnow() - timedelta(seconds=1)
        db.commit()

    def publish(*, args: list[str], task_id: str) -> None:
        assert args == [task_id]
        case.deliveries.append(task_id)

    monkeypatch.setattr(execute_job, "apply_async", publish)
    assert job_engine.dispatch_pending(session_factory=case.sessions) == 1
    assert job_engine.dispatch_pending(session_factory=case.sessions) == 0
    assert case.deliveries == ["outbox-held"]
    with case.sessions() as db:
        held, waiting = db.get(JobDispatch, "outbox-held"), db.get(JobDispatch, "outbox-waiting")
        assert held is not None and waiting is not None
        assert held.attempts == 2 and held.sent_at is not None and held.last_error_code is None
        assert waiting.attempts == 0 and waiting.sent_at is None
