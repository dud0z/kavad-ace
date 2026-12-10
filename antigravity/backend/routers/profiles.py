import json
import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from adapters.ncbi_adapter import build_query
from auth import require_admin
from config import BACKEND_DIR, STANDARD_HOST_CATEGORIES
from database import get_db
from models import PathogenProfile, Project
from schemas import PathogenProfileAdminResponse, PathogenProfileCreate, PathogenProfileResponse, PathogenProfileUpdate
from services.runs import version_tuple

logger = logging.getLogger("kavad.profiles")
router = APIRouter(prefix="", tags=["Pathogen Profiles"])

SEED_FILE = BACKEND_DIR / "seed" / "default_profiles.json"
CUSTOM_PROFILE_CODE = "CUSTOM"
CUSTOM_PROFILE_NAME = "프로파일 없음 (자유 설정)"


def ensure_custom_profile(db: Session) -> PathogenProfile:
    """예약 프로파일은 공유하지만 사용자별 설정은 각 Run에 저장한다."""
    profile = db.query(PathogenProfile).filter_by(code=CUSTOM_PROFILE_CODE).with_for_update().first()
    if profile is None:
        try:
            # 동시 최초 생성의 고유키 충돌만 롤백하고 바깥 프로젝트 트랜잭션은 유지한다.
            with db.begin_nested():
                profile = PathogenProfile(name=CUSTOM_PROFILE_NAME, code=CUSTOM_PROFILE_CODE, version="1.0.0",
                                          target_protein="사용자 지정 항원", active=False,
                                          collection_rules_json={}, structure_rules_json={}, host_categories_json={},
                                          cvv_config_json={}, hla_json={}, clustering_json={})
                db.add(profile)
                db.flush()
        except IntegrityError:
            profile = db.query(PathogenProfile).filter_by(code=CUSTOM_PROFILE_CODE).with_for_update().first()
            if profile is None:
                raise HTTPException(409, "자유 설정 프로파일의 예약 이름이 이미 사용 중입니다.") from None
    profile.active = False
    return profile


def _validate_collection_rules(rules: dict) -> None:
    if not rules:
        return
    if not any(isinstance(rules.get(key), str) and rules[key].strip().replace('"', '')
               for key in ("organism", "gene", "protein_name", "query")):
        raise HTTPException(422, "수집 규칙에 organism, gene, protein_name, query 중 하나 이상을 입력해 주세요.")
    try:
        build_query(rules)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _save_profile(db: Session, profile: PathogenProfile) -> PathogenProfile:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 이름 또는 코드의 프로파일이 이미 있습니다.") from None
    db.refresh(profile)
    return profile


def _editable_profile(db: Session, profile_id: int) -> PathogenProfile:
    profile = db.query(PathogenProfile).filter_by(id=profile_id).with_for_update().first()
    if not profile:
        raise HTTPException(404, "프로파일을 찾을 수 없습니다.")
    if profile.code == CUSTOM_PROFILE_CODE:
        raise HTTPException(400, "시스템 예약 프로파일은 수정하거나 삭제할 수 없습니다.")
    return profile


def load_default_profiles() -> list:
    return json.loads(SEED_FILE.read_text(encoding="utf-8"))


LEGACY_CODE_ORDER = ("FLU-HA", "MODEL-SP", "MODEL-GP")


def seed_profiles(db: Session) -> None:
    """코드로 식별하며 새 버전만 갱신한다. 레거시 모델 코드 행은 정식 코드로 치환·제거한다."""
    seeds = load_default_profiles()
    legacy_map = {old: seed["code"] for old, seed in zip(LEGACY_CODE_ORDER, seeds)}
    for old_code, new_code in legacy_map.items():
        legacy = db.query(PathogenProfile).filter_by(code=old_code).first()
        if not legacy:
            continue
        canonical = db.query(PathogenProfile).filter_by(code=new_code).first()
        if canonical and canonical.id != legacy.id:
            for prj in legacy.projects:
                prj.pathogen_profile_id = canonical.id
            db.flush()
            db.delete(legacy)
            db.flush()
        else:
            legacy.code = new_code
            db.flush()

    for seed in seeds:
        target = db.query(PathogenProfile).filter_by(code=seed["code"]).first()
        if target:
            if version_tuple(seed.get("version", "1.0.0")) > version_tuple(target.version):
                logger.info("프로파일 %s 새 버전 갱신", target.code)
                for key, value in seed.items():
                    setattr(target, key, value)
                # 관리자에 의한 비활성화와 이름 변경을 서버 재시작으로 되돌리지 않는다.
        else:
            db.add(PathogenProfile(**seed))
    db.commit()


