"""초기 관리자 생성: python -m scripts.manage_users create-admin <계정 이름>."""
import argparse
import getpass
import os
import re

from auth import hash_password
from database import SessionLocal, ensure_schema
from models import AppUser, AuditEvent


def main() -> None:
    parser = argparse.ArgumentParser(description="로컬 관리자 계정을 생성합니다.")
    parser.add_argument("action", choices=["create-admin"])
    parser.add_argument("username", help="영문·숫자·밑줄·점·하이픈, 1~64자")
    args = parser.parse_args()
    username = args.username.lower()
    if not re.fullmatch(r"[a-z0-9_.-]{1,64}", username):
        parser.error("계정 이름 형식이 올바르지 않습니다.")
    password = os.environ.get("KAVAD_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass("관리자 비밀번호 (12~128자): ")
        if password != getpass.getpass("비밀번호 확인: "):
            parser.error("비밀번호가 일치하지 않습니다.")
    try:
        encoded = hash_password(password)
    except ValueError as exc:
        parser.error(str(exc))
    ensure_schema()
    with SessionLocal() as db:
        if db.query(AppUser).filter_by(username=username).first():
            parser.error("이미 존재하는 계정입니다. 기존 계정은 변경하지 않았습니다.")
        user = AppUser(username=username, password_hash=encoded, role="admin")
        db.add(user)
        db.flush()
        db.add(AuditEvent(user_id=user.id, username=username, method="CLI", route="create-admin",
                          target_json={"user_id": user.id}, status_code=201, request_id="local-cli"))
        db.commit()
    print(f"관리자 계정을 생성했습니다: {username}")


if __name__ == "__main__":
    main()
