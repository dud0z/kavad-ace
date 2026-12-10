"""격리 실행 검증 이미지에서만 가져오는 고정 native 시험 핸들러 레지스트리."""
import ctypes
import hashlib
import mmap
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from sqlalchemy.engine import make_url

from config import settings
from job_engine import JobContext, job_engine
from storage import job_artifact_dir


def guard() -> None:
    url = make_url(settings.DATABASE_URL)
    if (os.environ.get("KAVAD_VERIFY_SCOPE") != "isolated-execution" or url.host != "postgres"
            or not (url.database or "").startswith("kavad_execution_check_")
            or settings.ADAPTER_MODE != "mock" or settings.STORAGE_DIR != Path("/verification-storage")):
        raise RuntimeError("고정 시험 레지스트리는 전용 격리 실행 스택에서만 사용할 수 있습니다.")


guard()


def probe_directory(job_id: str) -> Path:
    if not job_id.startswith("J-EXECVERIFY-") or not job_id.removeprefix("J-EXECVERIFY-").isalnum():
        raise ValueError("검증 작업 식별자가 올바르지 않습니다.")
    directory = settings.STORAGE_DIR / "execution-verification" / job_id
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _wait_forever() -> None:
    library = ctypes.CDLL(None)
    while True:
        library.usleep(1000000)


def _cpu_forever() -> None:
    while True:
        hashlib.pbkdf2_hmac("sha256", b"public-compute-probe", b"isolated-test", 2000000)


def _memory_forever() -> None:
    allocation = mmap.mmap(-1, 320 * 1024 * 1024)
    for offset in range(0, len(allocation), 4096):
        allocation[offset] = 1
    _wait_forever()


@job_engine.register("EXECUTION_NATIVE_PROBE")
async def native_probe(ctx: JobContext) -> None:
    guard()
    mode = ctx.params.get("mode")
    if mode not in ("cpu", "memory", "tree", "wait"):
        raise ValueError("고정 native 검증 모드가 아닙니다.")
    directory = probe_directory(ctx.job_id)
    marker = directory / "pids.txt"
    with marker.open("a", encoding="utf-8") as stream:
        stream.write(f"{os.getpid()}\n")
    # 등록되지 않은 현재 시도 파일은 실제 종료 후 정리되어야 한다.
    scratch = job_artifact_dir(ctx.run_id, ctx.job_id) / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "uncommitted-probe.tmp").write_text("격리 검증", encoding="utf-8")
    # 기본 Python 임시 파일과 도구의 환경도 감독자가 정리할 소유 경로를 사용한다.
    assert Path(tempfile.gettempdir()).resolve() == scratch.resolve()
    assert all(Path(os.environ[name]).resolve() == scratch.resolve() for name in ("TMPDIR", "TEMP", "TMP"))
    with tempfile.NamedTemporaryFile(delete=False) as temporary:
        assert Path(temporary.name).parent.resolve() == scratch.resolve()
        temporary.write(b"isolated-owned-temporary")
    ctx.progress(10, "격리된 native 프로세스 경계 검증")
    ctx.set_result(probe_started=True)
    if mode == "tree":
        subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "leaf"],
                         env={**os.environ, "KAVAD_PROBE_PID_FILE": str(marker)},
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    callback = _cpu_forever if mode == "cpu" else _memory_forever if mode == "memory" else _wait_forever
    await ctx.run_blocking(callback)
