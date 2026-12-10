"""
RCSB PDB 어댑터 (FR-2-01).

- Search API(full_text + 해상도/실험법 필터)로 후보를 찾고, Data API(GraphQL) 한 번으로
  제목/실험법/해상도/공개일/엔티티(설명, 체인, 유래 생물종, 서열)를 실제 값으로 가져온다.
- 구조 파일은 PDB 형식 우선, 없으면 mmCIF 로 내려받는다. 실패 시 가짜 파일을 만들지 않고 JobError.
- ADAPTER_MODE=mock 에서는 fixtures/rcsb/{CODE}/ (실제 응답 녹화본)을 사용한다.
"""
import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from config import settings
from adapters.mock_fixtures import fixture_path
from job_engine import JobError

SEARCH_URL = "https://search.rcsb.org/rcsbsearch/v2/query"
GRAPHQL_URL = "https://data.rcsb.org/graphql"
DOWNLOAD_URL = "https://files.rcsb.org/download"

ENTRY_QUERY = """
query($ids: [String!]!) {
  entries(entry_ids: $ids) {
    rcsb_id
    struct { title }
    exptl { method }
    rcsb_entry_info { resolution_combined polymer_entity_count_protein deposited_polymer_entity_instance_count }
    rcsb_accession_info { initial_release_date }
    polymer_entities {
      rcsb_polymer_entity { pdbx_description }
      entity_poly { rcsb_entity_polymer_type rcsb_sample_sequence_length }
      rcsb_entity_source_organism { scientific_name }
      rcsb_polymer_entity_container_identifiers { auth_asym_ids entity_id }
    }
  }
}
"""


def build_search_payload(text: str, max_results: int, max_resolution: Optional[float] = None,
                         methods: Optional[List[str]] = None) -> Dict[str, Any]:
    nodes: List[Dict[str, Any]] = [
        {"type": "terminal", "service": "full_text", "parameters": {"value": text}}
    ]
    if max_resolution:
        nodes.append({"type": "terminal", "service": "text", "parameters": {
            "attribute": "rcsb_entry_info.resolution_combined", "operator": "less_or_equal",
            "value": float(max_resolution)}})
    if methods:
        nodes.append({"type": "terminal", "service": "text", "parameters": {
            "attribute": "exptl.method", "operator": "in", "value": [m.upper() for m in methods]}})
    query = nodes[0] if len(nodes) == 1 else {"type": "group", "logical_operator": "and", "nodes": nodes}
    return {
        "query": query,
        "return_type": "entry",
        "request_options": {
            "paginate": {"start": 0, "rows": int(max_results)},
            "sort": [{"sort_by": "score", "direction": "desc"}],
            "results_verbosity": "compact",
        },
    }


def parse_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    info = entry.get("rcsb_entry_info") or {}
    resolution = (info.get("resolution_combined") or [None])[0]
    entities: List[Dict[str, Any]] = []
    for pe in entry.get("polymer_entities") or []:
        ids = pe.get("rcsb_polymer_entity_container_identifiers") or {}
        poly = pe.get("entity_poly") or {}
        entities.append({
            "entity_id": ids.get("entity_id"),
            "description": (pe.get("rcsb_polymer_entity") or {}).get("pdbx_description"),
            "polymer_type": poly.get("rcsb_entity_polymer_type"),
            "length": poly.get("rcsb_sample_sequence_length"),
            "chains": ids.get("auth_asym_ids") or [],
            "organisms": [o.get("scientific_name") for o in (pe.get("rcsb_entity_source_organism") or [])
                          if o.get("scientific_name")],
        })
    release = (entry.get("rcsb_accession_info") or {}).get("initial_release_date")
    return {
        "pdb_id": entry["rcsb_id"].upper(),
        "title": (entry.get("struct") or {}).get("title"),
        "experimental_method": ", ".join(m["method"] for m in entry.get("exptl") or [] if m.get("method")) or None,
        "resolution": float(resolution) if resolution is not None else None,
        "release_date": release[:10] if release else None,
        "protein_entity_count": info.get("polymer_entity_count_protein"),
        "chain_instance_count": info.get("deposited_polymer_entity_instance_count"),
        "entities": entities,
        "organisms": sorted({o for e in entities for o in e["organisms"]}),
    }


async def _with_retry(func, error_code: str, label: str):
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            return await func()
        except JobError:
            raise
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", 0)
            if status and status < 500 and status != 429:
                raise JobError(error_code, f"{label} 요청 실패 (HTTP {status})")
            last = exc
            await asyncio.sleep(2 ** attempt)
    raise JobError(error_code, f"{label} 요청이 재시도 후에도 실패했습니다: {last}")


