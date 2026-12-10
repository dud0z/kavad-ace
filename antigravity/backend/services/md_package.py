"""서버의 Real MD 구현을 포함하는 독립 실행 스크립트와 ZIP 작성."""
import argparse
import hashlib
import inspect
import json
import math
import zipfile
from pathlib import Path
from typing import Optional

from adapters import md_simulator
from adapters.md_simulator import RealMdSimulator, _read_ca_residues
from adapters.md_protocol import PROTOCOL_FIELDS, PROTOCOL_DEFAULTS, MAX_MD_FRAMES, validate_protocol, protocol_steps, protocol_plan


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="내보낸 PDB의 OpenMM 분자동역학(MD) 실행 및 RMSD·RMSF 계산")
    parser.add_argument("--input", type=Path, default=Path("input.pdb"), help="입력 PDB 경로")
    parser.add_argument("--manifest", type=Path, help="내보내기 manifest.json 경로")
    parser.add_argument("--ns", type=float, help="실행 시간(ns), 기본값은 manifest의 권장값")
    parser.add_argument("--temperature-k", type=float, help="온도(K), 기본값은 manifest의 권장값")
    parser.add_argument("--platform", choices=("auto", "CPU", "CUDA", "OpenCL", "HIP", "Metal"), help="실행 플랫폼, 기본값은 manifest의 권장값")
    parser.add_argument("--out-dir", type=Path, default=Path("."), help="결과를 저장할 폴더")
    for key, spec in PROTOCOL_FIELDS.items():
        parser.add_argument("--" + key.replace("_", "-"), type=int if spec.get("integer") else float, help=spec["label"] + " (생략 시 manifest 설정)")
    args = parser.parse_args(argv)
    try:
        manifest_path = args.manifest or args.input.parent / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        digest = hashlib.sha256(args.input.read_bytes()).hexdigest()
        if manifest.get("format") != "kavad-external-md-v1" or digest != manifest.get("pdb_sha256"):
            raise ValueError("입력 PDB가 내보내기 패키지의 원본과 일치하지 않습니다.")
        residues = _read_ca_residues(args.input)
        if residues != manifest.get("residue_coordinates") or len(residues) != manifest.get("num_residues"):
            raise ValueError("입력 PDB의 잔기 좌표가 내보내기 기록과 다릅니다.")
        recommended = manifest["recommended_parameters"]
        duration = args.ns if args.ns is not None else recommended["duration_ns"]
        temperature = args.temperature_k if args.temperature_k is not None else recommended["temperature_k"]
        if not math.isfinite(duration) or not 0.01 <= duration <= 100:
            raise ValueError("실행 시간은 0.01~100ns 범위여야 합니다.")
        if not math.isfinite(temperature) or temperature <= 0:
            raise ValueError("온도는 유한한 양수여야 합니다.")
        protocol = validate_protocol(recommended.get("protocol"), legacy="protocol" not in recommended)
        protocol.update({key: getattr(args, key) for key in PROTOCOL_FIELDS if getattr(args, key) is not None})
        protocol = validate_protocol(protocol)
        plan = protocol_plan(protocol, duration)
        result = RealMdSimulator().simulate(
            args.input, args.out_dir, steps=plan["steps"],
            timestep_fs=protocol["timestep_fs"], temperature_k=temperature,
            report_interval=protocol["report_interval"], protocol=protocol, log_callback=print,
            compute_platform=args.platform or recommended.get("compute_platform", "auto"),
        )
        summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
        summary.update(exchange_id=manifest["exchange_id"], pdb_sha256=digest,
                       num_residues=len(residues), chain_id=manifest["chain_id"],
                       structure_id=manifest["structure_id"], structure_source=manifest["structure_source"],
                       log_sha256=hashlib.sha256(result.log_csv_path.read_bytes()).hexdigest())
        result.summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print(f"완료: {result.summary_path}, {result.log_csv_path}")
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        parser.error(str(exc))


