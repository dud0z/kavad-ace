"""
ColabFold 구조 예측 어댑터 (FR-3-01, S0.6, S3.1).

- LocalColabFold (colabfold_batch) subprocess 호출 또는 Mock fixture 반환
- pLDDT: PDB B-factor 컬럼 및 scores JSON에서 파싱 (3D 색상 매핑 + 2D 차트 연동)
- SEC-06: 파라미터 화이트리스트 검증 및 셸 인터폴레이션 방지
- WBS S0.6: --zip 과 .done.txt 완료 판정 상호 배타성 반영 (.done.txt 완료 마커 사용)
"""
import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, cast

from config import settings

logger = logging.getLogger("kavad.predictor")


@dataclass
class PredictionResult:
    pdb_path: Path
    scores_path: Path
    mean_plddt: float
    plddt_list: List[float]
    ptm: float
    max_pae: float
    mode: str = "mock"


class StructurePredictor:
    def __init__(self, mode: str = "mock"):
        self.mode = mode

    def predict(
        self,
        sequence: str,
        job_name: str,
        out_dir: Path,
        num_models: int = 3,
        num_recycles: int = 3,
        log_callback: Optional[Any] = None,
    ) -> PredictionResult:
        raise NotImplementedError


class MockStructurePredictor(StructurePredictor):
    def __init__(self):
        super().__init__(mode="mock")
        colabfold_root = settings.FIXTURE_DIR / "colabfold"
        subdirs = sorted(d for d in colabfold_root.iterdir() if d.is_dir()) if colabfold_root.exists() else []
        self.fixture_dir = subdirs[0] if subdirs else colabfold_root / "DEFAULT"

    def predict(
        self,
        sequence: str,
        job_name: str,
        out_dir: Path,
        num_models: int = 3,
        num_recycles: int = 3,
        log_callback: Optional[Any] = None,
    ) -> PredictionResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        pdbs = sorted(self.fixture_dir.glob("*_predicted_rank_001.pdb")) or sorted(self.fixture_dir.glob("*.pdb"))
        scores = sorted(self.fixture_dir.glob("*_scores.json")) or sorted(self.fixture_dir.glob("*.json"))
        fixture_pdb = pdbs[0] if pdbs else self.fixture_dir / "missing.pdb"
        fixture_scores = scores[0] if scores else self.fixture_dir / "missing.json"

        if not fixture_pdb.exists() or not fixture_scores.exists():
            raise FileNotFoundError(f"Mock ColabFold fixture missing at {self.fixture_dir}")

        dest_pdb = out_dir / f"{job_name}_predicted.pdb"
        dest_scores = out_dir / f"{job_name}_scores.json"

        shutil.copy(fixture_pdb, dest_pdb)
        shutil.copy(fixture_scores, dest_scores)

        scores_data = json.loads(dest_scores.read_text(encoding="utf-8"))
        plddt_list = scores_data.get("plddt", [])
        mean_plddt = scores_data.get("mean_plddt", round(sum(plddt_list) / max(len(plddt_list), 1), 2))

        if log_callback:
            log_callback(f"[MOCK] ColabFold 예측 완료 (평균 pLDDT: {mean_plddt}, 잔기 수: {len(plddt_list)})")

        return PredictionResult(
            pdb_path=dest_pdb,
            scores_path=dest_scores,
            mean_plddt=mean_plddt,
            plddt_list=plddt_list,
            ptm=scores_data.get("ptm", 0.85),
            max_pae=scores_data.get("max_pae", 12.0),
            mode="mock",
        )


class RealStructurePredictor(StructurePredictor):
    def __init__(self, colabfold_bin: Optional[str] = None):
        super().__init__(mode="real")
        self.colabfold_bin = colabfold_bin or os.getenv("COLABFOLD_PATH", "colabfold_batch")

    def predict(
        self,
        sequence: str,
        job_name: str,
        out_dir: Path,
        num_models: int = 3,
        num_recycles: int = 3,
        log_callback: Optional[Any] = None,
    ) -> PredictionResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        input_fasta = out_dir / f"{job_name}.fasta"
        input_fasta.write_text(f">{job_name}\n{sequence}\n", encoding="utf-8")

        # SEC-06 & S0.6: 안전한 인자 리스트 사용 (셸 인터폴레이션 금지, --zip 미사용으로 .done.txt 대기)
        cmd = [
            cast(str, self.colabfold_bin),
            str(input_fasta),
            str(out_dir),
            f"--num-models={max(1, min(5, num_models))}",
            f"--num-recycle={max(1, min(6, num_recycles))}",
        ]

        if log_callback:
            log_callback(f"ColabFold 실행 시작: {' '.join(cmd)}")

        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=3600,
        )

        if proc.returncode != 0:
            if log_callback:
                log_callback(f"ColabFold 실행 실패 (코드 {proc.returncode}):\n{proc.stdout[:1000]}")
            raise RuntimeError(f"ColabFold failed with exit code {proc.returncode}")

        # 회수: rank_001 pdb 및 scores json 탐색
        pdbs = sorted(out_dir.glob("*_rank_001_*.pdb")) or sorted(out_dir.glob("*.pdb"))
        scores_files = sorted(out_dir.glob("*_scores_rank_001_*.json")) or sorted(out_dir.glob("*_scores*.json"))

        if not pdbs or not scores_files:
            raise FileNotFoundError("ColabFold 산출물(PDB 또는 scores JSON)을 찾을 수 없습니다.")

        best_pdb = pdbs[0]
        best_scores = scores_files[0]
        scores_data = json.loads(best_scores.read_text(encoding="utf-8"))
        plddt_list = scores_data.get("plddt", [])
        mean_plddt = scores_data.get("mean_plddt", round(sum(plddt_list) / max(len(plddt_list), 1), 2))

        return PredictionResult(
            pdb_path=best_pdb,
            scores_path=best_scores,
            mean_plddt=mean_plddt,
            plddt_list=plddt_list,
            ptm=scores_data.get("ptm", 0.0),
            max_pae=scores_data.get("max_pae", 0.0),
            mode="real",
        )


def get_structure_predictor(mode: Optional[str] = None) -> StructurePredictor:
    """실행 모드에 맞는 예측기를 돌려준다.

    real 모드에서 ColabFold 실행기를 찾지 못하면 **mock으로 대체하지 않고 실패시킨다**
    (플랫폼 원칙: 도구 실패를 목업 데이터로 몰래 대체하지 않는다).
    """
    chosen_mode = mode or settings.ADAPTER_MODE
    if chosen_mode == "real":
        bin_path = os.getenv("COLABFOLD_PATH", "colabfold_batch")
        resolved = shutil.which(bin_path)
        if not resolved:
            raise RuntimeError(
                f"서버에 ColabFold 실행 환경('{bin_path}')이 구성되어 있지 않습니다. "
                "'Colab 입력·결과 파일 교환' 기능으로 결과를 가져오거나 시스템 관리자에게 문의하세요."
            )
        return RealStructurePredictor(bin_path)
    return MockStructurePredictor()
