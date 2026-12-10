"""
GISAID 수동 업로드 파서/검증기 (FR-1-02, SEC-04/05).

- 행 단위 검증 결과(valid, issues)를 반환하고, 커밋 시 검증 통과 행만 적재한다.
- provenance=GISAID, restricted=True 는 호출 측(커밋)에서 강제한다.
- 실제 GISAID 파일 포맷은 CNF-01 확정 전이므로 FASTA 헤더/표 형식 모두 유연하게 처리한다.
"""
import csv
import codecs
import hashlib
import re
import sqlite3
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, Generator, Iterator, List, Optional, TextIO, Tuple

from Bio import SeqIO

from config import settings

PARSER_VERSION = "gisaid-parser/2.2"
MIN_LENGTH = 20
PROTEIN_CHARS = set("ACDEFGHIKLMNPQRSTVWYBZXUOJ")
NUCLEOTIDE_CHARS = set("ACGTUN")
IUPAC_NUCLEOTIDE_CHARS = set("ACGTUNRYSWKMBDHV")
EPI_RE = re.compile(r"EPI(?:_ISL)?_\d+", re.IGNORECASE)
DATE_RE = re.compile(r"\b\d{4}(?:-\d{2}(?:-\d{2})?)?\b")
SUBTYPE_RE = re.compile(r"^A_/_H\d+N\d+$|^H\d+N\d+$|^B(?:/[A-Za-z0-9_-]+)?$", re.IGNORECASE)
SEGMENT_NAMES = {"PB2", "PB1", "PA", "HA", "NP", "NA", "MP", "M", "NS"}
INFLUENZA_NON_HOST_LOCATIONS = {
    "korea", "south korea", "republic of korea", "usa", "japan", "china", "vietnam",
    "hong kong", "taiwan", "thailand", "cambodia", "indonesia", "england", "france",
    "germany", "canada", "australia", "california", "texas", "michigan", "ohio",
}

SEQ_COLUMNS = ["sequence", "seq", "amino acid sequence", "aa_sequence", "protein_sequence"]
ID_COLUMNS = ["isolate_id", "accession", "epi_isl_id", "epi_isl", "id", "isolate_name", "isolate name", "strain"]
HOST_COLUMNS = ["host", "host_raw", "host organism", "host_name"]
COUNTRY_COLUMNS = ["country", "location"]
DATE_COLUMNS = ["collection_date", "collection date", "date"]


class _BudgetedLines(Iterator[str]):
    """파서가 행·레코드를 합치기 전에 제한된 길이만 읽는다."""

    def __init__(self, source: TextIO, *, fasta: bool):
        self.source = source
        self.fasta = fasta
        self.used = 0
        self.limit = settings.GISAID_MAX_RECORD_CHARS if fasta else settings.GISAID_MAX_HEADER_CHARS

    def __iter__(self) -> "_BudgetedLines":
        return self

    def read(self, size: int = -1) -> str:
        # Biopython이 텍스트 스트림인지 확인할 때만 사용하는 호출이다.
        if size == 0:
            return ""
        raise ValueError("파서는 제한된 행 읽기만 사용할 수 있습니다.")

    def readline(self) -> str:
        try:
            return next(self)
        except StopIteration:
            return ""

    def reset_record(self) -> None:
        self.used = 0
        self.limit = settings.GISAID_MAX_RECORD_CHARS

    def __next__(self) -> str:
        first = self.source.read(1)
        if not first:
            raise StopIteration
        header = self.fasta and first == ">"
        remaining = settings.GISAID_MAX_HEADER_CHARS if header else self.limit - self.used
        # 초과 확인용 한 글자까지만 읽어 거대한 단일 행도 먼저 할당하지 않는다.
        line = first + self.source.readline(max(0, remaining))
        if len(line) > remaining:
            name = "FASTA 헤더" if header else "입력 레코드"
            limit = settings.GISAID_MAX_HEADER_CHARS if header else self.limit
            raise ValueError(f"{name}가 설치된 처리 예산({limit:,}자)을 초과했습니다. 관리자에게 처리 예산을 확인하세요.")
        if header:
            self.reset_record()
        else:
            self.used += len(line)
        return line


def decode(content: bytes) -> Tuple[str, List[str]]:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            text = content.decode(encoding)
            return text, ([] if encoding == "utf-8-sig" else [f"UTF-8이 아니어서 {encoding}로 디코딩했습니다."])
        except UnicodeDecodeError:
            continue
    raise ValueError("인코딩 오류: UTF-8 또는 CP949 텍스트 파일이어야 합니다.")


