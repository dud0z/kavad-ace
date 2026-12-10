"""
NCBI Entrez 어댑터 (FR-1-01).

- 검색식은 프로파일 collection_rules_json 으로부터 조립한다 (Rule 1: 병원체 하드코딩 금지).
- GenPept(rettype=gp) 형식으로 받아 /host, /geo_loc_name(country), /collection_date, /strain 메타데이터를 추출한다.
- 실패(네트워크/0건)는 JobError 로 올려 Job을 FAILED 처리한다. 목업 데이터로 몰래 대체하지 않는다.
- ADAPTER_MODE=mock 에서는 fixtures/ncbi/{CODE}.gp (실제 NCBI 응답 녹화본)을 동일한 파서로 읽는다.
"""
import asyncio
import datetime
import hashlib
import re
import time
from dataclasses import dataclass, field
from io import StringIO
from typing import Any, Callable, Dict, List, Optional

import httpx
from Bio import SeqIO

from config import settings
from adapters.mock_fixtures import fixture_path
from job_engine import JobError

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
FETCH_BATCH = 100

ProgressCallback = Callable[[int, int], None]


@dataclass
class NcbiRecord:
    accession: str
    header: str
    sequence: str
    sequence_hash: str
    host_raw: Optional[str]
    country: Optional[str]
    collection_date: Optional[str]
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class NcbiResult:
    query: str
    total_count: int
    records: List[NcbiRecord]
    mode: str
    raw_text: str  # 원본 GenPept 응답 (Artifact로 보존)


# --------------------------------------------------------------------------- query
def _clean(value: Any) -> str:
    return str(value).replace('"', "").strip()


def _date_bound(value: Optional[str], default: str) -> str:
    if not value:
        return default
    try:
        return datetime.date.fromisoformat(value).strftime("%Y/%m/%d")
    except ValueError:
        raise ValueError(f"날짜 형식이 올바르지 않습니다 (YYYY-MM-DD): {value}")


def build_query(rules: Dict[str, Any], date_from: Optional[str] = None, date_to: Optional[str] = None,
                query_override: Optional[str] = None) -> str:
    """
    collection_rules_json 예:
      {"organism": "Gallus gallus", "extra_terms": ["SCAP[All Fields]"],
       "protein_name": "sterol regulatory protein", "gene": "SCAP", "length_range": [250, 320]}
    'query' 키(또는 query_override)가 있으면 완성된 Entrez 검색식으로 그대로 사용한다.
    """
    rules = rules or {}
    if not isinstance(rules, dict):
        raise ValueError("수집 규칙은 JSON 객체여야 합니다.")
    for key in ("organism", "gene", "protein_name", "query"):
        if rules.get(key) is not None and not isinstance(rules[key], str):
            raise ValueError(f"{key}는 문자열이어야 합니다.")
    base = (query_override or rules.get("query") or "").strip()
    parts: List[str] = [f"({base})"] if base else []
    if not base:
        if _clean(rules.get("organism") or ""):
            parts.append(f'"{_clean(rules["organism"])}"[Organism]')
        terms = rules.get("extra_terms") or []
        if not isinstance(terms, list) or any(not isinstance(term, str) for term in terms):
            raise ValueError("extra_terms는 문자열 목록이어야 합니다.")
        parts.extend(term.strip() for term in terms if term.strip())
        if _clean(rules.get("gene") or ""):
            parts.append(f'{_clean(rules["gene"])}[Gene Name]')
        if _clean(rules.get("protein_name") or ""):
            parts.append(f'"{_clean(rules["protein_name"])}"[Protein Name]')
        length_range = rules.get("length_range")
        if rules.get("length_min") is not None or rules.get("length_max") is not None:
            # 한쪽 경계만 지정하면 누락된 경계는 넓은 양의 정수 범위로 보완한다.
            length_range = [rules["length_min"] if rules.get("length_min") is not None else 1,
                            rules["length_max"] if rules.get("length_max") is not None else 1_000_000_000]
        if length_range is not None:
            if (not isinstance(length_range, (list, tuple)) or len(length_range) != 2
                    or any(type(value) is not int or value < 1 for value in length_range)
                    or length_range[0] > length_range[1]):
                raise ValueError("길이 범위는 양의 정수이며 최소 길이는 최대 길이 이하여야 합니다.")
            parts.append(f"{int(length_range[0])}:{int(length_range[1])}[SLEN]")
    if not parts:
        raise ValueError("생물종(Organism), 단백질/유전자명 또는 직접 검색식을 하나 이상 입력해 주세요.")
    if date_from or date_to:
        lower, upper = _date_bound(date_from, '1900/01/01'), _date_bound(date_to, '3000/12/31')
        if lower > upper:
            raise ValueError("시작 날짜는 종료 날짜 이하여야 합니다.")
        parts.append(f"{lower}:{upper}[PDAT]")
    return " AND ".join(parts)


