"""
다중 서열 정렬 / Consensus / 참조(CVV) pairwise identity (FR-1-04).

엔진
- mafft  : 설치된 MAFFT CLI (subprocess 인자 리스트, shell 미사용 - SEC-06)
- builtin: 참조 서열 중심 star alignment. 각 서열을 참조와 전역 정렬(BLOSUM62, affine gap,
           말단 갭 무벌점)한 뒤 참조 좌표계로 삽입 열을 병합해 MSA를 만든다.
CVV identity/coverage 는 엔진과 무관하게 참조와의 pairwise 전역 정렬로 계산한다.
"""
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import Bio
from Bio import Align, SeqIO
from Bio.Align import substitution_matrices

from config import settings
from job_engine import JobError

PROTEIN_CHARS = set("ACDEFGHIKLMNPQRSTVWYBZX")
NUCLEOTIDE_CHARS = set("ACGTUN")
_NONSTANDARD = re.compile(r"[UOJ]")


def _check_input_size(sequence: str) -> None:
    """정규화 사본이나 네이티브 연산을 만들기 전에 설치 예산을 확인한다."""
    if not isinstance(sequence, str):
        raise JobError("INVALID_INPUT", "계산 입력은 문자열이어야 합니다.")
    if len(sequence) > settings.COMPUTE_MAX_INPUT_CHARS:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "입력이 현재 설치의 계산 입력 예산을 초과합니다.")


def _pair_cells(reference: str, query: str) -> int:
    _check_input_size(reference)
    _check_input_size(query)
    cells = (len(reference) + 1) * (len(query) + 1)
    if cells > settings.ALIGNMENT_MAX_PAIR_CELLS:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "개별 비교가 현재 설치의 작업 예산을 초과합니다.")
    return cells


def _check_total_cells(cells: int) -> None:
    if cells > settings.ALIGNMENT_MAX_TOTAL_CELLS:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "비교 작업의 합계가 현재 설치의 작업 예산을 초과합니다.")


def _check_output_size(characters: int) -> None:
    if characters > settings.ALIGNMENT_MAX_OUTPUT_CHARS:
        raise JobError("RESOURCE_BUDGET_EXCEEDED", "결과가 현재 설치의 출력 예산을 초과합니다.")


@dataclass
class AlignInput:
    id: str
    name: str
    sequence: str
    restricted: bool = False


@dataclass
class PairStats:
    identity: float
    coverage: float
    aligned: int
    matches: int
    ref_aligned: str
    query_aligned: str


def make_aligner() -> Align.PairwiseAligner:
    aligner = Align.PairwiseAligner()
    aligner.mode = "global"
    aligner.substitution_matrix = substitution_matrices.load("BLOSUM62")
    aligner.open_gap_score = -10.0
    aligner.extend_gap_score = -0.5
    aligner.end_gap_score = 0.0  # 부분 서열도 말단 갭 벌점 없이 정렬
    return aligner


def clean_sequence(seq: str) -> str:
    _check_input_size(seq)
    return re.sub(r"[\s*\-.]", "", (seq or "").upper())


def classify_sequence(seq: str) -> Optional[str]:
    """정렬 불가 사유를 반환 (None이면 정상 단백질 서열)."""
    if not seq:
        return "빈 서열"
    chars = set(seq)
    if len(seq) >= 30 and chars <= NUCLEOTIDE_CHARS:
        return "핵산 서열로 보임 (단백질 서열 필요)"
    invalid = chars - PROTEIN_CHARS - set("UOJ")
    if invalid:
        return f"허용되지 않는 문자 포함: {''.join(sorted(invalid))}"
    return None


def pairwise_stats(reference: str, query: str, aligner: Optional[Align.PairwiseAligner] = None) -> PairStats:
    # 구조 조회 등 정렬 작업 밖의 직접 호출과 재시도도 같은 경계를 통과한다.
    _pair_cells(reference, query)
    aligner = aligner or make_aligner()
    ref = _NONSTANDARD.sub("X", reference)
    qry = _NONSTANDARD.sub("X", query)
    aln = aligner.align(ref, qry)[0]
    r_aln, q_aln = aln[0], aln[1]
    aligned = matches = 0
    for a, b in zip(r_aln, q_aln):
        if a != "-" and b != "-":
            aligned += 1
            if a == b:
                matches += 1
    return PairStats(
        identity=round(100.0 * matches / aligned, 2) if aligned else 0.0,
        coverage=round(100.0 * aligned / len(reference), 2) if reference else 0.0,
        aligned=aligned,
        matches=matches,
        # 원래 문자 복원 (U/O/J → X 치환은 점수 계산용)
        ref_aligned=_restore(r_aln, reference),
        query_aligned=_restore(q_aln, query),
    )