def _is_likely_nucleotide(seq: str) -> bool:
    if len(seq) < 30:
        return False
    chars = set(seq)
    if chars <= NUCLEOTIDE_CHARS:
        return True
    # IUPAC 축퇴 염기(R, Y, S, W, K, M, B, D, H, V)가 섞인 핵산 서열 감지
    if chars <= IUPAC_NUCLEOTIDE_CHARS:
        core_nt_count = sum(1 for ch in seq if ch in NUCLEOTIDE_CHARS)
        if core_nt_count / len(seq) >= 0.85:
            return True
    return False


def validate_sequence(seq: str) -> List[str]:
    issues = []
    if not seq:
        return ["서열 없음"]
    chars = set(seq)
    if _is_likely_nucleotide(seq):
        issues.append("핵산(DNA/RNA) 서열로 감지됨 — GISAID에서 단백질(아미노산) 서열 파일로 내보내 업로드해 주세요")
        return issues
    invalid = chars - PROTEIN_CHARS
    if invalid:
        issues.append(f"허용되지 않는 문자: {''.join(sorted(invalid))[:20]}")
    if len(seq) < MIN_LENGTH:
        issues.append(f"서열이 너무 짧음 ({len(seq)} aa)")
    return issues


def _clean(seq: str) -> str:
    return re.sub(r"[\s*\-.]", "", (seq or "").upper())


def _record(row: int, accession: str, seq: str, host_raw, country, date, metadata) -> Dict[str, Any]:
    issues = validate_sequence(seq)
    return {
        "row": row,
        "accession": accession,
        "sequence": seq,
        "sequence_hash": hashlib.sha256(seq.encode("utf-8")).hexdigest(),
        "host_raw": host_raw or None,
        "country": country or None,
        "collection_date": date or None,
        "metadata": metadata,
        "valid": not issues,
        "issues": issues,
    }


def _extract_influenza_strain_host(strain: str) -> Tuple[Optional[str], Optional[str]]:
    """인플루엔자 표준 명명법(A/host/location/id/year 또는 A/location/id/year)에서 숙주·지역 후보를 추출한다."""
    tokens = [t.strip() for t in (strain or "").split("/") if t.strip()]
    if len(tokens) >= 5 and tokens[0].upper() in {"A", "B", "C", "D"}:
        candidate = tokens[1].replace("_", " ").strip()
        if candidate and candidate.lower() not in INFLUENZA_NON_HOST_LOCATIONS:
            return candidate, tokens[2].replace("_", " ").strip()
    return None, None


def _parse_fasta_header(header: str, rec_id: str) -> Tuple[str, Optional[str], Optional[str], Optional[str], Dict[str, Any]]:
    parts = [p.strip() for p in header.split("|")]
    epi = EPI_RE.search(header)
    full_date = re.search(r"\b\d{4}-\d{2}(?:-\d{2})?\b", header)
    date_str = full_date.group(0) if full_date else None

    isolate_name = parts[0] if parts else rec_id
    segment = None
    subtype = None
    host = None
    country = None

    # 포맷 A (6필드 이상): Isolate name | Date | Segment | Lineage/Clade | Subtype | EPI_ISL ...
    if len(parts) >= 5 and parts[2].upper() in SEGMENT_NAMES:
        segment = parts[2].upper()
        for p in parts[3:]:
            if SUBTYPE_RE.match(p):
                subtype = p
                break
        if not date_str and DATE_RE.fullmatch(parts[1]):
            date_str = parts[1]
    # 포맷 B (4필드): Isolate_name | EPI_ISL | Date | Host
    elif len(parts) >= 4:
        cand = parts[3]
        if cand and not DATE_RE.fullmatch(cand) and not EPI_RE.fullmatch(cand) and not SUBTYPE_RE.match(cand) and cand.upper() not in SEGMENT_NAMES:
            host = cand

    strain_host, strain_loc = _extract_influenza_strain_host(isolate_name)
    if not host and strain_host:
        host = strain_host
    if not country and strain_loc:
        country = strain_loc

    if not date_str:
        for p in parts[1:]:
            if DATE_RE.fullmatch(p):
                date_str = p
                break

    meta: Dict[str, Any] = {"header": header, "isolate_name": isolate_name}
    if segment:
        meta["segment"] = segment
    if subtype:
        meta["subtype"] = subtype

    accession = epi.group(0).upper() if epi else (parts[0] if parts and parts[0] else rec_id)
    return accession, host, country, date_str, meta


def _iter_fasta(stream: TextIO) -> Iterator[Dict[str, Any]]:
    for idx, rec in enumerate(SeqIO.parse(_BudgetedLines(stream, fasta=True), "fasta"), start=1):
        accession, host, country, date_str, meta = _parse_fasta_header(rec.description, rec.id)
        yield _record(
            idx,
            accession,
            _clean(str(rec.seq)),
            host,
            country,
            date_str,
            meta,
        )


