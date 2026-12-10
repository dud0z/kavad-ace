"""
DiscoTope-3.0 (B-cell 구조 기반 에피토프) 예측 어댑터 (FR-4-01, S4.1).

- 대상 3D 구조(ColabFold 예측 구조 또는 RCSB 대표구조) PDB 파일에서
  역접힘(ESM-IF1) 임베딩과 XGBoost 앙상블 기반 B-cell 에피토프 점수를 산출한다.
- mock 모드: `fixtures/discotope/`의 녹화본 CSV가 입력 구조 좌표와 일치하면 우선 사용하고,
  일치하지 않으면 입력 구조의 CA 좌표를 기준으로 결정론적 자리표시자(placeholder) CSV를 생성하되
  `is_placeholder=True`로 표시한다.
- real 모드: 내장 DiscoTope-3.0 실행 환경(`/opt/discotope3-venv`, `/opt/discotope3`)을 호출한다.
  실행 환경이 없으면 자동 mock 대체 없이 실패시키고 예비용 CSV 가져오기 경로를 안내한다.
"""
import csv
import hashlib
import io
import logging
import math
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from adapters.discotope_parser import parse_discotope_csv
from adapters.md_simulator import _read_ca_residues
from config import settings
from job_engine import JobError

logger = logging.getLogger("kavad.discotope")

DEFAULT_DISCOTOPE_PYTHON = "/opt/discotope3-venv/bin/python"
DEFAULT_DISCOTOPE_REPO = "/opt/discotope3"


def validate_discotope_threshold(threshold: float) -> float:
    """DiscoTope 에피토프 판정 임계값의 유한성·범위를 검증한다."""
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise JobError("INVALID_INPUT", "B-cell 에피토프 판정 임계값은 유한한 숫자여야 합니다.")
    value = float(threshold)
    if not -10.0 <= value <= 10.0:
        raise JobError("INVALID_INPUT", "B-cell 에피토프 판정 임계값은 -10.0 이상 10.0 이하여야 합니다.")
    return value


@dataclass
class BCellPredictionResult:
    csv_path: Path
    records: List[Dict[str, Any]]
    summary: Dict[str, Any]
    mode: str = "mock"
    is_placeholder: bool = False


class DiscoTopePredictor:
    def __init__(self, mode: str = "mock"):
        self.mode = mode

    def predict(
        self,
        pdb_path: Path,
        struc_type: str,
        out_dir: Path,
        threshold: float = 0.90,
        log_callback: Optional[Any] = None,
    ) -> BCellPredictionResult:
        raise NotImplementedError