def _restore(aligned: str, original: str) -> str:
    out, i = [], 0
    for ch in aligned:
        if ch == "-":
            out.append("-")
        else:
            out.append(original[i])
            i += 1
    return "".join(out)


def star_merge(reference: str, pairs: List[Tuple[str, str]]) -> Tuple[str, List[str]]:
    """
    참조 기준 pairwise 정렬 결과들을 하나의 MSA로 병합한다.
    pairs: [(ref_aligned, query_aligned), ...]  (각 ref_aligned 에서 갭을 빼면 reference 와 같아야 함)
    반환: (참조 정렬행, [각 서열 정렬행])
    """
    _check_input_size(reference)
    # 삽입 열의 합을 보수적으로 계산해 행별 슬롯과 결과 문자열 생성 전에 거부한다.
    upper_width = len(reference) + sum(ref_aligned.count("-") for ref_aligned, _ in pairs)
    _check_output_size((len(pairs) + 1) * upper_width)
    length = len(reference)
    inserts: List[List[str]] = []   # 서열별 슬롯 i(참조 i번째 잔기 앞, i=length 는 끝)의 삽입 문자열
    matches: List[List[str]] = []   # 서열별 참조 잔기 i 에 대응하는 문자 (또는 '-')
    max_ins = [0] * (length + 1)

    for ref_aln, qry_aln in pairs:
        ins = [""] * (length + 1)
        match = ["-"] * length
        i = 0
        for r, q in zip(ref_aln, qry_aln):
            if r == "-":
                ins[i] += q
            else:
                match[i] = q
                i += 1
        if i != length:
            raise ValueError("pairwise alignment does not cover the full reference")
        for slot, s in enumerate(ins):
            max_ins[slot] = max(max_ins[slot], len(s))
        inserts.append(ins)
        matches.append(match)

    ref_row: List[str] = []
    rows: List[List[str]] = [[] for _ in pairs]
    for slot in range(length + 1):
        width = max_ins[slot]
        if width:
            ref_row.append("-" * width)
            for k in range(len(pairs)):
                rows[k].append(inserts[k][slot].ljust(width, "-"))
        if slot < length:
            ref_row.append(reference[slot])
            for k in range(len(pairs)):
                rows[k].append(matches[k][slot])
    return "".join(ref_row), ["".join(r) for r in rows]


def consensus_of(rows: List[str]) -> str:
    """정렬 열별 다수 잔기. 갭이 과반이면 '-' (동률은 알파벳 순으로 결정 → 재현 가능)."""
    if not rows:
        return ""
    out = []
    for col in zip(*rows):
        counts = Counter(col)
        gaps = counts.pop("-", 0)
        if not counts or gaps > sum(counts.values()):
            out.append("-")
            continue
        best = max(counts.items(), key=lambda kv: (kv[1], -ord(kv[0])))
        out.append(best[0])
    return "".join(out)


def find_mafft() -> Optional[str]:
    if settings.MAFFT_PATH and Path(settings.MAFFT_PATH).exists():
        return settings.MAFFT_PATH
    return shutil.which("mafft") or shutil.which("mafft.bat")


def mafft_version(path: str) -> str:
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
        return (proc.stderr or proc.stdout).strip().splitlines()[0]
    except Exception:
        return "unknown"


