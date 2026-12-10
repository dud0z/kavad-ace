"""본문을 임시 multipart 파일로 복제하지 않는 재개 가능한 업로드 API."""
import asyncio
import errno
import os
from contextlib import suppress
from typing import BinaryIO

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from config import settings
from database import get_db
from job_engine import job_engine
from models import UploadFile
from schemas import UploadSessionCreate, UploadSessionResponse
from services import upload_sessions as sessions
from services import upload_jobs  # noqa: F401
from services.runs import get_run_or_404

router = APIRouter(tags=["파일 전송 세션"])


def _get(db: Session, run_id: int, upload_id: int) -> UploadFile:
    upload = db.query(UploadFile).filter_by(id=upload_id, run_id=run_id, type="GISAID").first()
    if upload is None or not sessions.transfer(upload):
        raise HTTPException(404, "업로드 전송 세션을 찾을 수 없습니다.")
    return upload


@router.post("/runs/{run_id}/upload-sessions", response_model=UploadSessionResponse)
def create_upload_session(run_id: int, payload: UploadSessionCreate, db: Session = Depends(get_db)):
    upload = sessions.create_session(db, run_id, payload)
    return sessions.session_response(db, upload)


@router.get("/runs/{run_id}/upload-sessions", response_model=list[UploadSessionResponse])
def list_upload_sessions(run_id: int, db: Session = Depends(get_db)):
    get_run_or_404(db, run_id)
    uploads = db.query(UploadFile).filter(UploadFile.run_id == run_id, UploadFile.type == "GISAID",
        UploadFile.validation_report_json["transfer"]["state"].as_string().is_not(None)) \
        .order_by(UploadFile.id.desc()).limit(100).all()
    return [sessions.session_response(db, upload) for upload in uploads]


@router.get("/runs/{run_id}/upload-sessions/{upload_id}", response_model=UploadSessionResponse)
def get_upload_session(run_id: int, upload_id: int, db: Session = Depends(get_db)):
    return sessions.session_response(db, _get(db, run_id, upload_id))


def _open_prefix(upload: UploadFile, received: int) -> BinaryIO:
    path = sessions.stage_path(upload)
    if not path.exists() and received:
        raise HTTPException(409, "저장된 전송 조각이 없습니다. 이 세션을 폐기하고 다시 전송하세요.")
    target = path.open("r+b" if path.exists() else "w+b")
    try:
        actual = target.seek(0, os.SEEK_END)
        if actual < received:
            raise HTTPException(409, "확인된 전송 길이와 원본이 다릅니다. 세션을 폐기하고 다시 전송하세요.")
        # 저장 후 DB 확정 전에 중단된 꼬리는 확인된 오프셋까지만 보존한다.
        target.truncate(received)
        target.seek(received)
        return target
    except BaseException:
        target.close()
        raise


def _begin_chunk(db: Session, run_id: int, upload_id: int, offset: int):
    upload = sessions.lock_upload(db, run_id, upload_id)
    info = sessions.check_receiving(upload)
    if offset != info["received_bytes"]:
        raise HTTPException(409, {"message": "서버의 확인된 위치에서 다시 전송하세요.", "received_bytes": info["received_bytes"]})
    return upload, info, _open_prefix(upload, offset)


