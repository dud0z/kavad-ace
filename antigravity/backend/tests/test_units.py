import pytest

from adapters.alignment_engine import AlignInput, align, consensus_of, star_merge, pairwise_stats
from adapters.gisaid_parser import parse_and_validate
from adapters.host_normalizer import normalize_host
from adapters.ncbi_adapter import build_query, normalize_date, parse_genpept
from config import settings
from routers.profiles import load_default_profiles
from storage import sanitize_filename


# ----------------------------------------------------------------- host normalizer
@pytest.mark.parametrize("raw, expected, rule", [
    ("pigeon", "Other/Unknown", "unmapped"),          # 이전: 'pig' 부분일치 → Swine
    ("laboratory strain", "Lab/Recombinant", "default"),  # 이전: 'rat' 부분일치 → Rodent
    ("dairy goat", "Other/Unknown", "unmapped"),      # 이전: 'air' 부분일치 → Environment
    ("cattle egret", "Avian-Wild", "default"),        # 긴 구 우선
    ("Dairy-Cattle", "Bovine", "default"),
    ("Homo sapiens; female", "Human", "default"),
    ("Gallus gallus", "Avian-Domestic", "default"),
    ("domestic duck", "Avian-Domestic", "default"),
    ("Harbor Seal", "Marine Mammal", "default"),
    ("", "Other/Unknown", "empty"),
    (None, "Other/Unknown", "empty"),
    ("mustelid", "Mustelid", "default"),
    ("Camelus dromedarius", "Camelid", "default"),
    ("Bactrian camel", "Camelid", "default"),
    ("Alpaca", "Camelid", "default"),
    ("Llama", "Camelid", "default"),
])
def test_host_normalizer_word_boundaries(raw, expected, rule):
    match = normalize_host(raw)
    assert (match.category, match.rule) == (expected, rule)


def test_host_normalizer_precedence():
    profile = {"camel": "Other/Unknown", "duck": "Avian-Wild"}
    assert normalize_host("Arabian camel", profile).rule == "profile"
    assert normalize_host("duck", profile).category == "Avian-Wild"
    # 수동 보정(manual) > 프로파일 규칙
    assert normalize_host("duck", profile, {"duck": "Avian-Domestic"}) .category == "Avian-Domestic"
    # 표준 카테고리가 아닌 규칙 값은 무시
    assert normalize_host("duck", {"duck": "Waterfowl"}).rule == "unmapped"


# ------------------------------------------------------------------- alignment
REF = "GKTITLEVEPSDTIENVKAKIQDK"


def test_star_alignment_handles_indels_and_partials():
    records = [AlignInput("1", "del", "GKTITLEVEPSDTENVKAKIQDK"),
               AlignInput("2", "ins", "GKTITLEVWWWEPSDTIENVKAKIQDK"),
               AlignInput("3", "partial", "TITLEVEPSDT"),
               AlignInput("4", "nucleotide", "ACGT" * 10),
               AlignInput("5", "mutant", "GKTITLEVEPSDTIENVKAKIQEK")]
    result = align(records, "REF", REF, engine="builtin")
    rows = {a["name"]: a for a in result["alignments"]}
    assert result["engine"] == "builtin-star"
    assert result["reference"]["aligned_sequence"].replace("-", "") == REF
    assert all(len(a["aligned_sequence"]) == result["msa_length"] for a in result["alignments"])
    for rec in records:
        if rec.name in rows:
            assert rows[rec.name]["aligned_sequence"].replace("-", "") == rec.sequence
    assert [e["name"] for e in result["excluded"]] == ["nucleotide"]
    assert rows["ins"]["identity_to_cvv"] == 100.0 and rows["ins"]["coverage"] == 100.0
    assert rows["partial"]["coverage"] < 50
    assert rows["mutant"]["mismatches"] == 1


def test_consensus_excludes_reference():
    mutant = REF[:-2] + "EK"
    result = align([AlignInput("1", "mutant", mutant)], "REF", REF, engine="builtin")
    # 참조가 consensus 계산에 포함되면 동률(D/E)이 되어 'D'가 선택된다
    assert result["consensus"].replace("-", "") == mutant
    assert result["total_sequences"] == 1


def test_consensus_majority_and_gap_rule():
    assert consensus_of(["AC-", "AT-", "GT-"]) == "AT-"
    assert consensus_of(["A--", "A--", "AC-"]) == "A--"


def test_star_merge_requires_full_reference():
    with pytest.raises(ValueError):
        star_merge("ABC", [("AB", "AB")])


