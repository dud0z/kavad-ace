"""
MHC class I (T-cell) 에피토프 결합 친화도 예측 어댑터 (FR-4-02, S4.2).

- 타깃 서열에서 8~11-mer 펩타이드를 만들고 HLA 대립유전자별 결합도(affinity nM / rank %)를 조회한다.
- mock 모드: `fixtures/mhc/`의 녹화본을 사용한다. 녹화본이 요청을 덮지 못하면
  **결정론적 자리표시자(placeholder)** 를 쓰되 `is_placeholder=True`로 표시해 UI·DB·CSV까지 전달한다.
  (플랫폼 원칙: 도구 결과를 목업으로 몰래 대체하지 않는다 — 대체 시 반드시 드러낸다)
- real 모드: mhcflurry 패키지가 필요하다. 없으면 실패시킨다 (자동 mock 대체 금지).
"""
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import List, Optional, cast

from config import settings
from job_engine import JobError

logger = logging.getLogger("kavad.mhc")


def check_sequence_budget(sequence: str) -> None:
    """큰 정규화 사본을 만들기 전 원문과 대문자화 결과의 예산을 확인한다."""
    if not isinstance(sequence, str):
        raise JobError("INVALID_INPUT", "계산 입력은 문자열이어야 합니다.")
    limit = settings.COMPUTE_MAX_INPUT_CHARS
    if len(sequence) > limit:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "입력이 현재 설치의 계산 입력 예산을 초과합니다.")
    # 일부 유니코드의 대문자화는 길이를 늘리므로 원문 길이만으로 판단하지 않는다.
    if not sequence.isascii() and sum(len(character.upper()) for character in sequence) > limit:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "정규화된 입력이 현재 설치의 계산 입력 예산을 초과합니다.")


def validate_mhc_workload(sequence: str, alleles: List[str], peptide_length: int = 9) -> None:
    """해결된 입력과 조합 수를 결과 객체·목록·로그 생성 전에 검사한다."""
    check_sequence_budget(sequence)
    if not isinstance(peptide_length, int) or isinstance(peptide_length, bool) or peptide_length < 1:
        raise JobError("INVALID_INPUT", "작업의 구간 길이는 양의 정수여야 합니다.")
    if not isinstance(alleles, (list, tuple)):
        raise JobError("INVALID_INPUT", "작업 대상 목록은 문자열 목록이어야 합니다.")
    if len(alleles) > settings.MHC_MAX_ALLELES:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "목록 항목 수가 현재 설치의 작업 예산을 초과합니다.")
    input_characters = len(sequence)
    active_count = 0
    for allele in alleles:
        if not isinstance(allele, str):
            raise JobError("INVALID_INPUT", "작업 대상 목록에는 문자열만 사용할 수 있습니다.")
        input_characters += len(allele)
        if input_characters > settings.COMPUTE_MAX_INPUT_CHARS:
            raise JobError("RESOURCE_BUDGET_EXCEEDED", "입력 합계가 현재 설치의 계산 입력 예산을 초과합니다.")
        active_count += int(any(not character.isspace() for character in allele))
    # 기존 공백 제거·대문자화의 길이를 사본 없이 계산한다.
    clean_length = sum(len(character.upper()) for character in sequence if not character.isspace())
    output_count = max(0, clean_length - peptide_length + 1) * (active_count or 1)
    if output_count > settings.MHC_MAX_BINDINGS:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "예상 결과 조합 수가 현재 설치의 작업 예산을 초과합니다.")


@dataclass
class PeptideBinding:
    pos: int
    length: int
    peptide: str
    allele: str
    affinity_nm: float
    percentile_rank: float
    is_binder: bool
    #: 녹화본이 없어 결정론적 규칙으로 채운 값이면 True (실제 예측값이 아님)
    is_placeholder: bool = False


class MhcPredictor:
    def __init__(self, mode: str = "mock"):
        self.mode = mode

    def predict(
        self,
        sequence: str,
        alleles: List[str],
        peptide_length: int = 9,
        threshold_nm: float = 500.0,
    ) -> List[PeptideBinding]:
        raise NotImplementedError