@router.get("/pathogen-profiles", response_model=List[PathogenProfileResponse])
@router.get("/antigen-profiles", response_model=List[PathogenProfileResponse], include_in_schema=False)
def get_profiles(db: Session = Depends(get_db)):
    return db.query(PathogenProfile).filter(PathogenProfile.active.is_(True),
                                            PathogenProfile.code != CUSTOM_PROFILE_CODE).order_by(PathogenProfile.id).all()


@router.get("/admin/profiles", response_model=List[PathogenProfileAdminResponse], dependencies=[Depends(require_admin)])
def get_admin_profiles(db: Session = Depends(get_db)):
    counts = db.query(Project.pathogen_profile_id.label("profile_id"), func.count(Project.id).label("total")) \
        .group_by(Project.pathogen_profile_id).subquery()
    rows = db.query(PathogenProfile, func.coalesce(counts.c.total, 0)).outerjoin(
        counts, counts.c.profile_id == PathogenProfile.id).filter(PathogenProfile.code != CUSTOM_PROFILE_CODE) \
        .order_by(PathogenProfile.id).all()
    return [PathogenProfileAdminResponse(**PathogenProfileResponse.model_validate(profile).model_dump(),
                                        project_count=count) for profile, count in rows]


@router.post("/pathogen-profiles", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)])
@router.post("/admin/profiles", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)])
@router.post("/antigen-profiles", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)], include_in_schema=False)
def create_profile(payload: PathogenProfileCreate, db: Session = Depends(get_db)):
    if payload.code.upper() == CUSTOM_PROFILE_CODE or payload.name == CUSTOM_PROFILE_NAME:
        raise HTTPException(400, "시스템 예약 코드입니다.")
    existing = db.query(PathogenProfile).filter(PathogenProfile.code == payload.code).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"프로파일 코드 {payload.code}가 이미 있습니다.")
    _validate_collection_rules(payload.collection_rules_json)
    profile = PathogenProfile(**payload.model_dump())
    db.add(profile)
    return _save_profile(db, profile)


@router.patch("/pathogen-profiles/{profile_id}", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)])
@router.patch("/admin/profiles/{profile_id}", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)])
@router.patch("/antigen-profiles/{profile_id}", response_model=PathogenProfileResponse, dependencies=[Depends(require_admin)], include_in_schema=False)
def update_profile(profile_id: int, payload: PathogenProfileUpdate, db: Session = Depends(get_db)):
    profile = _editable_profile(db, profile_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("name") == CUSTOM_PROFILE_NAME:
        raise HTTPException(400, "시스템 예약 이름입니다.")
    if "collection_rules_json" in changes:
        _validate_collection_rules(changes["collection_rules_json"])
    content_changed = any(getattr(profile, key) != value for key, value in changes.items() if key not in ("version", "active"))
    requested_version = changes.get("version", profile.version)
    if "version" in changes and version_tuple(requested_version) < version_tuple(profile.version):
        raise HTTPException(422, "프로파일 버전은 이전 버전보다 낮출 수 없습니다.")
    if content_changed and version_tuple(requested_version) == version_tuple(profile.version):
        current = (*version_tuple(profile.version), 0, 0)
        changes["version"] = f"{current[0]}.{current[1]}.{current[2] + 1}"
        if len(changes["version"]) > 20:
            raise HTTPException(422, "자동 증가한 버전이 20자를 넘습니다. 새 버전을 지정해 주세요.")
    for key, value in changes.items():
        setattr(profile, key, value)
    return _save_profile(db, profile)


@router.delete("/pathogen-profiles/{profile_id}", dependencies=[Depends(require_admin)])
@router.delete("/admin/profiles/{profile_id}", dependencies=[Depends(require_admin)])
@router.delete("/antigen-profiles/{profile_id}", dependencies=[Depends(require_admin)], include_in_schema=False)
def delete_profile(profile_id: int, db: Session = Depends(get_db)):
    profile = _editable_profile(db, profile_id)
    count = db.query(Project).filter_by(pathogen_profile_id=profile_id).count()
    if count:
        profile.active = False
        db.commit()
        return {"id": profile_id, "action": "deactivated", "project_count": count, "active": False}
    db.delete(profile)
    db.commit()
    return {"id": profile_id, "action": "deleted", "project_count": 0}


@router.get("/host-categories", response_model=List[str])
def get_host_categories():
    return STANDARD_HOST_CATEGORIES