# -------------------------------------------------------------------------- parse
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def normalize_date(value: Optional[str]) -> Optional[str]:
    """GenBank collection_date('28-Mar-2024', 'Dec-2019', '2024') → ISO 부분 날짜('2024-03-28', '2019-12', '2024')."""
    if not value:
        return None
    v = value.strip()
    if re.fullmatch(r"\d{4}(-\d{2}){0,2}", v):
        return v
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", v)
    if m and m.group(2).lower() in _MONTHS:
        return f"{m.group(3)}-{_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"([A-Za-z]{3})-(\d{4})", v)
    if m and m.group(1).lower() in _MONTHS:
        return f"{m.group(2)}-{_MONTHS[m.group(1).lower()]:02d}"
    return v  # 해석 불가 형식은 원문 보존


def parse_genpept(text: str) -> List[NcbiRecord]:
    records: List[NcbiRecord] = []
    for rec in SeqIO.parse(StringIO(text), "genbank"):
        seq = str(rec.seq).upper().rstrip("*")
        if not seq:
            continue
        source = next((f for f in rec.features if f.type == "source"), None)
        q = source.qualifiers if source is not None else {}

        def first(*keys: str) -> Optional[str]:
            for k in keys:
                if q.get(k):
                    return str(q[k][0])
            return None

        records.append(NcbiRecord(
            accession=rec.id,
            header=rec.description,
            sequence=seq,
            sequence_hash=hashlib.sha256(seq.encode("utf-8")).hexdigest(),
            host_raw=first("host", "lab_host"),
            country=first("geo_loc_name", "country"),
            collection_date=normalize_date(first("collection_date")),
            metadata={
                "organism": rec.annotations.get("organism"),
                "strain": first("strain"),
                "isolate": first("isolate"),
                "serotype": first("serotype"),
                "segment": first("segment"),
                "lab_host": first("lab_host"),
                "collection_date_raw": first("collection_date"),
                "db_source": rec.annotations.get("db_source"),
                "release_date": rec.annotations.get("date"),
                "length": len(seq),
            },
        ))
    return records


