"""접속 기록 보관 기한 정리. 별도 유지관리 계정으로 실행하며 기본은 건수 확인이다."""
import argparse
from datetime import timedelta

from sqlalchemy import create_engine, text

from config import settings
from models import utcnow


def main() -> None:
    parser = argparse.ArgumentParser(description="접속 기록 보관 기한 정리")
    parser.add_argument("--apply", action="store_true", help="보관 기한이 지난 접속 기록을 삭제")
    args = parser.parse_args()
    engine = create_engine(settings.DATABASE_URL, hide_parameters=True)
    try:
        with engine.begin() as conn:
            cutoff = utcnow() - timedelta(days=settings.ACCESS_RETENTION_DAYS)
            if args.apply:
                if conn.scalar(text("SELECT current_user")) == "kavad_runtime":
                    raise ValueError("기록 정리에는 실행 계정과 분리된 유지관리 계정이 필요합니다.")
                count = conn.execute(text("DELETE FROM access_event WHERE created_at < :cutoff"), {"cutoff": cutoff}).rowcount
            else:
                count = conn.scalar(text("SELECT count(*) FROM access_event WHERE created_at < :cutoff"), {"cutoff": cutoff})
            print(f"보관 기한 {settings.ACCESS_RETENTION_DAYS}일 · {'삭제' if args.apply else '삭제 대상'} {count}건")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