def test_pairwise_identity_ignores_terminal_overhang():
    st = pairwise_stats(REF, "XXXXX" + REF)
    assert st.identity == 100.0 and st.coverage == 100.0


# ------------------------------------------------------------------------- NCBI
def test_build_query_from_profile_rules():
    q = build_query({"organism": "Gallus gallus", "extra_terms": ["SCAP[All Fields]"],
                     "protein_name": "sterol regulatory protein", "length_range": [250, 320]},
                    date_from="2024-01-01", date_to="2024-12-31")
    assert q == ('"Gallus gallus"[Organism] AND SCAP[All Fields] AND "sterol regulatory protein"[Protein Name] '
                 'AND 250:320[SLEN] AND 2024/01/01:2024/12/31[PDAT]')
    assert build_query({}, query_override="foo[Title]") == "(foo[Title])"
    with pytest.raises(ValueError):
        build_query({})


@pytest.mark.parametrize("raw, expected", [
    ("28-Mar-2024", "2024-03-28"), ("Dec-2019", "2019-12"), ("2024", "2024"), ("2025-01-07", "2025-01-07"),
    (None, None),
])
def test_normalize_date(raw, expected):
    assert normalize_date(raw) == expected


def test_genpept_fixture_metadata_is_parsed():
    primary_code = load_default_profiles()[0]["code"]
    records = parse_genpept((settings.FIXTURE_DIR / "ncbi" / f"{primary_code}.gp").read_text(encoding="utf-8"))
    assert len(records) >= 5
    assert all(r.host_raw for r in records)
    assert all(r.country and r.collection_date for r in records)
    assert all(70 <= len(r.sequence) <= 600 for r in records)


# ----------------------------------------------------------------------- GISAID
def test_gisaid_fasta_validation_rows():
    content = (
        ">Sample/Korea/1/2024|EPI_ISL_1001|2024-02-01|domestic duck\n" + REF * 3 + "\n"
        ">Sample/Korea/2/2024|EPI_ISL_1002|2024-02-02|Human\n" + REF * 3 + "\n"
        ">nuc|EPI_ISL_1003|2024-02-03|chicken\n" + "ACGT" * 20 + "\n"
    ).encode("utf-8")
    records, report, warnings = parse_and_validate(content, "x.fasta")
    assert report["total_rows"] == 3 and report["valid_rows"] == 2  # 파일 내 중복은 경고만 (커밋 시 1건 적재)
    assert records[0]["accession"] == "EPI_ISL_1001" and records[0]["host_raw"] == "domestic duck"
    assert "중복" in " ".join(records[1]["issues"]) and records[1]["valid"]
    assert not records[2]["valid"]


def test_gisaid_tabular_requires_sequence_column():
    with pytest.raises(ValueError):
        parse_and_validate(b"id,host\n1,human\n", "x.csv")


def test_gisaid_fasta_ambiguous_nucleotide_and_header_formats():
    content = (
        ">A/chicken/Korea/24-1/2024|2024-03-15|HA|2.3.4.4b|A_/_H5N1|EPI_ISL_2001\n" + REF * 3 + "\n"
        ">A/chicken/Korea/24-1/2024|2024-03-15|NA|2.3.4.4b|A_/_H5N1|EPI_ISL_2001\n" + (REF[:-1] + "A") * 3 + "\n"
        ">A/Mandarin_duck/Korea/100/2024|EPI_ISL_2002|A_/_H5N1\n" + REF * 2 + "\n"
        ">A/duck/Korea/99/2024|EPI_ISL_2003|2024-03-20\n" + ("ATGCRYSWKMBDHVN" + "ATGC" * 15) + "\n"
    ).encode("utf-8")
    records, report, _ = parse_and_validate(content, "epiflu.fasta")
    assert report["total_rows"] == 4 and report["valid_rows"] == 3
    assert records[0]["accession"] == "EPI_ISL_2001"
    assert records[0]["host_raw"] == "chicken"
    assert records[0]["country"] == "Korea"
    assert records[0]["metadata"]["segment"] == "HA"
    assert "동일 분리주 ID" in " ".join(records[1]["issues"])
    assert records[2]["host_raw"] == "Mandarin duck"
    assert not records[3]["valid"]
    assert "핵산(DNA/RNA)" in " ".join(records[3]["issues"])


# ---------------------------------------------------------------------- storage
@pytest.mark.parametrize("raw, expected", [
    ("../../../evil.fasta", "evil.fasta"),
    ("..\\..\\win.fasta", "win.fasta"),
    ("my file (1).fasta", "my_file_1_.fasta"),
    ("", "upload"),
])
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected
