"""
mock 모드용 fixture 재생성 스크립트 (실제 NCBI/RCSB 응답을 녹화).

    cd backend
    python -m scripts.refresh_fixtures            # 전체 프로파일
    python -m scripts.refresh_fixtures <CODE> --ncbi 12 --rcsb 3

fixtures/ncbi/{CODE}.gp           : NCBI GenPept 원문
fixtures/rcsb/{CODE}/candidates.json + {PDB}.{pdb|cif} : RCSB 메타데이터 + 구조 파일
"""
import argparse
import asyncio
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adapters.ncbi_adapter import RealNcbiAdapter, build_query  # noqa: E402
from adapters.rcsb_adapter import RealRcsbAdapter  # noqa: E402
from config import settings  # noqa: E402
from routers.profiles import load_default_profiles  # noqa: E402


async def refresh(code: str, n_ncbi: int, n_rcsb: int) -> None:
    profile = next((p for p in load_default_profiles() if p["code"] == code), None)
    if not profile:
        raise SystemExit(f"Unknown profile code: {code}")

    query = build_query(profile["collection_rules_json"])
    result = await RealNcbiAdapter().search_and_fetch(query, n_ncbi)
    ncbi_dir = settings.FIXTURE_DIR / "ncbi"
    ncbi_dir.mkdir(parents=True, exist_ok=True)
    (ncbi_dir / f"{code}.gp").write_text(result.raw_text, encoding="utf-8")
    print(f"[{code}] NCBI: {len(result.records)} records (query hits {result.total_count}) <- {query}")

    if n_rcsb <= 0:
        return
    rules = profile.get("structure_rules_json") or {}
    rcsb = RealRcsbAdapter()
    ids, total = await rcsb.search(rules["query"], n_rcsb, rules.get("max_resolution"), rules.get("methods"))
    meta = await rcsb.fetch_metadata(ids)
    rcsb_dir = settings.FIXTURE_DIR / "rcsb" / code
    rcsb_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for pdb_id in ids:
        path, fmt = await rcsb.download(pdb_id)
        shutil.copyfile(path, rcsb_dir / f"{pdb_id}.{fmt}")
        entries.append(meta.get(pdb_id, {"pdb_id": pdb_id}))
    (rcsb_dir / "candidates.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{code}] RCSB: {ids} (query hits {total})")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("codes", nargs="*")
    parser.add_argument("--ncbi", type=int, default=12)
    parser.add_argument("--rcsb", type=int, default=0)
    args = parser.parse_args()
    codes = args.codes or [p["code"] for p in load_default_profiles()]
    for code in codes:
        asyncio.run(refresh(code, args.ncbi, args.rcsb))


if __name__ == "__main__":
    main()