class RealRcsbAdapter:
    mode = "real"

    async def search(self, text: str, max_results: int, max_resolution: Optional[float] = None,
                     methods: Optional[List[str]] = None) -> Tuple[List[str], int]:
        payload = build_search_payload(text, max_results, max_resolution, methods)

        async def call():
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(SEARCH_URL, json=payload)
                if resp.status_code == 204:  # 검색 결과 없음
                    return [], 0
                resp.raise_for_status()
                data = resp.json()
                ids = [r if isinstance(r, str) else r.get("identifier") for r in data.get("result_set", [])]
                return [i.upper() for i in ids if i], int(data.get("total_count", 0))

        ids, total = await _with_retry(call, "RCSB_UNAVAILABLE", "RCSB Search")
        if not ids:
            raise JobError("RCSB_NO_RESULTS", f"RCSB 검색 결과가 없습니다: '{text}'")
        return ids, total

    async def fetch_metadata(self, pdb_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        async def call():
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(GRAPHQL_URL, json={"query": ENTRY_QUERY, "variables": {"ids": pdb_ids}})
                resp.raise_for_status()
                data = resp.json()
                if data.get("errors") and not data.get("data"):
                    raise JobError("RCSB_METADATA_ERROR", str(data["errors"])[:300])
                return {e["rcsb_id"].upper(): parse_entry(e) for e in (data.get("data") or {}).get("entries") or [] if e}

        return await _with_retry(call, "RCSB_UNAVAILABLE", "RCSB Data API")

    async def download(self, pdb_id: str) -> Tuple[Path, str]:
        """캐시에 있으면 재사용, 없으면 PDB → mmCIF 순으로 다운로드. (path, format) 반환."""
        pdb_id = pdb_id.upper()
        cache = settings.STRUCTURE_CACHE_DIR
        for fmt in ("pdb", "cif"):
            cached = cache / f"{pdb_id}.{fmt}"
            if cached.exists() and cached.stat().st_size > 0:
                return cached, fmt

        async def call():
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                for fmt in ("pdb", "cif"):
                    resp = await client.get(f"{DOWNLOAD_URL}/{pdb_id}.{fmt}")
                    if resp.status_code == 404:
                        continue  # 대형 구조는 PDB 형식이 없을 수 있음 → mmCIF
                    resp.raise_for_status()
                    target = cache / f"{pdb_id}.{fmt}"
                    tmp = target.with_suffix(f".{fmt}.part")
                    tmp.write_bytes(resp.content)
                    tmp.replace(target)  # 부분 다운로드 파일이 캐시에 남지 않도록 원자적 교체
                    return target, fmt
                raise JobError("RCSB_DOWNLOAD_FAILED", f"{pdb_id}: PDB/mmCIF 파일을 찾을 수 없습니다.")

        return await _with_retry(call, "RCSB_DOWNLOAD_FAILED", f"{pdb_id} 다운로드")


class MockRcsbAdapter:
    mode = "mock"

    def __init__(self, profile_code: str, *, allow_fixture_fallback: bool = False) -> None:
        self.dir = fixture_path("rcsb", profile_code, allow_fallback=allow_fixture_fallback).parent
        self.fixture_profile_code = self.dir.name
        self.is_placeholder = self.fixture_profile_code != profile_code

    def _entries(self) -> List[Dict[str, Any]]:
        index = self.dir / "candidates.json"
        if not index.exists():
            raise JobError("MOCK_FIXTURE_MISSING",
                           f"mock 모드용 RCSB fixture가 없습니다: rcsb/{self.dir.name}/candidates.json")
        return json.loads(index.read_text(encoding="utf-8"))

    async def search(self, text: str, max_results: int, max_resolution: Optional[float] = None,
                     methods: Optional[List[str]] = None) -> Tuple[List[str], int]:
        entries = self._entries()
        if max_resolution:
            entries = [e for e in entries if e.get("resolution") and e["resolution"] <= max_resolution]
        ids = [e["pdb_id"] for e in entries][:max_results]
        if not ids:
            raise JobError("RCSB_NO_RESULTS", "mock fixture에 조건을 만족하는 구조가 없습니다.")
        return ids, len(entries)

    async def fetch_metadata(self, pdb_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        return {e["pdb_id"]: e for e in self._entries() if e["pdb_id"] in pdb_ids}

    async def download(self, pdb_id: str) -> Tuple[Path, str]:
        for fmt in ("pdb", "cif"):
            src = self.dir / f"{pdb_id.upper()}.{fmt}"
            if src.exists():
                target = settings.STRUCTURE_CACHE_DIR / f"mock_{src.name}"
                shutil.copyfile(src, target)
                return target, fmt
        raise JobError("RCSB_DOWNLOAD_FAILED", f"mock fixture에 {pdb_id} 구조 파일이 없습니다.")


_real_adapter = RealRcsbAdapter()


def get_rcsb_adapter(profile_code: str, *, allow_fixture_fallback: bool = False):
    if settings.ADAPTER_MODE == "mock":
        return MockRcsbAdapter(profile_code, allow_fixture_fallback=allow_fixture_fallback)
    return _real_adapter