def _run_mafft(path: str, rows: List[Tuple[str, str]]) -> Dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / "in.fasta"
        out_path, error_path = Path(tmp) / "out.fasta", Path(tmp) / "stderr.txt"
        with in_path.open("w", encoding="utf-8") as source:
            source.writelines(f">{rid}\n{seq}\n" for rid, seq in rows)
        try:
            # 외부 도구 출력도 전체를 PIPE 문자열로 모으지 않는다.
            with out_path.open("w", encoding="utf-8") as output, error_path.open("w", encoding="utf-8") as errors:
                proc = subprocess.run([path, "--auto", "--anysymbol", "--quiet", str(in_path)],
                                      stdout=output, stderr=errors, text=True, timeout=settings.MAFFT_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            raise JobError("MAFFT_TIMEOUT", f"MAFFT 실행이 {settings.MAFFT_TIMEOUT_SEC}초를 초과했습니다.")
        _check_output_size(out_path.stat().st_size)
        if proc.returncode != 0 or not out_path.stat().st_size:
            with error_path.open("rb") as errors:
                errors.seek(max(0, error_path.stat().st_size - 2000))
                detail = errors.read(2000).decode("utf-8", errors="replace")[-500:]
            raise JobError("MAFFT_FAILED", f"MAFFT 실행 실패 (exit {proc.returncode}): {detail}")
        return {rec.id: str(rec.seq).upper() for rec in SeqIO.parse(str(out_path), "fasta")}


def resolve_engine(requested: Optional[str]) -> Tuple[str, Optional[str]]:
    engine = (requested or settings.ALIGNMENT_ENGINE or "auto").lower()
    if engine not in ("auto", "mafft", "builtin"):
        raise JobError("INVALID_ENGINE", f"지원하지 않는 정렬 엔진: {engine}")
    mafft = find_mafft() if engine in ("auto", "mafft") else None
    if engine == "mafft" and not mafft:
        raise JobError("MAFFT_NOT_FOUND", "MAFFT 실행 파일을 찾을 수 없습니다. 설치 후 PATH 또는 MAFFT_PATH를 설정하세요.")
    if mafft:
        return "mafft", mafft
    return "builtin", None


def align(records: List[AlignInput], reference_name: str, reference_sequence: str,
          engine: Optional[str] = None) -> Dict[str, Any]:
    _check_input_size(reference_sequence)
    input_characters = len(reference_sequence)
    # 실패할 요청의 정규화 사본을 모두 보관하기 전에 입력 합계부터 확인한다.
    for rec in records:
        _check_input_size(rec.sequence)
        input_characters += len(rec.sequence)
        if input_characters > settings.COMPUTE_MAX_INPUT_CHARS:
            raise JobError("RESOURCE_BUDGET_EXCEEDED", "입력 합계가 현재 설치의 계산 입력 예산을 초과합니다.")
    reference = clean_sequence(reference_sequence)
    ref_problem = classify_sequence(reference)
    if ref_problem:
        raise JobError("CVV_INVALID", f"참조(CVV) 서열이 유효하지 않습니다: {ref_problem}")

    usable: List[AlignInput] = []
    excluded: List[Dict[str, str]] = []
    for rec in records:
        seq = clean_sequence(rec.sequence)
        problem = classify_sequence(seq)
        if problem:
            excluded.append({"id": rec.id, "name": rec.name, "reason": problem})
        else:
            usable.append(AlignInput(rec.id, rec.name, seq, rec.restricted))
    if not usable:
        raise JobError("NO_ALIGNABLE_SEQUENCES", "정렬 가능한 단백질 서열이 없습니다.")

    total_cells = sum(_pair_cells(reference, rec.sequence) for rec in usable)
    _check_total_cells(total_cells)
    _check_output_size((len(usable) + 1) * len(reference))
    engine_name, mafft_path = resolve_engine(engine)
    aligner = make_aligner()
    stats = [pairwise_stats(reference, rec.sequence, aligner) for rec in usable]

    if engine_name == "mafft":
        assert mafft_path is not None  # resolve_engine가 확인한 실행 파일 경로
        ids = ["REF"] + [f"S{i}" for i in range(len(usable))]
        aligned_map = _run_mafft(mafft_path, list(zip(ids, [reference] + [r.sequence for r in usable])))
        try:
            ref_row = aligned_map["REF"]
            rows = [aligned_map[f"S{i}"] for i in range(len(usable))]
        except KeyError as exc:
            raise JobError("MAFFT_FAILED", f"MAFFT 출력에 서열이 누락되었습니다: {exc}")
        engine_info = {"engine": "mafft", "engine_version": mafft_version(mafft_path),
                       "engine_note": "MAFFT --auto --anysymbol"}
    else:
        ref_row, rows = star_merge(reference, [(s.ref_aligned, s.query_aligned) for s in stats])
        engine_info = {"engine": "builtin-star", "engine_version": f"biopython {Bio.__version__}",
                       "engine_note": "참조 중심 star alignment (PairwiseAligner global, BLOSUM62, gap -10/-0.5, 말단 갭 무벌점). "
                                      "MAFFT 설치 시 MAFFT로 자동 전환됩니다."}

    _check_output_size(len(ref_row) + sum(len(row) for row in rows))
    consensus = consensus_of(rows)
    consensus_ungapped = consensus.replace("-", "")
    if consensus_ungapped:
        _check_total_cells(total_cells + _pair_cells(reference, consensus_ungapped))
    consensus_stats = pairwise_stats(reference, consensus_ungapped, aligner) if consensus_ungapped else None

    return {
        **engine_info,
        "msa_length": len(ref_row),
        "reference": {"name": reference_name, "length": len(reference), "aligned_sequence": ref_row},
        "consensus": consensus,
        "consensus_length": len(consensus_ungapped),
        "consensus_identity_to_reference": consensus_stats.identity if consensus_stats else None,
        "total_sequences": len(usable),
        "contains_restricted": any(r.restricted is not False for r in usable),
        "alignments": [
            {
                "id": rec.id,
                "name": rec.name,
                "length": len(rec.sequence),
                "aligned_sequence": row,
                "identity_to_cvv": st.identity,
                "coverage": st.coverage,
                "mismatches": st.aligned - st.matches,
                "restricted": rec.restricted,
            }
            for rec, row, st in zip(usable, rows, stats)
        ],
        "excluded": excluded,
    }
