"""서버 운영 권한의 CLI로 새 RAM 등급과 선택적 기본값을 추가한다."""
import argparse
import json

from sqlalchemy.exc import SQLAlchemyError

from database import SessionLocal
from services.resource_policy import add_ram_grade


def main() -> int:
    parser = argparse.ArgumentParser(description="기존 작업 예약을 유지하며 새 RAM 등급을 추가합니다.")
    parser.add_argument("--name", required=True, help="새 등급 이름")
    parser.add_argument("--ram-mb", required=True, type=int, help="요청 RAM(MiB)")
    parser.add_argument("--expected-version", required=True, type=int, help="관리자 화면의 현재 정책 버전")
    parser.add_argument("--make-default", action="store_true", help="앞으로 제출하는 작업의 기본 등급으로 사용")
    args = parser.parse_args()
    try:
        with SessionLocal() as db:
            result = add_ram_grade(db, args.name, args.ram_mb, args.expected_version, make_default=args.make_default)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except SQLAlchemyError:
        parser.exit(1, "자원 정책 저장 결과를 확인하지 못했습니다. 최신 버전·연결·잠금·감사 저장 권한을 확인하세요.\n")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
