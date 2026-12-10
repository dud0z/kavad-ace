"""공개 공지 조회와 관리자 전용 게시·수정·논리 삭제."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth import require_admin
from database import get_db
from models import Notice, utcnow
from schemas_notices import NoticeCreate, NoticePage, NoticeResponse, NoticeUpdate

router = APIRouter(prefix="/notices", tags=["공지사항"])


@router.get("", response_model=NoticePage)
def list_notices(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
                 db: Session = Depends(get_db)):
    query = db.query(Notice).filter(Notice.deleted_at.is_(None))
    return {"total": query.count(), "offset": offset, "limit": limit,
            "items": query.order_by(Notice.pinned.desc(), Notice.published_at.desc(), Notice.id.desc()).offset(offset).limit(limit).all()}


@router.post("", response_model=NoticeResponse, status_code=201)
def create_notice(body: NoticeCreate, actor: dict = Depends(require_admin), db: Session = Depends(get_db)):
    now = utcnow()
    notice = Notice(**body.model_dump(), created_by_user_id=actor["id"], updated_by_user_id=actor["id"],
                    published_at=now, updated_at=now)
    db.add(notice)
    db.commit()
    db.refresh(notice)
    return notice


def _visible_notice(db: Session, notice_id: int) -> Notice:
    notice = db.query(Notice).filter(Notice.id == notice_id, Notice.deleted_at.is_(None)).first()
    if notice is None:
        raise HTTPException(404, "공지를 찾을 수 없습니다.")
    return notice


@router.patch("/{notice_id}", response_model=NoticeResponse)
def update_notice(notice_id: int, body: NoticeUpdate, actor: dict = Depends(require_admin),
                   db: Session = Depends(get_db)):
    notice = _visible_notice(db, notice_id)
    changes = body.model_dump(exclude_unset=True)
    if changes:
        for key, value in changes.items():
            setattr(notice, key, value)
        notice.updated_at, notice.updated_by_user_id = utcnow(), actor["id"]
        db.commit()
        db.refresh(notice)
    return notice


@router.delete("/{notice_id}", status_code=204)
def delete_notice(notice_id: int, actor: dict = Depends(require_admin), db: Session = Depends(get_db)):
    notice = _visible_notice(db, notice_id)
    notice.deleted_at = notice.updated_at = utcnow()
    notice.updated_by_user_id = actor["id"]
    db.commit()
