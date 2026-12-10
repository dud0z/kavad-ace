"""저장된 결과의 표시·집계 기준. 원본 데이터와 분석 판정은 변경하지 않는다."""
from collections.abc import Iterable

from models import EpitopePrediction

Coordinate = tuple[int, str, str]


def prediction_coordinate(record: EpitopePrediction) -> Coordinate:
    metadata = record.metadata_json or {}
    return (record.residue_number, str(metadata.get("chain") or ""), str(metadata.get("insertion_code") or ""))


def is_placeholder(record: EpitopePrediction) -> bool:
    return bool((record.metadata_json or {}).get("is_placeholder")) or (record.method or "").startswith("PLACEHOLDER")


def prediction_index(records: Iterable[EpitopePrediction]) -> dict[Coordinate, EpitopePrediction]:
    # 같은 좌표의 중복 행은 요약·상세 모두 마지막 등록 행을 표시한다.
    return {prediction_coordinate(row): row for row in sorted(records, key=lambda row: row.id)}


def epitope_counts(records: Iterable[EpitopePrediction]) -> dict[str, int]:
    rows = list(records)
    b = prediction_index(row for row in rows if row.epitope_type == "B_CELL")
    t = prediction_index(row for row in rows if row.epitope_type == "T_CELL")
    b_hits = {key for key, row in b.items() if row.is_epitope and not is_placeholder(row)}
    t_hits = {key for key, row in t.items() if row.is_epitope and not is_placeholder(row)}
    return {
        "bcell_count": len(b_hits), "tcell_count": len(t_hits),
        "both_count": len(b_hits & t_hits), "total": len(b_hits | t_hits),
        "placeholder_count": sum(is_placeholder(row) for row in [*b.values(), *t.values()]),
    }