def _pick(fieldnames: Sequence[str], candidates: Sequence[str]):
    lowered = {f.strip().lower(): f for f in fieldnames}
    return next((lowered[c] for c in candidates if c in lowered), None)


def _iter_tabular(stream: TextIO, filename: str, warnings: List[str]) -> Iterator[Dict[str, Any]]:
    sample = stream.read(2000)
    stream.seek(0)
    delimiter = "\t" if filename.lower().endswith(".tsv") or "\t" in sample else ","
    lines = _BudgetedLines(stream, fasta=False)
    reader = csv.DictReader(lines, delimiter=delimiter)
    fields = reader.fieldnames or []
    lines.reset_record()
    seq_col = _pick(fields, SEQ_COLUMNS)
    if not seq_col:
        raise ValueError(f"필수 열(sequence)이 없습니다. 감지된 열: {fields}")
    id_col, host_col = _pick(fields, ID_COLUMNS), _pick(fields, HOST_COLUMNS)
    country_col, date_col = _pick(fields, COUNTRY_COLUMNS), _pick(fields, DATE_COLUMNS)
    if not id_col:
        warnings.append("ID 열(isolate_id/accession 등)이 없어 행 번호로 식별자를 생성합니다.")
    if not host_col:
        warnings.append("숙주(host) 열이 없어 모든 행이 미매핑 숙주로 보고됩니다.")

    for idx, row in enumerate(reader, start=1):
        acc = (row.get(id_col) or "").strip() if id_col else ""
        yield _record(
            idx,
            acc or f"GISAID_ROW_{idx}",
            _clean(row.get(seq_col) or ""),
            (row.get(host_col) or "").strip() if host_col else None,
            (row.get(country_col) or "").strip() if country_col else None,
            (row.get(date_col) or "").strip() if date_col else None,
            {k: v for k, v in row.items() if k != seq_col and k is not None},
        )
        lines.reset_record()


def parse_and_validate(content: bytes, filename: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str]]:
    text, warnings = decode(content)
    if not text.strip():
        raise ValueError("빈 파일입니다.")
    lower = filename.lower()
    is_fasta = lower.endswith((".fasta", ".fa", ".faa", ".fas")) or text.lstrip().startswith(">")
    if is_fasta:
        records = list(_iter_fasta(StringIO(text)))
    else:
        records = list(_iter_tabular(StringIO(text), filename, warnings))
    if not records:
        raise ValueError("파싱 가능한 레코드가 없습니다.")

    header_warning_count = len(warnings)
    seen: Dict[str, int] = {}
    seen_acc: Dict[str, int] = {}
    for rec in records:
        if rec["sequence_hash"] in seen and rec["valid"]:
            rec["issues"].append(f"파일 내 중복 서열 (행 {seen[rec['sequence_hash']]}과 동일) - 커밋 시 1건만 적재")
        elif rec["accession"] in seen_acc and rec["valid"]:
            rec["issues"].append(
                f"동일 분리주 ID({rec['accession']})의 다른 서열 (행 {seen_acc[rec['accession']]}과 동일 ID — 다중 세그먼트/단백질 포함 가능)"
            )
        seen.setdefault(rec["sequence_hash"], rec["row"])
        if rec["valid"]:
            seen_acc.setdefault(rec["accession"], rec["row"])
        if not rec["valid"]:
            warnings.append(f"행 {rec['row']} ({rec['accession']}): {'; '.join(rec['issues'])}")

    valid_rows = sum(1 for r in records if r["valid"])
    report = {
        "parser_version": PARSER_VERSION,
        "format": "fasta" if is_fasta else "tabular",
        "total_rows": len(records),
        "valid_rows": valid_rows,
        "invalid_rows": len(records) - valid_rows,
        "warning_rows": sum(bool(rec["issues"]) for rec in records),
        "header_warning_count": header_warning_count,
        "restricted": True,
        "provenance": "GISAID",
    }
    return records, report, warnings


def _file_encoding(path: Path) -> str:
    """파일 뒤쪽의 디코딩 오류도 확인하되 원문 전체를 메모리에 올리지 않는다."""
    for encoding in ("utf-8-sig", "cp949"):
        decoder = codecs.getincrementaldecoder(encoding)()
        try:
            with path.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    decoder.decode(chunk)
                decoder.decode(b"", final=True)
            return encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("인코딩 오류: UTF-8 또는 CP949 텍스트 파일이어야 합니다.")


