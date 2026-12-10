"""
BioLib / DTU DiscoTope-3.0 결과 파서 (FR-4-01, S0.5, S4.1).

- 8컬럼 및 11컬럼 CSV 모두 유연하게 처리
- WBS S0.5 파서 함정 반영:
  1. res_id는 1부터 연번이 아니며 원본 PDB 번호 및 gap을 보존한다.
  2. rsa는 1.0을 초과할 수 있다.
  3. calibrated_score/score는 음수일 수 있다.
  4. epitope는 boolean 또는 문자열 ("True"/"False")일 수 있다.
- 기본 임계값: score >= 0.90 (high confidence), >= 0.40 (medium recall)
"""
import csv
import math
from io import StringIO
from typing import Any, Dict, List, Tuple


def parse_discotope_csv(
    content: bytes,
    filename: str = "discotope.csv",
    threshold: float = 0.90,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not content or not content.strip():
        raise ValueError("업로드된 파일이 비어 있습니다.")

    # 인코딩 처리
    text = ""
    for enc in ("utf-8-sig", "utf-8", "cp949", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        raise ValueError("파일 인코딩을 인식할 수 없습니다 (UTF-8 필요).")

    # 빈 줄 제거 후 파싱
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("유효한 데이터 행이 존재하지 않습니다.")

    reader = csv.DictReader(StringIO("\n".join(lines)))
    fields = [f.strip() for f in (reader.fieldnames or [])]
    if not fields:
        raise ValueError("CSV 헤더를 찾을 수 없습니다.")
    if len(set(fields)) != len(fields) or any(not field for field in fields):
        raise ValueError("CSV 헤더에 빈 열 이름 또는 중복 열 이름이 있습니다.")
    reader.fieldnames = fields

    # 유연한 컬럼 매핑 (구분 기호/대소문자 무시)
    def _norm(s: str) -> str:
        return s.lower().replace("-", "").replace("_", "").replace(" ", "").replace(".", "")

    def _find_col(candidates: List[str]) -> str:
        norm_candidates = [_norm(c) for c in candidates]
        for f in fields:
            if _norm(f) in norm_candidates:
                return f
        return ""

    col_res_id = _find_col(["res_id", "residue_id", "residue_number", "pos", "position", "resid"])
    col_res = _find_col(["residue", "aa", "amino_acid", "res"])
    col_score = _find_col(["DiscoTope-3.0_score", "score", "discotope_score", "calibrated_score", "dt_score"])
    col_chain = _find_col(["chain", "chain_id", "auth_asym_id"])
    col_insertion = _find_col(["insertion_code", "ins_code", "pdbx_PDB_ins_code"])
    col_rsa = _find_col(["rsa", "relative_solvent_accessibility", "solvent_accessibility"])
    col_plddt = _find_col(["pLDDTs", "plddt", "plddt_score"])
    col_epitope = _find_col(["epitope", "is_epitope", "pred_epitope"])

    if not col_res_id or not col_res or not col_score:
        raise ValueError(
            f"DiscoTope 필수 컬럼(잔기번호, 잔기, 점수)이 누락되었습니다. 감지된 열: {fields}"
        )

    records = []
    positive_count = 0

    for idx, row in enumerate(reader, start=1):
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{idx + 1}행의 열 수가 헤더와 다릅니다.")
        raw_res_id = row.get(col_res_id, "").strip()
        raw_res = row.get(col_res, "").strip()
        raw_score = row.get(col_score, "").strip()

        if not raw_res_id or not raw_res:
            raise ValueError(f"{idx + 1}행의 잔기번호 또는 잔기 값이 비어 있습니다.")

        try:
            res_id = int(raw_res_id)
        except ValueError:
            raise ValueError(f"{idx + 1}행의 잔기번호가 정수가 아닙니다.")

        try:
            score = float(raw_score)
        except ValueError:
            raise ValueError(f"{idx + 1}행의 점수가 숫자가 아닙니다.")
        if not math.isfinite(score):
            raise ValueError(f"{idx + 1}행의 점수는 유한한 숫자여야 합니다.")

        rsa = None
        if col_rsa and row.get(col_rsa):
            try:
                rsa = float(row[col_rsa])
            except ValueError:
                raise ValueError(f"{idx + 1}행의 RSA가 숫자가 아닙니다.")
            if not math.isfinite(rsa):
                raise ValueError(f"{idx + 1}행의 RSA는 유한한 숫자여야 합니다.")

        plddt = None
        if col_plddt and row.get(col_plddt):
            try:
                plddt = float(row[col_plddt])
            except ValueError:
                raise ValueError(f"{idx + 1}행의 pLDDT가 숫자가 아닙니다.")
            if not math.isfinite(plddt):
                raise ValueError(f"{idx + 1}행의 pLDDT는 유한한 숫자여야 합니다.")

        # 에피토프 여부: CSV 내 지정값 또는 임계값 기반
        if col_epitope and row.get(col_epitope):
            val = row[col_epitope].strip().lower()
            is_epi = val in ("true", "1", "t", "yes")
        else:
            is_epi = score >= threshold

        if is_epi:
            positive_count += 1

        chain_val = row.get(col_chain, "").strip() if col_chain else ""
        if not chain_val and "pdb" in row:
            pdb_part = row["pdb"]
            if "_" in pdb_part:
                chain_val = pdb_part.split("_")[-1]

        records.append({
            "row_index": idx,
            "chain": chain_val,
            "insertion_code": row.get(col_insertion, "").strip() if col_insertion else "",
            "residue_number": res_id,
            "residue_code_1": raw_res[:1].upper(),
            "score": score,
            "rsa": rsa,
            "plddt": plddt,
            "is_epitope": is_epi,
        })

    if not records:
        raise ValueError("CSV에 적재할 데이터 행이 없습니다.")
    identifiers = [(r["chain"], r["residue_number"], r.get("insertion_code", "")) for r in records]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("같은 체인·잔기번호·삽입코드가 중복되어 있습니다.")

    summary = {
        "filename": filename,
        "total_residues": len(records),
        "predicted_epitopes": positive_count,
        "threshold": threshold,
        "chains": sorted(list({r["chain"] for r in records if r["chain"]})),
    }

    return records, summary