class MockMhcPredictor(MhcPredictor):
    def __init__(self):
        super().__init__(mode="mock")
        mhc_dir = settings.FIXTURE_DIR / "mhc"
        files = sorted(mhc_dir.glob("*_mhc_predictions.json")) if mhc_dir.exists() else []
        self.fixture_file = files[0] if files else mhc_dir / "default_mhc_predictions.json"

    def predict(
        self,
        sequence: str,
        alleles: List[str],
        peptide_length: int = 9,
        threshold_nm: float = 500.0,
    ) -> List[PeptideBinding]:
        # 서열 정규화 (공백/줄바꿈 제거 및 대문자화)
        validate_mhc_workload(sequence, alleles, peptide_length)
        clean_seq = "".join(sequence.split()).upper()
        if len(clean_seq) < peptide_length:
            return []

        threshold = max(1.0, float(threshold_nm))
        allele_list = [a.strip() for a in alleles if a.strip()] or ["HLA-A*02:01"]

        # 1순위: 녹화된 fixture 응답
        if self.fixture_file.exists():
            try:
                data = json.loads(self.fixture_file.read_text(encoding="utf-8"))
                allele_set = set(allele_list)
                results: List[PeptideBinding] = []
                for d in data:
                    if d["allele"] not in allele_set or d.get("length", 9) != peptide_length:
                        continue
                    # 녹화본의 실제 행 수도 설치 예산 밖으로 확장하지 않는다.
                    if len(results) >= settings.MHC_MAX_BINDINGS:
                        raise JobError("RESOURCE_BUDGET_EXCEEDED", "녹화본 결과 수가 현재 설치의 작업 예산을 초과합니다.")
                    results.append(PeptideBinding(
                        pos=d["pos"],
                        length=d["length"],
                        peptide=d["peptide"],
                        allele=d["allele"],
                        affinity_nm=d["affinity_nm"],
                        percentile_rank=d["percentile_rank"],
                        is_binder=d["affinity_nm"] <= threshold or d.get("percentile_rank", 10.0) < 2.0,
                    ))
                if results:
                    return results
            except JobError:
                # 예산 실패는 녹화본 오류로 삼아 자리표시자 경로로 우회하지 않는다.
                raise
            except Exception as e:
                logger.warning("MHC fixture 로드 실패: %s", e)

        # 2순위: 녹화본이 덮지 못하는 서열·allele 조합 → 결정론적 자리표시자
        # 실제 결합 예측이 아니므로 is_placeholder로 표시해 호출부가 반드시 드러내게 한다.
        logger.warning(
            "MHC fixture가 요청(allele=%s, %d-mer)을 덮지 못해 자리표시자 값을 생성합니다.",
            ",".join(allele_list), peptide_length,
        )
        results = []
        k = peptide_length
        for i in range(len(clean_seq) - k + 1):
            pep = clean_seq[i:i + k]
            for al in allele_list:
                # 재현 가능한 의사난수 (실험적 의미 없음)
                h = int(hashlib.md5(f"{pep}_{al}".encode()).hexdigest()[:6], 16)
                rank = round((h % 10000) / 100.0, 2)
                aff = round(50.0 * (1.05 ** rank), 1)
                results.append(PeptideBinding(
                    pos=i + 1,
                    length=k,
                    peptide=pep,
                    allele=al,
                    affinity_nm=aff,
                    percentile_rank=rank,
                    is_binder=aff <= threshold or rank < 2.0,
                    is_placeholder=True,
                ))
        return results


class RealMhcPredictor(MhcPredictor):
    def __init__(self, predictor_obj=None):
        super().__init__(mode="real")
        self._predictor = predictor_obj

    def _load_predictor(self):
        if self._predictor is not None:
            return self._predictor
        from mhcflurry import Class1PresentationPredictor
        try:
            self._predictor = Class1PresentationPredictor.load()
        except Exception as exc:
            raise RuntimeError(
                f"MHCFlurry 사전 학습 모델을 불러올 수 없습니다 ({exc}). "
                "'mhcflurry-downloads fetch models_class1_presentation' 실행 여부를 확인하세요."
            ) from exc
        return self._predictor

    def predict(
        self,
        sequence: str,
        alleles: List[str],
        peptide_length: int = 9,
        threshold_nm: float = 500.0,
    ) -> List[PeptideBinding]:
        validate_mhc_workload(sequence, alleles, peptide_length)
        clean_seq = "".join(sequence.split()).upper()
        if len(clean_seq) < peptide_length:
            return []
        threshold = max(1.0, float(threshold_nm))
        allele_list = [a.strip() for a in alleles if a.strip()] or ["HLA-A*02:01"]
        k = peptide_length
        standard = set("ACDEFGHIKLMNPQRSTVWY")
        windows = [
            (i + 1, clean_seq[i:i + k])
            for i in range(len(clean_seq) - k + 1)
            if set(clean_seq[i:i + k]) <= standard
        ]
        if not windows:
            return []
        unique_peptides = sorted({pep for _, pep in windows})
        predictor = self._load_predictor()
        results: List[PeptideBinding] = []
        for al in allele_list:
            df = predictor.predict(peptides=unique_peptides, alleles=[al], verbose=0)
            by_peptide = {}
            for row in df.itertuples(index=False):
                pep = str(getattr(row, "peptide"))
                aff = float(getattr(row, "affinity"))
                rank_val = getattr(row, "presentation_percentile", None)
                if rank_val is None:
                    rank_val = getattr(row, "affinity_percentile", 50.0)
                rank = float(cast(float, rank_val))
                by_peptide[pep] = (round(aff, 2), round(rank, 3))
            for pos, pep in windows:
                if pep not in by_peptide:
                    continue
                aff, rank = by_peptide[pep]
                results.append(
                    PeptideBinding(
                        pos=pos,
                        length=k,
                        peptide=pep,
                        allele=al,
                        affinity_nm=aff,
                        percentile_rank=rank,
                        is_binder=aff <= threshold or rank < 2.0,
                        is_placeholder=False,
                    )
                )
        return results


def get_mhc_predictor(mode: Optional[str] = None) -> MhcPredictor:
    """실행 모드에 맞는 예측기를 돌려준다.

    real 모드는 mhcflurry 연동이 필요하다. 미설치 시 **mock으로 대체하지 않고 실패시킨다**.
    """
    chosen_mode = mode or settings.ADAPTER_MODE
    if chosen_mode == "real":
        try:
            import mhcflurry  # noqa: F401
        except ImportError:
            raise RuntimeError(
                "서버에 T-cell 에피토프 예측 패키지(mhcflurry)가 설치되어 있지 않습니다. "
                "시스템 관리자에게 실행 환경 구성을 문의하세요."
            )
        return RealMhcPredictor()
    return MockMhcPredictor()
