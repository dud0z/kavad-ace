"""관리자 검색 기간은 시간대가 명시된 시각을 받아 UTC 반개구간으로 비교한다."""
from datetime import datetime, timezone
from fastapi import HTTPException


def utc_range(since: datetime | None, until: datetime | None):
    def convert(value):
        if value is None:
            return None
        if value.tzinfo is None:
            raise HTTPException(422, "검색 시각에 시간대가 필요합니다.")
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    start, end = convert(since), convert(until)
    if start and end and start >= end:
        raise HTTPException(422, "종료 시각은 시작 시각보다 뒤여야 합니다.")
    return start, end