@router.put("/runs/{run_id}/upload-sessions/{upload_id}/chunk", response_model=UploadSessionResponse)
async def upload_chunk(run_id: int, upload_id: int, request: Request, offset: int = Query(ge=0),
                       db: Session = Depends(get_db)):
    try:
        upload, info, target = await run_in_threadpool(_begin_chunk, db, run_id, upload_id, offset)
    except OSError as exc:
        raise HTTPException(507, "전송 파일을 준비할 수 없습니다. 저장소 상태를 확인하세요.") from exc
    written, confirmed, commit_started = 0, False, False
    try:
        async with asyncio.timeout(settings.UPLOAD_CHUNK_TIMEOUT_SECONDS):
            async for part in request.stream():
                if written + len(part) > min(info["chunk_bytes"], settings.UPLOAD_CHUNK_BYTES):
                    raise HTTPException(413, "한 번에 전송할 수 있는 청크 크기를 초과했습니다.")
                if offset + written + len(part) > info["expected_bytes"]:
                    raise HTTPException(409, "선언한 파일 크기를 초과한 데이터입니다.")
                if part:
                    # 외부 프로세스의 디스크 사용은 논리 예약만으로 막을 수 없다.
                    free = (await run_in_threadpool(sessions.shutil.disk_usage, settings.UPLOAD_STAGING_DIR)).free
                    if free - len(part) < settings.UPLOAD_MIN_FREE_MB * 1024 ** 2:
                        raise HTTPException(507, "디스크 여유 공간이 부족합니다. 전송 위치는 마지막 확인 지점으로 보존됩니다.")
                    count = await run_in_threadpool(target.write, part)
                    if count != len(part):
                        raise OSError(errno.ENOSPC, "전송 조각 저장 실패")
                    written += count
        if written == 0:
            raise HTTPException(400, "빈 전송 청크입니다.")
        await run_in_threadpool(target.flush)
        await run_in_threadpool(os.fsync, target.fileno())
        sessions.set_transfer(upload, received_bytes=offset + written, expires_at=sessions.expiry(), error=None)
        commit_started = True
        await run_in_threadpool(db.commit)
        confirmed = True
        return await run_in_threadpool(sessions.session_response, db, upload)
    except TimeoutError as exc:
        raise HTTPException(408, "전송 시간이 초과되었습니다. 마지막 확인 위치에서 다시 전송하세요.") from exc
    except OSError as exc:
        raise HTTPException(507 if exc.errno in (errno.ENOSPC, errno.EDQUOT) else 503,
                            "파일 저장에 실패했습니다. 서버의 확인 위치를 조회한 뒤 다시 전송하세요.") from exc
    finally:
        if not confirmed:
            # 커밋 응답이 불명확하면 DB가 이미 확정됐을 수 있으므로 데이터를 보존한다.
            # 다음 행 잠금과 DB 위치 확인 뒤 미확정 꼬리만 회수한다.
            if not commit_started:
                with suppress(OSError):
                    target.seek(offset)
                    target.truncate(offset)
                    target.flush()
                    os.fsync(target.fileno())
            await run_in_threadpool(db.rollback)
        target.close()


@router.post("/runs/{run_id}/upload-sessions/{upload_id}/finish", response_model=UploadSessionResponse)
def finish_upload(run_id: int, upload_id: int, db: Session = Depends(get_db)):
    upload = sessions.lock_upload(db, run_id, upload_id)
    info = sessions.transfer(upload)
    if info.get("state") == "RECEIVING":
        sessions.check_receiving(upload)
        if info["received_bytes"] != info["expected_bytes"]:
            raise HTTPException(409, "아직 전송되지 않은 데이터가 있습니다.")
        with _open_prefix(upload, info["received_bytes"]) as target:
            target.flush()
            os.fsync(target.fileno())
        sessions.set_transfer(upload, state="SEALED", expires_at=sessions.expiry())
    elif info.get("state") != "SEALED":
        raise HTTPException(409, "현재 업로드 상태에서는 검증을 시작할 수 없습니다.")
    job_engine.enqueue(db, run_id, "UPLOAD_VALIDATE", {"upload_id": upload_id})
    db.refresh(upload)
    return sessions.session_response(db, upload)


@router.post("/runs/{run_id}/upload-sessions/{upload_id}/commit", response_model=UploadSessionResponse)
def commit_upload_session(run_id: int, upload_id: int, db: Session = Depends(get_db)):
    upload = sessions.lock_upload(db, run_id, upload_id)
    if sessions.transfer(upload).get("state") == "COMMITTED":
        return sessions.session_response(db, upload)
    job_engine.enqueue(db, run_id, "UPLOAD_COMMIT", {"upload_id": upload_id})
    db.refresh(upload)
    return sessions.session_response(db, upload)
