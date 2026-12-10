"""모든 프로파일 및 입력 소스의 외부 구조 예측(ColabFold) 파일 교환·검증."""
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Literal

from Bio.Data.PDBData import protein_letters_3to1, protein_letters_3to1_extended
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import is_aa
from sqlalchemy.orm import Session

from adapters import alignment_engine
from models import AnalysisRun, Artifact, Job, Structure

# 공개 벤치마크용 기본 별칭 (프로파일에 별도 이름이 없을 때 사용)
BENCHMARKS = {
    "PDB:1UBQ:A": ("사람 유비퀴틴 · 1UBQ A", "233b4b0b8c4616095bc3249f9375fc345d32af7deaef07117d0383c51d6f19aa"),
    "PDB:7LKH:A": ("닭 SCAP 공개 체인 · 7LKH A", "74a814bf67db12bb37920044e01895ebd0652b48501d9b80bfbeb533312d8d7d"),
}
MAX_FILE_BYTES = 5 * 1024 * 1024
STANDARD_AA = set(protein_letters_3to1.values())
SequenceSource = Literal["profile_cvv", "representative_chain", "consensus", "custom"]


def _clean_standard_protein(raw: str) -> str:
    seq = alignment_engine.clean_sequence(raw)
    if len(seq) < 10:
        raise ValueError("외부 실행 입력 서열은 최소 10개 이상의 아미노산이어야 합니다.")
    invalid = set(seq) - STANDARD_AA
    if invalid:
        raise ValueError(f"ColabFold 입력은 표준 20종 아미노산만 허용합니다 (비표준 문자: {''.join(sorted(invalid))}).")
    return seq


def _source_url(accession: str) -> str | None:
    if not accession:
        return None
    if accession.startswith("PDB:"):
        parts = accession.split(":")
        if len(parts) >= 2 and parts[1]:
            return f"https://www.rcsb.org/structure/{parts[1]}"
    return f"https://www.ncbi.nlm.nih.gov/protein/{accession}"


def _profile_cvv_option(run: AnalysisRun) -> dict[str, Any]:
    snap = run.profile_snapshot_json or {}
    reference = snap.get("cvv_config") or {}
    accession = str(reference.get("accession") or "").strip()
    raw_seq = str(reference.get("sequence") or "").strip()
    bench = BENCHMARKS.get(accession)
    label = str(reference.get("name") or (bench[0] if bench else "") or snap.get("name") or accession or "기준 서열 (CVV)").strip()
    if not raw_seq:
        return {
            "id": "profile_cvv",
            "title": "기준 서열 (CVV)",
            "available": False,
            "reason": "이 분석 프로파일에 기준(CVV) 서열이 등록되어 있지 않습니다.",
        }
    try:
        seq = _clean_standard_protein(raw_seq)
    except ValueError as exc:
        return {"id": "profile_cvv", "title": "기준 서열 (CVV)", "available": False, "reason": str(exc)}
    digest = hashlib.sha256(seq.encode()).hexdigest()
    return {
        "id": "profile_cvv",
        "title": "기준 서열 (CVV)",
        "available": True,
        "label": label,
        "accession": accession or f"CVV-RUN-{run.id}",
        "sequence": seq,
        "sequence_sha256": digest,
        "num_residues": len(seq),
        "source_url": _source_url(accession),
    }


def _representative_chain_option(db: Session | None, run: AnalysisRun) -> dict[str, Any]:
    if db is None:
        return {
            "id": "representative_chain",
            "title": "실험 대표 체인",
            "available": False,
            "reason": "실험 구조 모듈에서 승인·추출된 대표 구조 체인이 없습니다.",
        }
    rep = db.query(Structure).filter(Structure.run_id == run.id, Structure.is_representative.is_(True)).first()
    if not rep:
        return {
            "id": "representative_chain",
            "title": "실험 대표 체인",
            "available": False,
            "reason": "실험 구조 모듈에서 승인된 대표 구조가 없습니다.",
        }
    extracted = (rep.metadata_json or {}).get("extracted") or {}
    raw_seq = str(extracted.get("sequence") or "").strip()
    if not raw_seq and rep.artifact_path and Path(rep.artifact_path).exists():
        try:
            structure = PDBParser(QUIET=True).get_structure("rep", rep.artifact_path)
            chain = structure[0][rep.chain_id] if rep.chain_id and rep.chain_id in structure[0] else next(iter(structure[0]), None)
            if chain is not None:
                residues = [row for row in chain if is_aa(row, standard=False)]
                raw_seq = "".join(protein_letters_3to1_extended.get(row.resname.strip().upper(), "X") for row in residues)
        except Exception:
            raw_seq = ""
    if not raw_seq:
        return {
            "id": "representative_chain",
            "title": "실험 대표 체인",
            "available": False,
            "reason": "대표 구조의 체인 추출이 아직 완료되지 않았습니다.",
        }
    try:
        seq = _clean_standard_protein(raw_seq)
    except ValueError as exc:
        return {"id": "representative_chain", "title": "실험 대표 체인", "available": False, "reason": str(exc)}
    chain_id = rep.chain_id or extracted.get("chain_id") or "A"
    accession = f"PDB:{rep.pdb_id}:{chain_id}"
    return {
        "id": "representative_chain",
        "title": "실험 대표 체인",
        "available": True,
        "label": f"대표 구조 {rep.pdb_id} 체인 {chain_id}",
        "accession": accession,
        "sequence": seq,
        "sequence_sha256": hashlib.sha256(seq.encode()).hexdigest(),
        "num_residues": len(seq),
        "source_url": f"https://www.rcsb.org/structure/{rep.pdb_id}",
    }


