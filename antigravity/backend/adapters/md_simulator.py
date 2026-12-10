"""공개 단백질 PDB용 MD 어댑터와 UI 검증용 합성 fixture.

real 모드는 선택 의존성이 없거나 실행이 실패하면 그대로 실패한다.
mock의 수치는 물리적 계산 결과가 아니며, fixture 밖의 요청은 자리표시자로 표시한다.
"""
import csv
import hashlib
import importlib
import json
import math
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import is_aa

from config import settings
from adapters.md_protocol import validate_protocol, protocol_plan

DEFAULT_STEPS = 50_000
DEFAULT_REPORT_INTERVAL = 1_000
MD_COMPUTE_PLATFORMS = ("auto", "CPU", "Reference", "CUDA", "OpenCL", "HIP", "Metal")
_RESIDUE_FIELDS = ("chain", "residue_number", "insertion_code", "residue")


@dataclass
class MdSimulationResult:
    summary_path: Path
    log_csv_path: Path
    trajectory_path: Optional[Path]
    duration_ns: float
    mean_rmsd_angstrom: float
    final_rmsd_angstrom: float
    mean_rmsf_angstrom: float
    rmsd_series: list[dict]
    rmsf_per_residue: list[dict]
    timestep_fs: float = 2.0
    temperature_k: float = 300.0
    mode: str = "mock"
    is_placeholder: bool = False


def _read_ca_residues(path: Path) -> list[dict]:
    """첫 모델의 CA 잔기를 읽고 원본 좌표계 식별자를 보존한다."""
    if not path.is_file():
        raise FileNotFoundError(f"입력 PDB를 찾을 수 없습니다: {path}")
    try:
        structure = PDBParser(QUIET=True, PERMISSIVE=False).get_structure("md", str(path))
        model = next(structure.get_models())
    except Exception as exc:
        raise ValueError(f"입력 PDB를 해석할 수 없습니다: {path.name}") from exc
    residues: list[dict] = []
    seen = set()
    for chain in model:
        for residue in chain:
            if "CA" not in residue or not (is_aa(residue) or residue.resname == "UNK"):
                continue
            if not all(math.isfinite(float(value)) for value in residue["CA"].coord):
                raise ValueError("입력 PDB의 CA 좌표는 유한한 수여야 합니다.")
            key = (chain.id.strip(), residue.id[1], residue.id[2].strip())
            if key in seen:
                raise ValueError(f"입력 PDB에 중복 잔기 식별자가 있습니다: {key}")
            seen.add(key)
            residues.append(dict(zip(_RESIDUE_FIELDS, (*key, protein_letters_3to1_extended.get(residue.resname, "X")))))
    if not residues:
        raise ValueError("입력 PDB에 단백질 C-alpha(CA) 잔기가 없습니다.")
    return residues


def _validate_parameters(steps: int, timestep_fs: float, temperature_k: float, report_interval: int, compute_platform: str = "auto") -> None:
    if compute_platform not in MD_COMPUTE_PLATFORMS:
        raise ValueError("지원하지 않는 MD 실행 플랫폼입니다.")
    for name, value in (("steps", steps), ("report_interval", report_interval)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name}는 양의 정수여야 합니다.")
    for name, real_value in (("timestep_fs", timestep_fs), ("temperature_k", temperature_k)):
        if isinstance(real_value, bool) or not math.isfinite(real_value) or real_value <= 0:
            raise ValueError(f"{name}는 유한한 양수여야 합니다.")


def _frame_steps(steps: int, report_interval: int) -> list[int]:
    frames = list(range(0, steps + 1, report_interval))
    if frames[-1] != steps:
        frames.append(steps)
    return frames


