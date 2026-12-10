"""생물 데이터 없이 native 대기·메모리·다중 프로세스 종료를 검증한다."""
from __future__ import annotations

import ctypes
import json
import mmap
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from job_runner import bootstrap
from services.process_identity import discover_tree, process_identity


def record_pid() -> None:
    marker = os.environ.get("KAVAD_PROBE_PID_FILE")
    if marker:
        with Path(marker).open("a", encoding="utf-8") as stream:
            stream.write(f"{os.getpid()}\n")


def native_wait() -> None:
    library = ctypes.CDLL(None)
    while True:
        library.usleep(1000000)


def main() -> int:
    mode = sys.argv[1]
    if mode == "late-leader":
        record_pid()
        gate = Path(os.environ["KAVAD_PROBE_FORK_GATE"])
        deadline = time.monotonic() + 5
        while not gate.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not gate.exists():
            return 75
        subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "grandchild"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 0
    if mode == "supervisor":
        parent = process_identity()
        read_fd, write_fd = os.pipe()
        process = subprocess.Popen(
            [sys.executable, "-m", "tests.native_job_probe", "tree", "unused", "시험 워커",
             json.dumps(parent), str(write_fd), "2"], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, pass_fds=(write_fd,))
        os.close(write_fd)
        from services.process_runtime import _wait_ready
        if not _wait_ready(process, read_fd, 2):
            return 75
        root = process_identity(process.pid)
        assert process.stdin is not None
        process.stdin.write(b"GO\n")
        process.stdin.flush()
        process.stdin.close()
        known = [root]
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            known, complete = discover_tree(root, known)
            if complete and len(known) >= 3:
                Path(os.environ["KAVAD_PROBE_IDENTITY_FILE"]).write_text(json.dumps({
                    "supervisor": parent, "runner": root, "tracked_descendants": known}), encoding="utf-8")
                native_wait()
            time.sleep(0.02)
        process.kill()
        process.wait()
        return 75
    if mode in ("leaf", "grandchild"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        record_pid()
        if mode == "leaf":
            subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "grandchild"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        native_wait()
    _, _, _, parent_json, ready_fd, timeout = sys.argv[1:]
    if not bootstrap(json.loads(parent_json), int(ready_fd), float(timeout)):
        return 75
    record_pid()
    if mode == "short":
        return 0
    if mode == "sigkill":
        os.kill(os.getpid(), getattr(signal, "SIGKILL", 9))
    if mode == "tree":
        subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "leaf"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        native_wait()
    if mode == "late-tree":
        leader = subprocess.Popen([sys.executable, "-m", "tests.native_job_probe", "late-leader"],
                                  start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # 종료한 리더를 회수하여 /proc의 좀비가 세션 신원의 근거로 남지 않게 한다.
        threading.Thread(target=leader.wait, daemon=True).start()
        native_wait()
    if mode == "memory":
        allocation = mmap.mmap(-1, 128 * 1024 * 1024)
        for offset in range(0, len(allocation), 4096):
            allocation[offset] = 1
        native_wait()
    if mode == "cpu":
        import hashlib
        while True:
            hashlib.pbkdf2_hmac("sha256", "공개 검증".encode(), "검증".encode(), 2000000)
    if mode == "wait":
        native_wait()
    time.sleep(0.01)
    return 64


if __name__ == "__main__":
    raise SystemExit(main())