def iter_validated_file(path: Path, filename: str, report: Dict[str, Any], warnings: List[str],
                        max_index_bytes: int | None = None,
                        scratch_dir: Path | None = None) -> Generator[Dict[str, Any], None, None]:
    """대용량 경로: 행 단위 파싱·집계, 디스크 중복 인덱스, 제한된 경고 표본."""
    if max_index_bytes is not None and (not isinstance(max_index_bytes, int) or isinstance(max_index_bytes, bool) or max_index_bytes <= 0):
        raise ValueError("중복 검사 임시 인덱스의 디스크 처리 예산은 양의 정수여야 합니다.")
    encoding = _file_encoding(path)
    if encoding != "utf-8-sig":
        warnings.append(f"UTF-8이 아니어서 {encoding}로 디코딩했습니다.")
    temporary_root = scratch_dir or path.parent
    temporary_root.mkdir(parents=True, exist_ok=True)
    with path.open("r", encoding=encoding, newline="") as stream, TemporaryDirectory(prefix="gisaid-index-", dir=temporary_root) as temporary:
        sample = stream.read(2000)
        while sample and not sample.strip():
            sample = stream.read(2000)
        if not sample:
            raise ValueError("빈 파일입니다.")
        is_fasta = filename.lower().endswith((".fasta", ".fa", ".faa", ".fas")) or sample.lstrip().startswith(">")
        stream.seek(0)
        report.update(parser_version=PARSER_VERSION, format="fasta" if is_fasta else "tabular",
                      total_rows=0, valid_rows=0, invalid_rows=0, restricted=True, provenance="GISAID")
        # 매우 많은 서열도 해시 집합 때문에 메모리가 계속 증가하지 않게 한다.
        index = sqlite3.connect(str(Path(temporary) / "seen.sqlite"))
        try:
            index.execute("PRAGMA cache_size=-2048")
            if max_index_bytes is not None:
                # SQLite 인덱스 파일만 제한하며 저장소 전체의 하드 할당량으로 취급하지 않는다.
                page_size = index.execute("PRAGMA page_size").fetchone()[0]
                if max_index_bytes < page_size:
                    raise ValueError("중복 검사 임시 인덱스의 디스크 처리 예산이 SQLite 한 페이지보다 작습니다.")
                index.execute(f"PRAGMA max_page_count={max_index_bytes // page_size}")
            index.execute("CREATE TABLE seen (hash TEXT PRIMARY KEY, row_number INTEGER)")
            records = _iter_fasta(stream) if is_fasta else _iter_tabular(stream, filename, warnings)
            invalid_count = 0
            warning_rows = 0
            seen_acc: Dict[str, int] = {}
            for rec in records:
                previous = index.execute("SELECT row_number FROM seen WHERE hash=?", (rec["sequence_hash"],)).fetchone()
                if previous is not None and rec["valid"]:
                    rec["issues"].append(f"파일 내 중복 서열 (행 {previous[0]}과 동일) - 커밋 시 1건만 적재")
                elif rec["valid"] and rec["accession"] in seen_acc:
                    rec["issues"].append(
                        f"동일 분리주 ID({rec['accession']})의 다른 서열 (행 {seen_acc[rec['accession']]}과 동일 ID — 다중 세그먼트/단백질 포함 가능)"
                    )
                if previous is None:
                    index.execute("INSERT INTO seen VALUES (?, ?)", (rec["sequence_hash"], rec["row"]))
                if rec["valid"] and rec["accession"] not in seen_acc and len(seen_acc) < 50_000:
                    seen_acc[rec["accession"]] = rec["row"]
                report["total_rows"] += 1
                report["valid_rows"] += int(rec["valid"])
                warning_rows += bool(rec["issues"])
                if not rec["valid"]:
                    invalid_count += 1
                    if len(warnings) < 500:
                        warnings.append(f"행 {rec['row']} ({rec['accession']}): {'; '.join(rec['issues'])}")
                yield rec
            if not report["total_rows"]:
                raise ValueError("파싱 가능한 레코드가 없습니다.")
            report["invalid_rows"] = invalid_count
            header_warnings = int(encoding != "utf-8-sig")
            # 표 헤더 경고는 행 경고와 구별되며 최대 2개다.
            header_warnings += sum(not warning.startswith("행 ") and not warning.startswith("UTF-8") for warning in warnings)
            report["header_warning_count"] = header_warnings
            report["warning_rows"] = warning_rows
        except csv.Error as exc:
            raise ValueError(f"표 형식을 읽을 수 없습니다: {exc}") from exc
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                message = (f"중복 검사 임시 인덱스가 디스크 처리 예산({max_index_bytes:,}바이트)을 초과했습니다."
                           if max_index_bytes is not None else "중복 검사 임시 인덱스를 저장할 디스크 공간이 부족합니다.")
                raise ValueError(message + " 관리자에게 임시 저장 공간 예산을 확인하세요.") from exc
            raise
        finally:
            index.close()
