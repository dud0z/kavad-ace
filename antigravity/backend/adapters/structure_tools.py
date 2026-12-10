"""
구조 파일 분석/체인 추출 (FR-2-02).

- 실제 구조 파일에서 단백질 체인 목록(잔기 수, 1-letter 서열)을 읽는다 → UI 체인 선택지의 근거.
- 체인 추출 시 체인 부재/빈 결과를 JobError로 실패 처리한다 (빈 PDB를 성공으로 남기지 않음).
- 첫 번째 모델만 사용한다 (NMR 다중 모델 구조 대비).
"""
from pathlib import Path
from typing import Any, Dict, List

from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import MMCIFIO, MMCIFParser, PDBIO, PDBParser, Select
from Bio.PDB.Polypeptide import is_aa

from job_engine import JobError


def load_model(path: Path, fmt: str):
    parser = MMCIFParser(QUIET=True) if fmt == "cif" else PDBParser(QUIET=True)
    try:
        structure = parser.get_structure(path.stem, str(path))
    except Exception as exc:
        raise JobError("STRUCTURE_PARSE_ERROR", f"구조 파일을 해석할 수 없습니다 ({path.name}): {exc}")
    models = list(structure)
    if not models:
        raise JobError("STRUCTURE_PARSE_ERROR", f"구조 파일에 모델이 없습니다: {path.name}")
    return models[0]


def _protein_residues(chain) -> List[Any]:
    return [res for res in chain if is_aa(res, standard=False)]


def chain_sequence(residues: List[Any]) -> str:
    return "".join(protein_letters_3to1_extended.get(res.get_resname().upper(), "X") for res in residues)


def inspect_chains(path: Path, fmt: str) -> List[Dict[str, Any]]:
    """단백질 잔기가 있는 체인만 반환: [{id, residues, atoms, sequence}]"""
    model = load_model(path, fmt)
    chains = []
    for chain in model:
        residues = _protein_residues(chain)
        if not residues:
            continue
        chains.append({
            "id": chain.id,
            "residues": len(residues),
            "atoms": sum(len(r) for r in residues),
            "sequence": chain_sequence(residues),
        })
    return chains


class _ChainSelect(Select):
    def __init__(self, chain_id: str):
        self.chain_id = chain_id

    def accept_model(self, model):
        return model.serial_num == 1 or model.id == 0

    def accept_chain(self, chain):
        return chain.id == self.chain_id

    def accept_residue(self, residue):
        # 표준/변형 아미노산만 유지 (물, 리간드, 이온 제외)
        return is_aa(residue, standard=False)


def extract_chain(path: Path, fmt: str, chain_id: str, out_dir: Path, base_name: str) -> Dict[str, Any]:
    model = load_model(path, fmt)
    available = [c.id for c in model if _protein_residues(c)]
    if chain_id not in available:
        raise JobError("CHAIN_NOT_FOUND",
                       f"체인 '{chain_id}'이(가) 구조에 없습니다. 사용 가능한 단백질 체인: {', '.join(available) or '없음'}")

    residues = _protein_residues(model[chain_id])
    atoms = sum(len(r) for r in residues)
    if atoms == 0:
        raise JobError("CHAIN_EMPTY", f"체인 '{chain_id}'에 추출 가능한 원자가 없습니다.")

    out_dir.mkdir(parents=True, exist_ok=True)
    # PDB 형식은 1글자 체인 ID / 원자 99,999개 제한 → 넘으면 mmCIF로 저장
    use_pdb = len(chain_id) == 1 and atoms < 99999
    out_fmt = "pdb" if use_pdb else "cif"
    out_path = out_dir / f"{base_name}.{out_fmt}"
    writer = PDBIO() if use_pdb else MMCIFIO()
    writer.set_structure(model.get_parent())
    writer.save(str(out_path), select=_ChainSelect(chain_id))

    # 저장 결과 재검증
    written = inspect_chains(out_path, out_fmt)
    if not written or written[0]["atoms"] == 0:
        raise JobError("CHAIN_EMPTY", f"추출 결과 파일에 원자가 없습니다: {out_path.name}")

    return {
        "path": out_path,
        "format": out_fmt,
        "chain_id": chain_id,
        "residues": len(residues),
        "atoms": written[0]["atoms"],
        "sequence": chain_sequence(residues),
    }