# ------------------------------------------------------------------------ adapters
class RealNcbiAdapter:
    mode = "real"

    def __init__(self) -> None:
        self._min_interval = 0.11 if settings.NCBI_API_KEY else 0.34  # NCBI 권장: 키 없으면 초당 3회
        self._last_request = 0.0
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    def _common_params(self) -> Dict[str, str]:
        params = {"tool": settings.NCBI_TOOL}
        if settings.NCBI_EMAIL:
            params["email"] = settings.NCBI_EMAIL
        if settings.NCBI_API_KEY:
            params["api_key"] = settings.NCBI_API_KEY
        return params

    async def _request(self, client: httpx.AsyncClient, url: str, params: Dict[str, str]) -> httpx.Response:
        last_error: Optional[Exception] = None
        for attempt in range(4):
            async with self._get_lock():
                wait = self._min_interval - (time.monotonic() - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                self._last_request = time.monotonic()
            try:
                resp = await client.get(url, params={**params, **self._common_params()})
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_error = httpx.HTTPStatusError(f"HTTP {resp.status_code}", request=resp.request, response=resp)
                elif resp.status_code >= 400:
                    raise JobError("NCBI_REQUEST_ERROR", f"NCBI가 요청을 거부했습니다 (HTTP {resp.status_code}): {resp.text[:300]}")
                else:
                    return resp
            except httpx.TransportError as exc:
                last_error = exc
            await asyncio.sleep(2 ** attempt)  # 1, 2, 4, 8s backoff
        raise JobError("NCBI_UNAVAILABLE", f"NCBI 요청이 재시도 후에도 실패했습니다: {last_error}")

    async def count(self, query: str) -> int:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await self._request(client, ESEARCH_URL, {
                "db": "protein", "term": query, "retmode": "json", "retmax": "0"})
            data = resp.json().get("esearchresult", {})
            if data.get("ERROR"):
                raise JobError("NCBI_QUERY_ERROR", str(data["ERROR"]))
            return int(data.get("count", 0))

    async def search_and_fetch(self, query: str, max_results: int,
                               on_progress: Optional[ProgressCallback] = None) -> NcbiResult:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await self._request(client, ESEARCH_URL, {
                "db": "protein", "term": query, "retmode": "json", "retmax": "0", "usehistory": "y"})
            data = resp.json().get("esearchresult", {})
            if data.get("ERROR"):
                raise JobError("NCBI_QUERY_ERROR", str(data["ERROR"]))
            total = int(data.get("count", 0))
            if total == 0:
                raise JobError("NCBI_NO_RESULTS", f"검색 결과가 0건입니다. 검색식을 확인하세요: {query}")

            target = min(total, max_results)
            chunks: List[str] = []
            records: List[NcbiRecord] = []
            for start in range(0, target, FETCH_BATCH):
                fetch = await self._request(client, EFETCH_URL, {
                    "db": "protein", "query_key": data["querykey"], "WebEnv": data["webenv"],
                    "retstart": str(start), "retmax": str(min(FETCH_BATCH, target - start)),
                    "rettype": "gp", "retmode": "text"})
                chunks.append(fetch.text)
                records.extend(parse_genpept(fetch.text))
                if on_progress:
                    on_progress(len(records), target)
            if not records:
                raise JobError("NCBI_PARSE_ERROR", "NCBI 응답에서 파싱 가능한 서열 레코드가 없습니다.")
            return NcbiResult(query=query, total_count=total, records=records, mode=self.mode,
                              raw_text="".join(chunks))


class MockNcbiAdapter:
    """실제 NCBI 응답을 녹화한 fixture 로 동작 (오프라인 개발/테스트용)."""
    mode = "mock"

    def __init__(self, profile_code: str, *, allow_fixture_fallback: bool = False) -> None:
        self.path = fixture_path("ncbi", profile_code, allow_fallback=allow_fixture_fallback)
        self.fixture_profile_code = self.path.stem
        self.is_placeholder = self.fixture_profile_code != profile_code

    def _load(self) -> str:
        if not self.path.exists():
            raise JobError("MOCK_FIXTURE_MISSING",
                           f"mock 모드용 NCBI fixture가 없습니다: {self.path.name} "
                           "(scripts/refresh_fixtures.py 로 생성하거나 ADAPTER_MODE=real 사용)")
        return self.path.read_text(encoding="utf-8")

    async def count(self, query: str) -> int:
        return len(parse_genpept(self._load()))

    async def search_and_fetch(self, query: str, max_results: int,
                               on_progress: Optional[ProgressCallback] = None) -> NcbiResult:
        text = self._load()
        records = parse_genpept(text)[:max_results]
        if on_progress:
            on_progress(len(records), len(records))
        return NcbiResult(query=query, total_count=len(records), records=records, mode=self.mode, raw_text=text)


_real_adapter = RealNcbiAdapter()


def get_ncbi_adapter(profile_code: str, *, allow_fixture_fallback: bool = False):
    if settings.ADAPTER_MODE == "mock":
        return MockNcbiAdapter(profile_code, allow_fixture_fallback=allow_fixture_fallback)
    return _real_adapter