def _consensus_option(db: Session | None, run: AnalysisRun) -> dict[str, Any]:
    latest_align_job_id = (run.parameters_json or {}).get("latest_alignment_job")
    if db is None or not latest_align_job_id:
        return {
            "id": "consensus",
            "title": "MSA 합의 서열",
            "available": False,
            "reason": "서열 · 정렬 모듈에서 완료된 다중 서열 정렬(MSA) 결과가 없습니다.",
        }
    raw_seq = ""
    art = (
        db.query(Artifact)
        .join(Job, Artifact.job_id == Job.id)
        .filter(Job.run_id == run.id, Artifact.job_id == latest_align_job_id, Artifact.type == "ALIGNMENT_JSON")
        .first()
    )
    if art and art.restricted is not False:
        return {
            "id": "consensus",
            "title": "MSA 합의 서열",
            "available": False,
            "reason": "GISAID(반출 제한) 서열이 포함된 정렬 합의 서열은 외부로 내보낼 수 없습니다 (SEC-05).",
        }
    if art and Path(art.path).exists():
        try:
            data = json.loads(Path(art.path).read_text(encoding="utf-8"))
            if data.get("contains_restricted") or data.get("restricted"):
                return {
                    "id": "consensus",
                    "title": "MSA 합의 서열",
                    "available": False,
                    "reason": "GISAID(반출 제한) 서열이 포함된 정렬 합의 서열은 외부로 내보낼 수 없습니다 (SEC-05).",
                }
            raw_seq = str(data.get("consensus") or "").replace("-", "").strip()
        except Exception:
            raw_seq = ""
    if not raw_seq:
        job = db.get(Job, latest_align_job_id)
        if job and job.result_json:
            if job.result_json.get("restricted"):
                return {
                    "id": "consensus",
                    "title": "MSA 합의 서열",
                    "available": False,
                    "reason": "GISAID(반출 제한) 서열이 포함된 정렬 합의 서열은 외부로 내보낼 수 없습니다 (SEC-05).",
                }
            raw_seq = str(job.result_json.get("consensus") or "").replace("-", "").strip()
    if not raw_seq:
        return {
            "id": "consensus",
            "title": "MSA 합의 서열",
            "available": False,
            "reason": "저장된 MSA 합의 서열을 읽을 수 없습니다.",
        }
    try:
        seq = _clean_standard_protein(raw_seq)
    except ValueError as exc:
        return {"id": "consensus", "title": "MSA 합의 서열", "available": False, "reason": str(exc)}
    code = (run.profile_snapshot_json or {}).get("code") or f"RUN{run.id}"
    return {
        "id": "consensus",
        "title": "MSA 합의 서열",
        "available": True,
        "label": f"{code} MSA 합의(Consensus) 서열",
        "accession": f"CONSENSUS:{code}:RUN{run.id}",
        "sequence": seq,
        "sequence_sha256": hashlib.sha256(seq.encode()).hexdigest(),
        "num_residues": len(seq),
        "source_url": None,
    }


def list_export_sources(run: AnalysisRun, db: Session | None = None) -> list[dict[str, Any]]:
    options = [
        _profile_cvv_option(run),
        _representative_chain_option(db, run),
        _consensus_option(db, run),
        {
            "id": "custom",
            "title": "직접 입력",
            "available": True,
            "label": "사용자 직접 입력 서열",
            "accession": f"CUSTOM:RUN{run.id}",
            "num_residues": None,
            "sequence_sha256": None,
            "source_url": None,
        },
    ]
    return options


def resolve_export_input(
    run: AnalysisRun,
    db: Session | None = None,
    sequence_source: SequenceSource = "profile_cvv",
    custom_sequence: str | None = None,
    custom_label: str | None = None,
) -> dict[str, Any]:
    if sequence_source == "custom":
        if not custom_sequence or not custom_sequence.strip():
            raise ValueError("직접 입력할 아미노산 서열을 입력해주세요.")
        seq = _clean_standard_protein(custom_sequence)
        digest = hashlib.sha256(seq.encode()).hexdigest()
        label = (custom_label or "").strip() or f"사용자 직접 입력 ({len(seq)} aa)"
        return {
            "sequence_source": "custom",
            "accession": f"CUSTOM:{digest[:12].upper()}",
            "sequence": seq,
            "sequence_sha256": digest,
            "label": label,
            "num_residues": len(seq),
            "source_url": None,
        }

    option_map = {
        "profile_cvv": lambda: _profile_cvv_option(run),
        "representative_chain": lambda: _representative_chain_option(db, run),
        "consensus": lambda: _consensus_option(db, run),
    }
    builder = option_map.get(sequence_source)
    if builder is None:
        raise ValueError(f"지원하지 않는 입력 소스입니다: {sequence_source}")
    chosen = builder()
    if not chosen.get("available"):
        raise ValueError(chosen.get("reason") or "선택한 입력 소스를 사용할 수 없습니다.")
    return {
        "sequence_source": sequence_source,
        "accession": chosen["accession"],
        "sequence": chosen["sequence"],
        "sequence_sha256": chosen["sequence_sha256"],
        "label": chosen["label"],
        "num_residues": chosen["num_residues"],
        "source_url": chosen.get("source_url"),
    }