def _save_result(
    out_dir: Path, *, steps: int, timestep_fs: float, temperature_k: float,
    rmsd_series: list[dict], rmsf_per_residue: list[dict], mode: str,
    is_placeholder: bool, metadata: dict,
) -> MdSimulationResult:
    result = MdSimulationResult(
        summary_path=out_dir / "md_summary.json",
        log_csv_path=out_dir / "md_state_log.csv",
        trajectory_path=out_dir / "traj.dcd" if mode == "real" else None,
        duration_ns=steps * timestep_fs / 1_000_000,
        timestep_fs=float(timestep_fs), temperature_k=float(temperature_k),
        mean_rmsd_angstrom=sum(row["rmsd_angstrom"] for row in rmsd_series) / len(rmsd_series),
        final_rmsd_angstrom=rmsd_series[-1]["rmsd_angstrom"],
        mean_rmsf_angstrom=sum(row["rmsf_angstrom"] for row in rmsf_per_residue) / len(rmsf_per_residue),
        rmsd_series=rmsd_series, rmsf_per_residue=rmsf_per_residue,
        mode=mode, is_placeholder=is_placeholder,
    )
    data = asdict(result)
    # JSON은 디렉터리를 옮겨도 유효하도록 산출물의 파일명만 기록한다.
    for key in ("summary_path", "log_csv_path", "trajectory_path"):
        data[key] = data[key].name if data[key] is not None else None
    data.update(metadata, steps=steps)
    result.summary_path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result


class MdSimulator:
    def __init__(self, mode: str = "mock"):
        self.mode = mode

    def simulate(
        self, input_pdb_path: Path, out_dir: Path, steps: int = DEFAULT_STEPS,
        timestep_fs: float = 2.0, temperature_k: float = 300.0,
        report_interval: int = DEFAULT_REPORT_INTERVAL,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, str, Optional[int]], None]] = None,
        cancel_callback: Optional[Callable[[], None]] = None,
        compute_platform: str = "auto",
        execution_callback: Optional[Callable[[dict], None]] = None,
        protocol: Optional[dict] = None,
    ) -> MdSimulationResult:
        raise NotImplementedError


class _MdControl:
    """서버 작업과 독립 실행 모두에서 단계 보고·협력적 취소를 지원한다."""

    def __init__(self, progress_callback, cancel_callback):
        self.progress_callback = progress_callback
        self.cancel_callback = cancel_callback

    def check(self) -> None:
        if self.cancel_callback:
            self.cancel_callback()

    def report(self, percent: int, stage: str, completed_steps: Optional[int] = None) -> None:
        self.check()
        if self.progress_callback:
            self.progress_callback(percent, stage, completed_steps)


class MockMdSimulator(MdSimulator):
    def __init__(self):
        super().__init__(mode="mock")
        self.fixture_dir = settings.FIXTURE_DIR / "md"

    def simulate(
        self, input_pdb_path: Path, out_dir: Path, steps: int = DEFAULT_STEPS,
        timestep_fs: float = 2.0, temperature_k: float = 300.0,
        report_interval: int = DEFAULT_REPORT_INTERVAL,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, str, Optional[int]], None]] = None,
        cancel_callback: Optional[Callable[[], None]] = None,
        compute_platform: str = "auto",
        execution_callback: Optional[Callable[[dict], None]] = None,
        protocol: Optional[dict] = None,
    ) -> MdSimulationResult:
        protocol = validate_protocol({"timestep_fs": timestep_fs, "report_interval": report_interval, **(protocol or {})}, legacy=protocol is None)
        timestep_fs, report_interval = protocol["timestep_fs"], protocol["report_interval"]
        _validate_parameters(steps, timestep_fs, temperature_k, report_interval, compute_platform)
        plan = protocol_plan(protocol, steps * timestep_fs / 1_000_000)
        control = _MdControl(progress_callback, cancel_callback)
        control.report(0, "Mock 입력 구조 확인")
        execution = {"requested_platform": compute_platform, "platform": "Mock", "device_type": "none", "properties": {}}
        if execution_callback:
            execution_callback(execution)
        input_pdb_path, out_dir = Path(input_pdb_path), Path(out_dir)
        residues = _read_ca_residues(input_pdb_path)
        fixture = None
        fixture_log = None
        for summary_path in sorted(self.fixture_dir.glob("*/*_md_summary.json")):
            control.check()
            if not summary_path.is_file():
                continue
            # 서로 다른 실행의 요약과 로그가 섞이지 않도록 같은 접두사의 파일만 짝짓는다.
            logs = {path.name: path for path in summary_path.parent.glob("*_state_log.csv") if path.is_file()}
            log_path = logs.get(summary_path.name.removesuffix("_md_summary.json") + "_state_log.csv")
            if log_path is None:
                continue
            candidate = json.loads(summary_path.read_text(encoding="utf-8"))
            fixture_residues = [{key: row[key] for key in _RESIDUE_FIELDS} for row in candidate["rmsf_per_residue"]]
            if protocol == validate_protocol(candidate.get("protocol"), legacy=True) and residues == fixture_residues and (
                steps, timestep_fs, temperature_k, report_interval
            ) == (candidate["steps"], candidate["timestep_fs"], candidate["temperature_k"], candidate["report_interval"]):
                fixture, fixture_log = candidate, log_path
                break
        matches = fixture is not None and fixture_log is not None
        out_dir.mkdir(parents=True, exist_ok=True)
        frames = _frame_steps(steps, report_interval)
        control.report(30, "Mock 예시 데이터 준비")
        if fixture is not None and fixture_log is not None:
            series, rmsf = fixture["rmsd_series"], fixture["rmsf_per_residue"]
            shutil.copyfile(fixture_log, out_dir / "md_state_log.csv")
        else:
            # 입력 내용과 실행 조건의 해시로 재현 가능한 UI 검증값을 만든다.
            seed = hashlib.sha256(input_pdb_path.read_bytes() + json.dumps(
                [steps, float(timestep_fs), float(temperature_k), report_interval, protocol]
            ).encode()).hexdigest()

            generated = 0

            def value(label: str) -> float:
                nonlocal generated
                generated += 1
                if generated % 1000 == 0:
                    control.check()
                return int(hashlib.sha256(f"{seed}:{label}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF

            series = [
                {"time_ps": step * timestep_fs / 1000,
                 "rmsd_angstrom": 0.0 if step == 0 else round((0.5 + value(f"frame:{step}")) * math.sqrt(step / steps), 6)}
                for step in frames
            ]
            rmsf = [{**row, "rmsf_angstrom": round(0.2 + 1.6 * value(json.dumps(row, sort_keys=True)), 6)} for row in residues]
            with (out_dir / "md_state_log.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["step", "time_ps", "potential_energy_kj_mol", "temperature_k"])
                for step in frames:
                    writer.writerow([step, step * timestep_fs / 1000, round(-len(residues) * (10 + value(f"energy:{step}")), 6), temperature_k])
        control.report(90, "Mock 요약 파일 저장")
        result = _save_result(
            out_dir, steps=steps, timestep_fs=timestep_fs, temperature_k=temperature_k,
            rmsd_series=series, rmsf_per_residue=rmsf, mode=self.mode, is_placeholder=not matches,
            metadata={"report_interval": report_interval, "frame_steps": frames, "execution": execution,
                      "protocol": protocol, "stage_steps": plan, "protocol_applied": False,
                      "data_source": "합성 UI 검증용 Mock 데이터이며 실제 MD 계산 결과가 아닙니다.",
                      "rmsd_selection": "backbone", "rmsf_selection": "CA"},
        )
        if log_callback:
            log_callback(f"[MOCK] MD 결과 준비 완료 (잔기 {len(residues)}개, 자리표시자: {result.is_placeholder})")
        control.report(100, "Mock 결과 준비 완료", steps)
        return result


def _load_real_dependencies() -> tuple[Any, Any, Any, Any, Any]:
    try:
        openmm = importlib.import_module("openmm")
        pdbfixer = importlib.import_module("pdbfixer")
        mdtraj = importlib.import_module("mdtraj")
        app = importlib.import_module("openmm.app")
        unit = importlib.import_module("openmm.unit")
    except ImportError as exc:
        raise RuntimeError(
            "서버에 분자동역학(MD) 패키지(openmm, pdbfixer, mdtraj)가 설치되어 있지 않습니다. "
            "'외부 GPU · OpenMM 파일 교환'으로 실행 패키지를 내려받아 계산 후 결과를 가져오거나 시스템 관리자에게 문의하세요."
        ) from exc
    return openmm, pdbfixer, mdtraj, app, unit


def _map_atom_indices(topology: Any, residues: list[dict]) -> tuple[list[int], list[int]]:
    """보정·용매화로 원자 순서가 바뀌어도 원본 CA 잔기만 대응시킨다."""
    original = {tuple(row[key] for key in _RESIDUE_FIELDS[:3]): row for row in residues}
    ca_by_key = {}
    backbone = []
    for residue in topology.residues():
        try:
            key = (residue.chain.id.strip(), int(residue.id), residue.insertionCode.strip())
        except ValueError:
            continue
        if key not in original:
            continue
        # 물·이온이 같은 번호를 사용해도 단백질 잔기로 오인하지 않는다.
        code = protein_letters_3to1_extended.get(residue.name, "X")
        if code != original[key]["residue"] or (code == "X" and residue.name != "UNK"):
            continue
        for atom in residue.atoms():
            if atom.name in ("N", "CA", "C", "O"):
                backbone.append(atom.index)
            if atom.name == "CA":
                if key in ca_by_key:
                    raise RuntimeError(f"MD 토폴로지의 CA 잔기 대응이 중복됩니다: {key}")
                ca_by_key[key] = atom.index
    if set(ca_by_key) != set(original):
        raise RuntimeError("MD 토폴로지를 원본 PDB의 CA 잔기와 정확히 대응시킬 수 없습니다.")
    return [ca_by_key[key] for key in original], backbone


def _analyse_trajectory(mdtraj: Any, trajectory_path: Path, topology: Any, residues: list[dict], times_ps: list[float]) -> tuple[list[dict], list[dict]]:
    ca_indices, backbone_indices = _map_atom_indices(topology, residues)
    # 원본 DCD와 모든 프레임을 유지하고 분석에 쓰는 원자만 메모리에 읽는다.
    analysis_indices = sorted(set(backbone_indices) | set(ca_indices))
    analysis_index = {original: selected for selected, original in enumerate(analysis_indices)}
    trajectory = mdtraj.load(str(trajectory_path), top=mdtraj.Topology.from_openmm(topology),
                             atom_indices=analysis_indices)
    backbone_indices = [analysis_index[index] for index in backbone_indices]
    ca_indices = [analysis_index[index] for index in ca_indices]
    if trajectory.n_frames != len(times_ps):
        raise RuntimeError("MD 궤적 프레임 수와 상태 로그의 시간 수가 일치하지 않습니다.")
    # DCD 헤더의 일정 간격 시간 대신 실제 기록 시각을 사용한다(마지막 부분 구간 포함).
    trajectory.time = times_ps
    rmsd = mdtraj.rmsd(trajectory, trajectory, frame=0, atom_indices=backbone_indices)
    trajectory.superpose(trajectory, frame=0, atom_indices=backbone_indices)
    # 첫 프레임과의 편차가 아닌, 정렬한 궤적의 평균 위치에 대한 잔기별 변동이다.
    rmsf = mdtraj.rmsf(trajectory, None, atom_indices=ca_indices)
    if len(rmsd) != len(times_ps) or len(rmsf) != len(residues):
        raise RuntimeError("MD RMSD/RMSF 결과의 크기가 입력과 일치하지 않습니다.")
    if any(not math.isfinite(float(value)) or value < 0 for value in [*rmsd, *rmsf]):
        raise RuntimeError("MD RMSD/RMSF 결과에 유효하지 않은 값이 있습니다.")
    series = [{"time_ps": float(time), "rmsd_angstrom": float(value) * 10} for time, value in zip(times_ps, rmsd)]
    fluctuations = [{**row, "rmsf_angstrom": float(value) * 10} for row, value in zip(residues, rmsf)]
    return series, fluctuations


def _create_md_simulation(app: Any, openmm: Any, topology: Any, system: Any, integrator: Any, requested: str) -> tuple[Any, dict]:
    reserved = os.environ.get("KAVAD_JOB_PLATFORM")
    gpu_uuid = os.environ.get("KAVAD_JOB_GPU_UUID", "")
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    selected = requested
    if reserved is not None:
        from services.resource_runtime import is_physical_gpu_uuid
        if reserved not in ("CPU", "Reference", "CUDA") or requested not in ("auto", reserved):
            raise RuntimeError("MD 요청 플랫폼과 예약된 실행 플랫폼이 일치하지 않습니다.")
        if reserved == "CUDA":
            if not is_physical_gpu_uuid(gpu_uuid) or visible != gpu_uuid:
                raise RuntimeError("예약 GPU UUID와 자식 프로세스의 CUDA 노출 장치가 일치하지 않습니다.")
        elif gpu_uuid or visible != "":
            raise RuntimeError("CPU 실행의 GPU 비노출 환경을 확인할 수 없습니다.")
        selected = reserved
    try:
        if selected == "auto":
            simulation = app.Simulation(topology, system, integrator)
        else:
            platform = openmm.Platform.getPlatformByName(selected)
            if reserved == "CUDA":
                # CUDA_VISIBLE_DEVICES가 예약 UUID 하나만 노출하므로 CUDA의 로컬 장치 0을 고정한다.
                simulation = app.Simulation(topology, system, integrator, platform, {"DeviceIndex": "0"})
            else:
                simulation = app.Simulation(topology, system, integrator, platform)
    except Exception as exc:
        raise RuntimeError(f"MD 실행 플랫폼({requested})을 초기화할 수 없습니다. 설치·드라이버·장치 연결을 확인하세요: {exc}") from exc
    platform = simulation.context.getPlatform()
    name = platform.getName()
    if reserved is not None and name != reserved:
        raise RuntimeError("실제 MD 컨텍스트의 플랫폼이 예약과 일치하지 않습니다.")
    properties = {}
    for key in platform.getPropertyNames():
        if key in ("DeviceIndex", "DeviceName", "Precision", "Threads", "OpenCLPlatformIndex"):
            properties[key] = platform.getPropertyValue(simulation.context, key)
    # OpenCL은 CPU 장치도 사용할 수 있으므로 이름만 보고 GPU라고 단정하지 않는다.
    device_type = {"CPU": "cpu", "Reference": "cpu", "CUDA": "gpu", "HIP": "gpu", "Metal": "gpu"}.get(name, "unknown")
    execution = {"requested_platform": requested, "platform": name, "device_type": device_type, "properties": properties}
    if reserved is not None:
        execution.update(resolved_platform=reserved, gpu_uuid=gpu_uuid or None,
                         cuda_visible_devices=visible,
                         gpu_uuid_source="CUDA_VISIBLE_DEVICES/DeviceIndex" if gpu_uuid else None)
    return simulation, execution


class RealMdSimulator(MdSimulator):
    def __init__(self):
        super().__init__(mode="real")
        self._dependencies = _load_real_dependencies()

    def simulate(
        self, input_pdb_path: Path, out_dir: Path, steps: int = DEFAULT_STEPS,
        timestep_fs: float = 2.0, temperature_k: float = 300.0,
        report_interval: int = DEFAULT_REPORT_INTERVAL,
        log_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, str, Optional[int]], None]] = None,
        cancel_callback: Optional[Callable[[], None]] = None,
        compute_platform: str = "auto",
        execution_callback: Optional[Callable[[dict], None]] = None,
        protocol: Optional[dict] = None,
    ) -> MdSimulationResult:
        protocol = validate_protocol({"timestep_fs": timestep_fs, "report_interval": report_interval, **(protocol or {})}, legacy=protocol is None)
        timestep_fs, report_interval = protocol["timestep_fs"], protocol["report_interval"]
        _validate_parameters(steps, timestep_fs, temperature_k, report_interval, compute_platform)
        plan = protocol_plan(protocol, steps * timestep_fs / 1_000_000)
        control = _MdControl(progress_callback, cancel_callback)
        control.report(0, "입력 구조 확인")
        input_pdb_path, out_dir = Path(input_pdb_path), Path(out_dir)
        residues = _read_ca_residues(input_pdb_path)
        openmm, pdbfixer, mdtraj, app, unit = self._dependencies
        if log_callback:
            log_callback("MD 입력 구조 보정 및 용매화 시작")
        control.report(5, "누락 잔기·원자 보정")
        fixer = pdbfixer.PDBFixer(filename=str(input_pdb_path))
        fixer.findMissingResidues()
        control.check()
        fixer.findMissingAtoms()
        control.check()
        fixer.addMissingAtoms()
        control.report(10, "수소 원자 추가")
        fixer.addMissingHydrogens(protocol["ph"])
        control.report(15, "용매·이온 추가")
        forcefield = app.ForceField("amber14-all.xml", "amber14/tip3p.xml")
        modeller = app.Modeller(fixer.topology, fixer.positions)
        modeller.addSolvent(forcefield, padding=protocol["padding_nm"] * unit.nanometer, ionicStrength=protocol["ionic_strength_molar"] * unit.molar)
        control.report(20, "시뮬레이션 시스템 구성")
        _map_atom_indices(modeller.topology, residues)
        system = forcefield.createSystem(modeller.topology, nonbondedMethod=app.PME,
                                        nonbondedCutoff=protocol["nonbonded_cutoff_nm"] * unit.nanometer, constraints=app.HBonds)
        integrator = openmm.LangevinMiddleIntegrator(temperature_k * unit.kelvin,
                                                    1 / unit.picosecond, timestep_fs / 1000 * unit.picoseconds)
        simulation, execution = _create_md_simulation(app, openmm, modeller.topology, system, integrator, compute_platform)
        if execution_callback:
            execution_callback(execution)
        if log_callback:
            log_callback(f"MD 실제 실행 플랫폼: {execution['platform']} (요청: {compute_platform})")
        simulation.context.setPositions(modeller.positions)
        control.report(25, "에너지 최소화")
        simulation.minimizeEnergy()
        simulation.context.setVelocitiesToTemperature(temperature_k * unit.kelvin)
        # 평형화 동안 reporter를 붙이지 않는다. 본 계산과 RMSD 기준 시각을 분리한다.
        equilibration_steps = plan["nvt_steps"] + plan["npt_steps"]
        equilibrated = 0
        for stage, stage_steps in (("NVT 평형화", plan["nvt_steps"]), ("NPT 평형화", plan["npt_steps"])):
            if not stage_steps:
                continue
            if stage == "NPT 평형화":
                control.check()
                system.addForce(openmm.MonteCarloBarostat(protocol["pressure_bar"] * unit.bar, temperature_k * unit.kelvin))
                simulation.context.reinitialize(preserveState=True)
            completed = 0
            control.report(30 + int(55 * equilibrated / plan["total_steps"]), stage, 0)
            while completed < stage_steps:
                control.check()
                count = min(1000, stage_steps - completed)
                simulation.step(count)
                completed += count
                control.report(30 + int(55 * (equilibrated + completed) / plan["total_steps"]), stage, completed)
            equilibrated += stage_steps
        if equilibration_steps:
            simulation.currentStep = 0
            simulation.context.setTime(0 * unit.picosecond)
        control.report(30 + int(55 * equilibration_steps / plan["total_steps"]), "분자동역학(MD) 계산", 0)
        out_dir.mkdir(parents=True, exist_ok=True)
        # 용매를 포함한 전체 토폴로지를 따로 저장해 DCD를 재사용할 수 있게 한다.
        initial_state = simulation.context.getState(getPositions=True, getEnergy=True, enforcePeriodicBox=False)
        if plan["npt_steps"]:
            modeller.topology.setPeriodicBoxVectors(initial_state.getPeriodicBoxVectors())
        with (out_dir / "md_system.cif").open("w", encoding="utf-8") as stream:
            app.PDBxFile.writeFile(modeller.topology, initial_state.getPositions(), stream)
        interval = min(report_interval, steps)
        frames = _frame_steps(steps, interval)
        dcd_reporter = app.DCDReporter(str(out_dir / "traj.dcd"), interval, enforcePeriodicBox=False)
        try:
            with (out_dir / "md_state_log.csv").open("w", encoding="utf-8", newline="") as stream:
                state_reporter = app.StateDataReporter(stream, interval, step=True, time=True,
                                                       potentialEnergy=True, temperature=True, separator=",")
                simulation.reporters.extend([dcd_reporter, state_reporter])
                dcd_reporter.report(simulation, initial_state)
                state_reporter.report(simulation, initial_state)
                if log_callback:
                    log_callback(f"분자동역학(MD) 실행 ({steps} 스텝)")
                # 보고 주기와 무관하게 최대 1,000 스텝마다 취소를 확인한다.
                # 원래 reporter가 궤적을 기록하므로 분할 실행은 프레임 간격을 바꾸지 않는다.
                chunk_size = min(interval, 1000)
                completed = 0
                while completed < steps:
                    control.check()
                    count = min(chunk_size, steps - completed)
                    simulation.step(count)
                    completed += count
                    control.report(30 + int(55 * (equilibration_steps + completed) / plan["total_steps"]), "분자동역학(MD) 계산", completed)
                # 보고 간격보다 짧은 마지막 구간도 실제 종료 상태로 기록한다.
                if steps % interval:
                    final_state = simulation.context.getState(getPositions=True, getEnergy=True, enforcePeriodicBox=False)
                    dcd_reporter.report(simulation, final_state)
                    state_reporter.report(simulation, final_state)
        finally:
            simulation.reporters.clear()
            # OpenMM DCDReporter는 소멸자에서 파일을 닫는다. Windows에서도 로드 전에 해제한다.
            del dcd_reporter
        control.report(90, "궤적 RMSD·RMSF 분석", steps)
        series, rmsf = _analyse_trajectory(mdtraj, out_dir / "traj.dcd", modeller.topology,
                                          residues, [step * timestep_fs / 1000 for step in frames])
        control.report(95, "MD 요약 파일 저장", steps)
        result = _save_result(
            out_dir, steps=steps, timestep_fs=timestep_fs, temperature_k=temperature_k,
            rmsd_series=series, rmsf_per_residue=rmsf, mode=self.mode, is_placeholder=False,
            metadata={"report_interval": interval, "frame_steps": frames, "topology_path": "md_system.cif", "execution": execution,
                      "protocol": protocol, "stage_steps": plan, "production_ensemble": "NPT" if plan["npt_steps"] else "NVT",
                      "protocol_applied": True,
                      "rmsd_selection": "backbone", "rmsf_selection": "CA",
                      "reference": "평형화 완료 후 본 계산의 첫 프레임" if equilibration_steps else "에너지 최소화 직후의 첫 프레임",
                      "time_source": "프레임별 실제 시각은 md_state_log.csv 및 rmsd_series.time_ps를 사용합니다."},
        )
        if log_callback:
            log_callback(f"MD 계산 완료 (평균 backbone RMSD: {result.mean_rmsd_angstrom:.3f} Å)")
        control.report(100, "MD 결과 준비 완료", steps)
        return result


def get_md_simulator(mode: Optional[str] = None) -> MdSimulator:
    """real 의존성이 누락되면 명시적으로 실패하며 자동 Mock 전환을 하지 않는다."""
    chosen_mode = settings.ADAPTER_MODE if mode is None else mode
    if chosen_mode == "real":
        return RealMdSimulator()
    if chosen_mode == "mock":
        return MockMdSimulator()
    raise ValueError("MD 실행 모드는 'mock' 또는 'real'이어야 합니다.")
