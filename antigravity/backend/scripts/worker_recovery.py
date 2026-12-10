"""Docker exec로만 사용하는 운영 회복 CLI. 공개 HTTP 경로를 제공하지 않는다."""
import argparse
import json
import sys
from typing import BinaryIO

from services.worker_recovery import RecoveryRefused, apply_proof, describe

MAX_INPUT = 64 * 1024


def read_proof(stream: BinaryIO) -> dict:
    raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise RecoveryRefused("종료 근거는 64KiB 이하여야 합니다.")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RecoveryRefused("종료 근거는 JSON 객체여야 합니다.") from exc
    if not isinstance(value, dict):
        raise RecoveryRefused("종료 근거는 JSON 객체여야 합니다.")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="호스트 운영 권한으로 확인한 미확인 실행의 회복")
    actions = parser.add_subparsers(dest="action", required=True)
    query = actions.add_parser("describe")
    query.add_argument("--job-id", required=True)
    actions.add_parser("apply")
    args = parser.parse_args(argv)
    try:
        result = describe(args.job_id) if args.action == "describe" else apply_proof(read_proof(sys.stdin.buffer))
        print(json.dumps({"status": "OK", "execution": result}, ensure_ascii=False))
        return 0
    except RecoveryRefused as exc:
        print(json.dumps({"status": "REFUSED", "detail": str(exc)}, ensure_ascii=False))
        return 2
    except Exception:
        # 접속 주소·자격 증명·내부 SQL 예외를 출력하지 않는다.
        print(json.dumps({"status": "ERROR", "detail": "회복 CLI 처리에 실패했습니다. DB와 감사 저장 상태를 확인하세요."}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