def runner_script() -> str:
    # 실제 어댑터의 필요한 정의만 포함한다. config·DB·Mock fixture 없이 실행된다.
    header = '''"""OpenMM 외부 실행 스크립트. 의존성: openmm, pdbfixer, mdtraj, biopython."""
import argparse
import hashlib
import importlib
import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import is_aa
'''
    definitions = (
        validate_protocol, protocol_steps, protocol_plan,
        md_simulator.MdSimulationResult, md_simulator._read_ca_residues,
        md_simulator._validate_parameters, md_simulator._frame_steps, md_simulator._save_result,
        md_simulator.MdSimulator, md_simulator._MdControl, md_simulator._load_real_dependencies,
        md_simulator._map_atom_indices, md_simulator._analyse_trajectory, md_simulator._create_md_simulation, md_simulator.RealMdSimulator,
        main,
    )
    constants = (f"\nDEFAULT_STEPS = {md_simulator.DEFAULT_STEPS}\n"
                 f"DEFAULT_REPORT_INTERVAL = {md_simulator.DEFAULT_REPORT_INTERVAL}\n"
                 f"MD_COMPUTE_PLATFORMS = {md_simulator.MD_COMPUTE_PLATFORMS!r}\n"
                 f"PROTOCOL_FIELDS = {PROTOCOL_FIELDS!r}\n"
                 f"PROTOCOL_DEFAULTS = {PROTOCOL_DEFAULTS!r}\n"
                 f"MAX_MD_FRAMES = {MAX_MD_FRAMES!r}\n"
                 f"_RESIDUE_FIELDS = {md_simulator._RESIDUE_FIELDS!r}\n\n")
    return header + constants + "\n\n".join(inspect.getsource(item) for item in definitions) + '\n\nif __name__ == "__main__":\n    main()\n'


def write_package(path: Path, pdb_bytes: bytes, manifest: dict) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("input.pdb", pdb_bytes)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))
        archive.writestr("run_openmm.py", runner_script())
        archive.writestr(
            "사용안내.txt",
            "외부 OpenMM 분자동역학(MD) 실행 패키지\n\n"
            "1. ZIP을 풀고 의존성을 설치합니다.\n"
            "   필요한 패키지: openmm, pdbfixer, mdtraj, biopython. 설치는 인터넷 연결이 필요합니다.\n"
            "   아래 A(pip) 또는 B(conda) 중 한 방법을 선택하고, 설치한 환경에서 실행하세요.\n\n"
            "   A. Python + pip (Python 3.12 환경에서 검증)\n"
            "      일반 PC·서버에서는 가상환경을 만든 뒤 활성화합니다.\n"
            "      python -m venv .venv\n"
            "      Linux/macOS: source .venv/bin/activate\n"
            "      Windows PowerShell: .\\.venv\\Scripts\\Activate.ps1\n"
            "      Windows 명령 프롬프트: .venv\\Scripts\\activate.bat\n"
            "      python -m pip install --upgrade pip\n"
            "      NVIDIA GPU용(CUDA 12, 호환되는 드라이버 필요):\n"
            '      python -m pip install "openmm[cuda12]" pdbfixer mdtraj biopython\n'
            "      CPU/OpenCL용(CUDA 추가 패키지 없이 설치):\n"
            "      python -m pip install openmm pdbfixer mdtraj biopython\n\n"
            "      Google Colab에서는 GPU 런타임을 선택하고, 가상환경 생성 대신 코드 셀에서 실행합니다:\n"
            '      %pip install "openmm[cuda12]" pdbfixer mdtraj biopython\n'
            "      아래의 python 명령은 Colab 코드 셀에서 !python으로 실행하세요.\n\n"
            "   B. conda (Miniconda/Anaconda가 설치된 터미널)\n"
            "      conda create -n kavad-md -c conda-forge python=3.12 openmm pdbfixer mdtraj biopython\n"
            "      conda activate kavad-md\n"
            "      conda 방식은 GPU 드라이버에 맞는 OpenMM/CUDA 패키지를 선택합니다.\n\n"
            "2. 설치 및 GPU 사용 가능 여부를 확인합니다.\n"
            '   python -c "import openmm, pdbfixer, mdtraj, Bio; print(\'MD dependencies OK\')"\n'
            "   python -m openmm.testInstallation\n"
            "   NVIDIA 환경에서는 nvidia-smi로 드라이버와 GPU 노출도 확인하세요.\n"
            "   pip/conda는 호스트 NVIDIA 드라이버를 설치하지 않습니다. Docker·WSL에서는 GPU 연결 설정도 필요합니다.\n"
            "   auto는 CPU를 선택할 수 있습니다. GPU 실행을 확인하려면 CUDA 검사가 성공한 후 --platform CUDA를 지정하세요.\n"
            "   실제 사용 플랫폼은 실행 로그와 md_summary.json의 execution.platform에 기록됩니다.\n\n"
            "3. 압축을 푼 폴더에서 실행합니다.\n"
            "   NVIDIA GPU: python run_openmm.py --input input.pdb --platform CUDA\n"
            "   CPU: python run_openmm.py --input input.pdb --platform CPU\n"
            "   실행 시간을 변경하는 예: python run_openmm.py --input input.pdb --platform CUDA --ns 10\n"
            "   --ns를 생략하면 manifest.json에 기록된 권장 실행 시간을 사용합니다.\n"
            "   고급 설정은 manifest.json의 recommended_parameters.protocol에 기록됩니다. --help에서 항목별 변경 옵션을 확인하세요.\n"
            "   NVT → NPT 평형화 후 본 계산을 시작합니다. 평형화 시간 0은 해당 단계를 생략합니다.\n"
            "   NPT 평형화를 사용하면 본 계산에도 압력 조절을 유지합니다. 본 계산 시간은 평형화 시간을 포함하지 않습니다.\n"
            "   RMSD·RMSF와 로그 시간 0은 평형화 후 본 계산의 첫 프레임입니다. 기본 시간만으로 평형화 완료를 보장하지 않습니다.\n"
            "   --platform CPU 또는 --platform CUDA 등으로 플랫폼을 지정할 수 있습니다. 기본 auto는 OpenMM이 선택합니다.\n"
            "   지정한 플랫폼을 사용할 수 없으면 실패하며 다른 플랫폼으로 자동 변경하지 않습니다.\n"
            "4. 생성된 md_summary.json과 md_state_log.csv를 같은 내보내기 기록에 가져옵니다.\n"
            "   traj.dcd와 md_system.cif는 외부 서버에서 궤적 확인에 사용할 수 있습니다.\n"
            "   RMSD/RMSF 분석은 원본 잔기의 backbone·CA 원자만 메모리에 읽고 모든 저장 프레임을 사용합니다.\n"
            "   계산 조건·저장 간격과 용매·이온을 포함한 원본 traj.dcd는 유지됩니다. 원본 궤적의 디스크 공간은 별도로 필요합니다.\n"
            "   프레임별 실제 시각은 md_state_log.csv 또는 md_summary.json의 time_ps를 사용합니다.\n"
            "5. input.pdb와 manifest.json의 입력 식별 정보를 변경하지 마세요.\n"
            "의존성 누락이나 계산 오류 발생 시 실행이 즉시 중단됩니다. 자동 설치나 Mock 전환은 수행하지 않습니다.\n"
            "설치 오류가 나면 python -m pip --version으로 설치 대상 환경을 확인하고 아래 공식 안내를 참고하세요.\n\n"
            "공식 설치 안내:\n"
            "OpenMM: https://docs.openmm.org/latest/userguide/application/01_getting_started.html\n"
            "PDBFixer: https://github.com/openmm/pdbfixer\n"
            "MDTraj: https://mdtraj.readthedocs.io/en/latest/installation.html\n",
        )