def benchmark_input(run: AnalysisRun, db: Session | None = None) -> dict[str, Any]:
    """기본 내보내기 입력 정보(프로파일 CVV 우선, 없으면 대표 체인·합의 서열 순)."""
    for source_id in ("profile_cvv", "representative_chain", "consensus"):
        try:
            return resolve_export_input(run, db=db, sequence_source=source_id)
        except ValueError:
            continue
    raise ValueError("이 분석에 등록된 기준(CVV)·대표 체인·합의 서열이 없습니다. 직접 입력으로 내보내기를 사용할 수 있습니다.")


def validate_result(pdb_bytes: bytes, scores_bytes: bytes, expected_hash: str) -> dict:
    if not pdb_bytes or not scores_bytes or max(len(pdb_bytes), len(scores_bytes)) > MAX_FILE_BYTES:
        raise ValueError("비어 있지 않은 PDB·JSON 파일을 각각 5MB 이내로 선택해주세요.")
    try:
        def reject_constant(value):
            raise ValueError("유한한 수만 허용합니다.")
        scores = json.loads(scores_bytes.decode("utf-8"), parse_constant=reject_constant)
        structure = PDBParser(QUIET=True, PERMISSIVE=False).get_structure("external", io.StringIO(pdb_bytes.decode("utf-8")))
        if len(structure) != 1:
            raise ValueError("단일 모델 PDB가 필요합니다.")
        chains = [chain for chain in structure[0] if any(is_aa(row, standard=True) for row in chain)]
        if len(chains) != 1:
            raise ValueError("단일 단백질 체인 PDB가 필요합니다.")
        chain = chains[0]
        if any(is_aa(row, standard=False) and not is_aa(row, standard=True) for row in chain):
            raise ValueError("표준 아미노산으로 구성된 구조 결과가 필요합니다.")
        residues = [row for row in chain if is_aa(row, standard=True)]
        sequence = "".join(protein_letters_3to1[row.resname] for row in residues)
        if hashlib.sha256(sequence.encode()).hexdigest() != expected_hash:
            raise ValueError("PDB의 잔기 서열이 선택한 내보내기 입력 서열과 일치하지 않습니다.")
        if any(not math.isfinite(float(value)) for row in residues for atom in row for value in atom.coord):
            raise ValueError("PDB 좌표에 유효하지 않은 수가 있습니다.")
        plddt = scores.get("plddt")
        if not isinstance(plddt, list) or len(plddt) != len(residues):
            raise ValueError("점수 JSON의 plddt 배열과 PDB 잔기 수가 다릅니다.")
        def number(value, minimum, maximum):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError("점수에 범위를 벗어나거나 유효하지 않은 수가 있습니다.")
            return float(value)
        plddt = [number(value, 0, 100) for value in plddt]
        if any("CA" not in row or abs(number(float(row["CA"].bfactor), 0, 100) - score) > 0.11 for row, score in zip(residues, plddt, strict=True)):
            raise ValueError("PDB B-factor와 JSON pLDDT가 다릅니다. 같은 모델의 파일을 선택해주세요.")
        ptm = number(scores["ptm"], 0, 1) if scores.get("ptm") is not None else None
        pae = scores.get("pae")
        max_pae = None
        if pae is not None:
            if not isinstance(pae, list) or len(pae) != len(residues) or any(not isinstance(row, list) or len(row) != len(residues) for row in pae):
                raise ValueError("PAE 배열의 크기가 잔기 수와 맞지 않습니다.")
            max_pae = max(number(value, 0, 100) for row in pae for value in row)
        elif scores.get("max_pae") is not None:
            max_pae = number(scores["max_pae"], 0, 100)
        coordinates = [{"chain": chain.id, "residue_number": row.id[1], "insertion_code": row.id[2].strip(), "plddt": score}
                       for row, score in zip(residues, plddt, strict=True)]
        return {"plddt": plddt, "plddt_coordinates": coordinates, "ptm": ptm, "max_pae": max_pae,
                "mean_plddt": sum(plddt) / len(plddt), "num_residues": len(plddt), "chain_id": chain.id}
    except ValueError:
        raise
    except Exception:
        raise ValueError("PDB·점수 JSON을 읽을 수 없습니다. 같은 모델의 원본 파일을 확인해주세요.") from None