class MockDiscoTopePredictor(DiscoTopePredictor):
    def __init__(self):
        super().__init__(mode="mock")
        self.fixture_dir = settings.FIXTURE_DIR / "discotope"

    def predict(
        self,
        pdb_path: Path,
        struc_type: str,
        out_dir: Path,
        threshold: float = 0.90,
        log_callback: Optional[Any] = None,
    ) -> BCellPredictionResult:
        clean_threshold = validate_discotope_threshold(threshold)
        if struc_type not in ("alphafold", "solved"):
            raise JobError("INVALID_INPUT", "구조 유형은 'alphafold' 또는 'solved'여야 합니다.")
        out_dir.mkdir(parents=True, exist_ok=True)
        dest_csv = out_dir / "discotope3_predictions.csv"

        residues = _read_ca_residues(pdb_path)
        if not residues:
            raise JobError("BCELL_INPUT_INVALID", "입력 PDB에서 단백질 CA 잔기를 찾을 수 없습니다.")
        pdb_coords = {
            (str(r["chain"]), int(r["residue_number"]), str(r.get("insertion_code") or ""))
            for r in residues
        }

        # 1순위: 입력 PDB 좌표와 호환되는 녹화 fixture CSV 탐색
        if self.fixture_dir.exists():
            for csv_file in sorted(self.fixture_dir.glob("*_discotope3.csv")):
                try:
                    raw_bytes = csv_file.read_bytes()
                    records, summary = parse_discotope_csv(
                        raw_bytes, filename=csv_file.name, threshold=clean_threshold
                    )
                    rec_coords = {
                        (str(r["chain"]), int(r["residue_number"]), str(r.get("insertion_code") or ""))
                        for r in records
                    }
                    if rec_coords and rec_coords <= pdb_coords:
                        shutil.copyfile(csv_file, dest_csv)
                        if log_callback:
                            log_callback(
                                f"DiscoTope-3.0 fixture 적용 완료 ({csv_file.name}, 잔기 {len(records)}개)"
                            )
                        return BCellPredictionResult(
                            csv_path=dest_csv,
                            records=records,
                            summary=summary,
                            mode="mock",
                            is_placeholder=False,
                        )
                except Exception as exc:
                    logger.warning("DiscoTope fixture 확인 실패 (%s): %s", csv_file.name, exc)

        # 2순위: 입력 구조 좌표를 보존하는 결정론적 자리표시자 CSV 생성
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow([
            "pdb", "chain", "res_id", "insertion_code", "residue",
            "DiscoTope-3.0_score", "rsa", "pLDDTs", "length", "alphafold_struc_flag",
        ])
        af_flag = 1 if struc_type == "alphafold" else 0
        total_len = len(residues)
        for r in residues:
            chain = str(r["chain"] or "A")
            res_num = int(r["residue_number"])
            ins_code = str(r.get("insertion_code") or "")
            aa = str(r.get("residue") or "X")[:1].upper()
            digest = int(hashlib.md5(f"{chain}:{res_num}:{ins_code}:{aa}".encode()).hexdigest()[:6], 16)
            score = round((digest % 1200) / 1000.0, 5)
            rsa = round(((digest >> 4) % 950) / 1000.0, 5)
            plddt = round(float(r.get("bfactor", 100.0 if af_flag == 0 else 85.0)), 2)
            writer.writerow([
                f"input_{chain}", chain, res_num, ins_code, aa,
                f"{score:.5f}", f"{rsa:.5f}", plddt, total_len, af_flag,
            ])

        csv_bytes = buf.getvalue().encode("utf-8")
        dest_csv.write_bytes(csv_bytes)
        records, summary = parse_discotope_csv(
            csv_bytes, filename=dest_csv.name, threshold=clean_threshold
        )
        if log_callback:
            log_callback(
                f"경고: 입력 구조에 대응하는 DiscoTope fixture가 없어 결정론적 자리표시자 결과를 생성했습니다 (잔기 {len(records)}개)."
            )
        return BCellPredictionResult(
            csv_path=dest_csv,
            records=records,
            summary=summary,
            mode="mock",
            is_placeholder=True,
        )


def _merge_discotope_csvs(csv_files: List[Path], dest_csv: Path) -> bytes:
    """체인별로 생성된 `*_discotope3.csv` 파일들을 단일 CSV로 병합한다.

    고정 `epitope` 열을 제거하여 내장 예측과 예비 CSV 재업로드 모두에서
    사용자가 지정한 임계값(`score >= threshold`)이 일관되게 적용되도록 한다.
    """
    header: Optional[List[str]] = None
    drop_idx: Optional[int] = None
    rows: List[List[str]] = []
    for path in csv_files:
        text = path.read_text(encoding="utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        file_header = next(reader, None)
        if not file_header:
            continue
        clean_cols = [col.strip() for col in file_header]
        file_drop = next((i for i, c in enumerate(clean_cols) if c.lower() == "epitope"), None)
        if header is None:
            drop_idx = file_drop
            header = [c for i, c in enumerate(clean_cols) if i != drop_idx]
        for row in reader:
            if any(cell.strip() for cell in row):
                rows.append([cell for i, cell in enumerate(row) if i != file_drop])
    if not header or not rows:
        raise RuntimeError("DiscoTope-3.0 산출 CSV에서 유효한 잔기 행을 찾을 수 없습니다.")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    data = buf.getvalue().encode("utf-8")
    dest_csv.write_bytes(data)
    return data


class RealDiscoTopePredictor(DiscoTopePredictor):
    def __init__(
        self,
        python_bin: Optional[str] = None,
        repo_dir: Optional[Path] = None,
        cpu_only: Optional[bool] = None,
    ):
        super().__init__(mode="real")
        self.python_bin = python_bin or os.getenv("DISCOTOPE_PYTHON", DEFAULT_DISCOTOPE_PYTHON)
        raw_repo_dir: str | Path = (
            repo_dir if repo_dir is not None else os.getenv("DISCOTOPE_REPO_DIR", DEFAULT_DISCOTOPE_REPO)
        )
        self.repo_dir = Path(raw_repo_dir)
        self.main_script = self.repo_dir / "discotope3" / "main.py"
        self.models_dir = self.repo_dir / "models"
        if cpu_only is None:
            self.cpu_only = os.getenv("DISCOTOPE_CPU_ONLY", "1").strip() not in ("0", "false", "False")
        else:
            self.cpu_only = cpu_only

    def predict(
        self,
        pdb_path: Path,
        struc_type: str,
        out_dir: Path,
        threshold: float = 0.90,
        log_callback: Optional[Any] = None,
    ) -> BCellPredictionResult:
        clean_threshold = validate_discotope_threshold(threshold)
        if struc_type not in ("alphafold", "solved"):
            raise JobError("INVALID_INPUT", "구조 유형은 'alphafold' 또는 'solved'여야 합니다.")

        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir = out_dir / "discotope_work"
        raw_out_dir = work_dir / "output"
        work_dir.mkdir(parents=True, exist_ok=True)
        input_pdb = work_dir / "input_structure.pdb"
        shutil.copyfile(pdb_path, input_pdb)

        cmd = [
            str(self.python_bin),
            str(self.main_script),
            "--pdb_or_zip_file",
            str(input_pdb),
            "--struc_type",
            struc_type,
            "--out_dir",
            str(raw_out_dir),
            "--models_dir",
            str(self.models_dir),
            "--calibrated_score_epi_threshold",
            str(clean_threshold),
        ]
        if self.cpu_only:
            cmd.append("--cpu_only")

        if log_callback:
            log_callback(
                f"DiscoTope-3.0 실행 시작 (구조 유형: {struc_type}, 임계값: {clean_threshold:.2f})"
            )

        opt_cache = Path(os.getenv("TORCH_HOME", "/opt/torch_cache"))
        storage_cache = settings.STORAGE_DIR / "cache" / "torch"
        if (opt_cache / "hub" / "checkpoints" / "esm_if1_gvp4_t16_142M_UR50.pt").is_file():
            torch_home = opt_cache
        else:
            storage_cache.mkdir(parents=True, exist_ok=True)
            torch_home = storage_cache

        env = {
            **os.environ,
            "TORCH_HOME": str(torch_home),
            "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1",
            "PYTHONUNBUFFERED": "1",
        }

        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
                timeout=1800,
            )
            csv_files = sorted(raw_out_dir.glob("**/*_discotope3.csv"))
            if proc.returncode != 0 or not csv_files:
                output_tail = (proc.stdout or "").strip()[-1200:]
                if log_callback and output_tail:
                    log_callback(f"DiscoTope-3.0 실행 오류 로그:\n{output_tail}")
                raise RuntimeError(
                    f"DiscoTope-3.0 실행이 완료되지 않았습니다 (종료 코드 {proc.returncode}). "
                    f"{output_tail[:400] if output_tail else '산출 CSV가 생성되지 않았습니다.'}"
                )

            dest_csv = out_dir / "discotope3_predictions.csv"
            merged_bytes = _merge_discotope_csvs(csv_files, dest_csv)
            records, summary = parse_discotope_csv(
                merged_bytes, filename=dest_csv.name, threshold=clean_threshold
            )
            if log_callback:
                log_callback(
                    f"DiscoTope-3.0 예측 완료: 총 {summary['total_residues']}개 잔기 중 "
                    f"에피토프 양성 {summary['predicted_epitopes']}개 검출"
                )
            return BCellPredictionResult(
                csv_path=dest_csv,
                records=records,
                summary=summary,
                mode="real",
                is_placeholder=False,
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)


def is_discotope_available() -> bool:
    """현재 서버에 내장 DiscoTope-3.0 실행 환경과 모델이 준비되어 있는지 확인한다."""
    python_bin = os.getenv("DISCOTOPE_PYTHON", DEFAULT_DISCOTOPE_PYTHON)
    repo_dir = Path(os.getenv("DISCOTOPE_REPO_DIR", DEFAULT_DISCOTOPE_REPO))
    has_python = bool(shutil.which(python_bin) or Path(python_bin).is_file())
    has_script = (repo_dir / "discotope3" / "main.py").is_file()
    has_models = (repo_dir / "models" / "XGB_1_of_100.json").is_file()
    return has_python and has_script and has_models


def get_discotope_predictor(mode: Optional[str] = None) -> DiscoTopePredictor:
    """실행 모드에 맞는 DiscoTope-3.0 예측기를 반환한다.

    real 모드에서 실행 환경이 준비되지 않았으면 mock으로 대체하지 않고 실패시킨다.
    """
    chosen_mode = mode or settings.ADAPTER_MODE
    if chosen_mode == "real":
        if not is_discotope_available():
            raise RuntimeError(
                "서버에 B-cell 에피토프 예측 엔진(DiscoTope-3.0)이 설치되어 있지 않습니다. "
                "예비용 '출력 CSV 파일' 가져오기 기능으로 외부 결과를 등록하거나 시스템 관리자에게 실행 환경 구성을 문의하세요."
            )
        return RealDiscoTopePredictor()
    return MockDiscoTopePredictor()
