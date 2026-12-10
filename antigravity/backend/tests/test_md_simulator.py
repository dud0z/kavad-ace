"""설정된 PDB fixture를 이용한 MD 계약·잔기 대응·명시적 실패 검증."""
import csv
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import PDBParser

from adapters import md_simulator as md
from config import settings

PUBLIC_PDB = sorted((settings.FIXTURE_DIR / "colabfold").glob("*/*_predicted_rank_001.pdb"))[0]
SUMMARY = next(iter(sorted((settings.FIXTURE_DIR / "md").glob("*/*_md_summary.json"))), None)
IDENTITY_FIELDS = ("chain", "residue_number", "insertion_code", "residue")


def identities(rows):
    return [{key: row[key] for key in IDENTITY_FIELDS} for row in rows]


def original_residues():
    model = PDBParser(QUIET=True).get_structure("benchmark", str(PUBLIC_PDB))[0]
    return [
        {"chain": chain.id.strip(), "residue_number": residue.id[1], "insertion_code": residue.id[2].strip(),
         "residue": protein_letters_3to1_extended.get(residue.resname, "X")}
        for chain in model for residue in chain if "CA" in residue
    ]


def public_ca_lines():
    return [line for line in PUBLIC_PDB.read_text().splitlines() if line.startswith("ATOM  ") and line[12:16].strip() == "CA"][:3]


@pytest.fixture
def md_fixture():
    if SUMMARY is None:
        pytest.skip("MD fixture가 없어 저장된 결과를 비교하는 테스트는 생략합니다.")
    log_name = SUMMARY.name.removesuffix("_md_summary.json") + "_state_log.csv"
    log_path = next((path for path in SUMMARY.parent.glob("*_state_log.csv") if path.name == log_name and path.is_file()), None)
    if log_path is None:
        pytest.skip("MD fixture의 상태 로그가 없어 저장된 결과를 비교하는 테스트는 생략합니다.")
    return json.loads(SUMMARY.read_text(encoding="utf-8")), log_path


def fixture_parameters(data) -> dict[str, Any]:
    return {key: data[key] for key in ("steps", "timestep_fs", "temperature_k", "report_interval")}


def public_excerpt(tmp_path):
    """공개 PDB의 CA 세 개로 번호 간격·삽입코드·여러 체인·대체 위치를 검증한다."""
    lines = public_ca_lines()
    changed = []
    for line, chain, number, insertion in zip(lines, ("A", "A", "B"), (10, 10, -2), (" ", "A", " ")):
        changed.append(line[:21] + chain + f"{number:4d}" + insertion + line[27:])
    # 첫 번째 잔기의 대체 CA 좌표는 잔기를 하나 더 만들지 않는다.
    alternate_a = changed[0][:16] + "A" + changed[0][17:]
    alternate_b = changed[0][:16] + "B" + changed[0][17:]
    # CA라는 원자명을 가진 칼슘 이온은 단백질 CA에 포함하지 않는다.
    calcium = "HETATM" + lines[0][6:17] + " CA" + " B 999 " + lines[0][27:76] + "CA"
    path = tmp_path / "public_excerpt.pdb"
    path.write_text("\n".join(["MODEL        1", alternate_a, alternate_b, *changed[1:], calcium,
                               "ENDMDL", "MODEL        2", *lines, "ENDMDL", "END"]) + "\n", encoding="utf-8")
    return path


def expected_excerpt():
    codes = [protein_letters_3to1_extended.get(line[17:20].strip(), "X") for line in public_ca_lines()]
    return [
        {"chain": "A", "residue_number": 10, "insertion_code": "", "residue": codes[0]},
        {"chain": "A", "residue_number": 10, "insertion_code": "A", "residue": codes[1]},
        {"chain": "B", "residue_number": -2, "insertion_code": "", "residue": codes[2]},
    ]


def test_fixture_has_exactly_original_residues(md_fixture):
    expected = original_residues()
    data, _ = md_fixture
    assert expected
    assert identities(data["rmsf_per_residue"]) == expected
    assert data["mode"] == "mock"
    assert "실제 MD 계산 결과가 아닙니다" in data["data_source"]


def test_mock_fixture_result_and_artifacts(tmp_path, md_fixture):
    messages: list[str] = []
    fixture, fixture_log = md_fixture
    result = md.get_md_simulator("mock").simulate(PUBLIC_PDB, tmp_path, log_callback=messages.append, **fixture_parameters(fixture))
    data = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert result.mode == "mock" and result.is_placeholder is False
    assert result.duration_ns == fixture["duration_ns"]
    assert result.timestep_fs == fixture["timestep_fs"] and result.temperature_k == fixture["temperature_k"]
    assert result.trajectory_path is None and not (tmp_path / "traj.dcd").exists()
    assert result.summary_path == tmp_path / "md_summary.json"
    assert result.log_csv_path == tmp_path / "md_state_log.csv"
    assert result.rmsd_series == fixture["rmsd_series"]
    assert result.rmsf_per_residue == fixture["rmsf_per_residue"]
    for key, value in asdict(result).items():
        assert data[key] == (value.name if isinstance(value, Path) else value)
    assert result.mean_rmsd_angstrom == pytest.approx(np.mean([row["rmsd_angstrom"] for row in result.rmsd_series]))
    assert result.final_rmsd_angstrom == result.rmsd_series[-1]["rmsd_angstrom"]
    assert result.mean_rmsf_angstrom == pytest.approx(np.mean([row["rmsf_angstrom"] for row in result.rmsf_per_residue]))
    with result.log_csv_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert [float(row["time_ps"]) for row in rows] == [row["time_ps"] for row in result.rmsd_series]
    assert int(rows[-1]["step"]) == fixture["steps"]
    assert result.log_csv_path.read_bytes() == fixture_log.read_bytes()
    assert messages and "MOCK" in messages[-1]


def test_fixture_match_uses_residue_composition_not_filename(tmp_path, md_fixture):
    renamed = tmp_path / "renamed.pdb"
    renamed.write_bytes(PUBLIC_PDB.read_bytes())
    result = md.MockMdSimulator().simulate(renamed, tmp_path / "out", **fixture_parameters(md_fixture[0]))
    assert result.is_placeholder is False


def test_discovers_matching_fixture_pair_across_subdirectories(monkeypatch, tmp_path, md_fixture):
    fixture, fixture_log = md_fixture
    fixture_root = tmp_path / "fixtures"
    for directory, prefix, data, include_log in [
        ("a-incomplete", "partial", fixture, False),
        ("b-other-residues", "other", {**fixture, "rmsf_per_residue": fixture["rmsf_per_residue"][:-1]}, True),
        ("c-other-parameters", "conditions", {**fixture, "steps": fixture["steps"] + 1}, True),
        ("z-renamed-profile", "renamed-run", fixture, True),
    ]:
        directory_path = fixture_root / "md" / directory
        directory_path.mkdir(parents=True)
        (directory_path / f"{prefix}_md_summary.json").write_text(json.dumps(data), encoding="utf-8")
        if include_log:
            (directory_path / f"{prefix}_state_log.csv").write_bytes(fixture_log.read_bytes())
    # 사전순으로 앞선 다른 실행의 로그를 잘못 선택하면 안 된다.
    (fixture_root / "md/z-renamed-profile/aaa_state_log.csv").write_text("다른 실행의 로그", encoding="utf-8")
    monkeypatch.setattr(settings, "FIXTURE_DIR", fixture_root)
    result = md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path / "out", **fixture_parameters(fixture))
    assert result.is_placeholder is False
    assert result.rmsd_series == fixture["rmsd_series"]
    assert result.rmsf_per_residue == fixture["rmsf_per_residue"]
    assert result.log_csv_path.read_bytes() == fixture_log.read_bytes()


@pytest.mark.parametrize("layout", ["missing-md", "empty-md", "empty-subdir", "summary-only", "log-only", "different-prefixes"])
def test_missing_fixture_pair_falls_back_to_deterministic_placeholder(monkeypatch, tmp_path, layout):
    fixture_root = tmp_path / "fixtures"
    directory_path = fixture_root / "md" / "renamed-profile"
    if layout == "empty-md":
        directory_path.parent.mkdir(parents=True)
    elif layout != "missing-md":
        directory_path.mkdir(parents=True)
    if layout in ("summary-only", "different-prefixes"):
        # 쌍이 없으면 요약 내용에 접근하지 않고 합성 모드로 폴백해야 한다.
        (directory_path / "sample_md_summary.json").write_text("{}", encoding="utf-8")
    if layout in ("log-only", "different-prefixes"):
        (directory_path / "other_state_log.csv").write_text("step,time_ps\n", encoding="utf-8")
    monkeypatch.setattr(settings, "FIXTURE_DIR", fixture_root)
    first = md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path / "first")
    second = md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path / "second")
    assert first.mode == "mock" and first.is_placeholder is True
    assert second.is_placeholder is True
    assert json.loads(first.summary_path.read_text(encoding="utf-8"))["is_placeholder"] is True
    assert identities(first.rmsf_per_residue) == original_residues()
    assert first.summary_path.read_bytes() == second.summary_path.read_bytes()
    assert first.log_csv_path.read_bytes() == second.log_csv_path.read_bytes()


def test_placeholder_preserves_pdb_identifiers_and_is_deterministic(tmp_path):
    path = public_excerpt(tmp_path)
    options: dict[str, Any] = {"steps": 11, "report_interval": 4, "timestep_fs": 1.0, "temperature_k": 305.0}
    first = md.MockMdSimulator().simulate(path, tmp_path / "first", **options)
    second = md.MockMdSimulator().simulate(path, tmp_path / "second", **options)
    assert identities(first.rmsf_per_residue) == expected_excerpt()
    assert first.is_placeholder is True
    assert json.loads(first.summary_path.read_text(encoding="utf-8"))["is_placeholder"] is True
    assert first.summary_path.read_bytes() == second.summary_path.read_bytes()
    assert first.log_csv_path.read_bytes() == second.log_csv_path.read_bytes()
    assert [row["time_ps"] for row in first.rmsd_series] == pytest.approx([0, 0.004, 0.008, 0.011])
    assert first.duration_ns == pytest.approx(0.000011)
    assert first.rmsd_series[0]["rmsd_angstrom"] == 0
    assert first.temperature_k == 305.0


def test_different_conditions_require_placeholder_even_for_fixture_pdb(tmp_path, md_fixture):
    options = fixture_parameters(md_fixture[0])
    options.update(steps=1, timestep_fs=md_fixture[0]["timestep_fs"] / 2)
    result = md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path, **options)
    assert result.is_placeholder is True
    assert len(result.rmsf_per_residue) == len(original_residues())
    assert [row["time_ps"] for row in result.rmsd_series] == [0, options["timestep_fs"] / 1000]


@pytest.mark.parametrize("options", [
    {"steps": 0}, {"steps": -1}, {"steps": 1.5}, {"steps": True},
    {"report_interval": 0}, {"report_interval": 1.5},
    {"timestep_fs": 0}, {"timestep_fs": float("nan")},
    {"temperature_k": -1}, {"temperature_k": float("inf")},
])
def test_invalid_parameters_fail_before_creating_artifacts(tmp_path, options):
    with pytest.raises(ValueError):
        md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path / "out", **options)
    assert not (tmp_path / "out").exists()


def test_missing_and_empty_pdb_fail(tmp_path):
    with pytest.raises(FileNotFoundError, match="입력 PDB"):
        md.MockMdSimulator().simulate(tmp_path / "missing.pdb", tmp_path / "out")
    empty = tmp_path / "empty.pdb"
    empty.write_text("END\n", encoding="utf-8")
    with pytest.raises(ValueError, match="PDB"):
        md.MockMdSimulator().simulate(empty, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("package", ["openmm", "pdbfixer", "mdtraj"])
@pytest.mark.parametrize("factory", [True, False])
def test_real_missing_any_package_fails_explicitly(monkeypatch, package, factory):
    def import_package(name):
        if name == package:
            raise ModuleNotFoundError(name)
        return SimpleNamespace()

    monkeypatch.setattr(md.importlib, "import_module", import_package)
    with pytest.raises(RuntimeError, match=r"서버에 분자동역학\(MD\) 패키지\(openmm, pdbfixer, mdtraj\)가 설치되어 있지 않습니다") as error:
        md.get_md_simulator("real") if factory else md.RealMdSimulator()
    assert isinstance(error.value.__cause__, ModuleNotFoundError)


def test_factory_respects_settings_and_rejects_invalid_mode(monkeypatch):
    monkeypatch.setattr(settings, "ADAPTER_MODE", "mock")
    assert isinstance(md.get_md_simulator(), md.MockMdSimulator)
    monkeypatch.setattr(settings, "ADAPTER_MODE", "real")
    monkeypatch.setattr(md, "_load_real_dependencies", Mock(side_effect=RuntimeError("의존성 누락")))
    with pytest.raises(RuntimeError, match="의존성 누락"):
        md.get_md_simulator()
    for mode in ("", "typo", "REAL"):
        with pytest.raises(ValueError, match="실행 모드"):
            md.get_md_simulator(mode)


def mapped_topology():
    """용매와 추가 잔기가 섞이고 원본과 순서가 다른 토폴로지 대역."""
    rows = []
    names = [line[17:20].strip() for line in public_ca_lines()]
    for chain, number, insertion, name, start in [
        ("B", "-2", "", names[2], 0), ("A", "10", "A", names[1], 4),
        ("A", "9", "", "GLY", 8), ("A", "10", "", names[0], 12),
        ("W", "1", "", "HOH", 16),
    ]:
        atoms = [SimpleNamespace(name=atom, index=start + i) for i, atom in enumerate(("N", "CA", "C", "O"))]
        rows.append(SimpleNamespace(chain=SimpleNamespace(id=chain), id=number, insertionCode=insertion,
                                    name=name, atoms=lambda atoms=atoms: iter(atoms)))
    return SimpleNamespace(residues=lambda: iter(rows))


def test_real_atom_mapping_preserves_original_order_and_insertion_codes():
    ca, backbone = md._map_atom_indices(mapped_topology(), expected_excerpt())
    assert ca == [13, 5, 1]
    assert backbone == [0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15]
    assert 9 not in ca
    with pytest.raises(RuntimeError, match="대응"):
        md._map_atom_indices(SimpleNamespace(residues=lambda: iter([])), expected_excerpt())


def test_analysis_converts_units_and_aligns_before_mean_position_rmsf(tmp_path):
    trajectory = SimpleNamespace(n_frames=3, superpose=Mock())

    def rmsf(target, reference, atom_indices):
        trajectory.superpose.assert_called_once()
        assert reference is None and target is trajectory
        assert atom_indices == [9, 5, 1]
        return np.array([0.01, 0.02, 0.03])

    library = SimpleNamespace(load=Mock(return_value=trajectory), Topology=SimpleNamespace(from_openmm=Mock(return_value="topology")),
                              rmsd=Mock(return_value=np.array([0.0, 0.1, 0.2])), rmsf=rmsf)
    series, fluctuations = md._analyse_trajectory(library, tmp_path / "traj.dcd", mapped_topology(), expected_excerpt(), [0, 2, 3])
    assert [row["rmsd_angstrom"] for row in series] == pytest.approx([0, 1, 2])
    assert [row["rmsf_angstrom"] for row in fluctuations] == pytest.approx([0.1, 0.2, 0.3])
    assert identities(fluctuations) == expected_excerpt()
    assert trajectory.time == [0, 2, 3]
    library.load.assert_called_once_with(str(tmp_path / "traj.dcd"), top="topology",
                                        atom_indices=[0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15])
    assert library.rmsd.call_args.kwargs["atom_indices"] == list(range(12))
    trajectory.superpose.assert_called_once_with(trajectory, frame=0, atom_indices=list(range(12)))
    with pytest.raises(RuntimeError, match="프레임 수"):
        md._analyse_trajectory(library, tmp_path / "traj.dcd", mapped_topology(), expected_excerpt(), [0])
    library.rmsd.return_value = [0, float("nan"), 1]
    trajectory.superpose.reset_mock()
    with pytest.raises(RuntimeError, match="유효하지 않은"):
        md._analyse_trajectory(library, tmp_path / "traj.dcd", mapped_topology(), expected_excerpt(), [0, 2, 3])


def fake_real_dependencies(monkeypatch, fail=False):
    topology = mapped_topology()
    state = SimpleNamespace(getPositions=lambda: "positions")
    platform = SimpleNamespace(getName=lambda: "CPU", getPropertyNames=lambda: ["Threads"], getPropertyValue=lambda context, key: "2")
    context = SimpleNamespace(setPositions=Mock(), setVelocitiesToTemperature=Mock(), getState=Mock(return_value=state), getPlatform=lambda: platform)
    simulation = SimpleNamespace(context=context, reporters=[], minimizeEnergy=Mock(), currentStep=0)
    recordings = []

    class Reporter:
        def __init__(self, file, interval, **kwargs):
            self.interval = interval
            self.file = file
            self.frames = []
            self.kwargs = kwargs
            recordings.append(self)
            if isinstance(file, str):
                Path(file).write_bytes(b"DCD test double")

        def report(self, sim, state):
            self.frames.append(sim.currentStep)
            if not isinstance(self.file, str):
                self.file.write(f"{sim.currentStep}\n")

    def step(count):
        if fail:
            raise RuntimeError("엔진 계산 실패")
        for current in range(simulation.currentStep + 1, simulation.currentStep + count + 1):
            simulation.currentStep = current
            for reporter in simulation.reporters:
                if current % reporter.interval == 0:
                    reporter.report(simulation, state)

    simulation.step = Mock(side_effect=step)
    fixer = SimpleNamespace(topology=topology, positions="positions", findMissingResidues=Mock(),
                            findMissingAtoms=Mock(), addMissingAtoms=Mock(), addMissingHydrogens=Mock())
    forcefield = SimpleNamespace(createSystem=Mock(return_value="system"))
    modeller = SimpleNamespace(topology=topology, positions="positions", addSolvent=Mock())
    app = SimpleNamespace(ForceField=Mock(return_value=forcefield), Modeller=Mock(return_value=modeller),
                          Simulation=Mock(return_value=simulation), DCDReporter=Reporter, StateDataReporter=Reporter,
                          PDBxFile=SimpleNamespace(writeFile=Mock()), PME="PME", HBonds="HBonds")
    openmm = SimpleNamespace(LangevinMiddleIntegrator=Mock(return_value="integrator"), Platform=SimpleNamespace(getPlatformByName=Mock(return_value=platform)))
    pdbfixer = SimpleNamespace(PDBFixer=Mock(return_value=fixer))
    units = SimpleNamespace(nanometer=1, molar=1, kelvin=1, picosecond=1, picoseconds=1)
    monkeypatch.setattr(md, "_load_real_dependencies", lambda: (openmm, pdbfixer, None, app, units))

    def analyse(library, path, topology, residues, times):
        assert recordings[1].file.closed
        return ([{"time_ps": time, "rmsd_angstrom": i * 0.2} for i, time in enumerate(times)],
                [{**row, "rmsf_angstrom": 0.5} for row in residues])

    monkeypatch.setattr(md, "_analyse_trajectory", analyse)
    return SimpleNamespace(openmm=openmm, app=app, pdbfixer=pdbfixer, fixer=fixer, forcefield=forcefield,
                           modeller=modeller, simulation=simulation, recordings=recordings)


@pytest.mark.parametrize("steps,interval,expected", [(11, 4, [0, 4, 8, 11]), (8, 4, [0, 4, 8]), (1, 1000, [0, 1]), (2005, 2000, [0, 2000, 2005])])
def test_real_pipeline_records_initial_and_final_frames(monkeypatch, tmp_path, steps, interval, expected):
    dependencies = fake_real_dependencies(monkeypatch)
    path = public_excerpt(tmp_path)
    progress = []
    result = md.get_md_simulator("real").simulate(path, tmp_path / "out", steps=steps, report_interval=interval,
                                                progress_callback=lambda percent, stage, completed: progress.append((percent, stage, completed)))
    dependencies.pdbfixer.PDBFixer.assert_called_once_with(filename=str(path))
    for method in (dependencies.fixer.findMissingResidues, dependencies.fixer.findMissingAtoms, dependencies.fixer.addMissingAtoms):
        method.assert_called_once_with()
    dependencies.fixer.addMissingHydrogens.assert_called_once_with(7.0)
    dependencies.app.ForceField.assert_called_once_with("amber14-all.xml", "amber14/tip3p.xml")
    dependencies.modeller.addSolvent.assert_called_once_with(dependencies.forcefield, padding=1.0, ionicStrength=0.15)
    assert dependencies.forcefield.createSystem.call_args.kwargs == {"nonbondedMethod": "PME", "nonbondedCutoff": 1.0, "constraints": "HBonds"}
    dependencies.openmm.LangevinMiddleIntegrator.assert_called_once_with(300.0, 1.0, 0.002)
    dependencies.simulation.minimizeEnergy.assert_called_once_with()
    dependencies.simulation.context.setVelocitiesToTemperature.assert_called_once_with(300.0)
    counts = [call.args[0] for call in dependencies.simulation.step.call_args_list]
    assert sum(counts) == steps and max(counts) <= min(interval, 1000)
    assert dependencies.simulation.reporters == []
    assert [reporter.frames for reporter in dependencies.recordings] == [expected, expected]
    assert dependencies.recordings[0].kwargs["enforcePeriodicBox"] is False
    assert result.mode == "real" and result.is_placeholder is False
    assert result.trajectory_path is not None and result.trajectory_path.exists()
    data = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert data["frame_steps"] == expected
    assert result.rmsd_series[-1]["time_ps"] == pytest.approx(steps * 0.002)
    assert result.duration_ns == pytest.approx(steps * 2 / 1_000_000)
    assert identities(result.rmsf_per_residue) == expected_excerpt()
    assert progress[-1] == (100, "MD 결과 준비 완료", steps)
    assert data["execution"]["platform"] == "CPU" and data["execution"]["device_type"] == "cpu"
    assert [row[0] for row in progress] == sorted(row[0] for row in progress)


def test_real_engine_failure_is_not_replaced_with_mock(monkeypatch, tmp_path):
    dependencies = fake_real_dependencies(monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match="엔진 계산 실패"):
        md.RealMdSimulator().simulate(public_excerpt(tmp_path), tmp_path / "out", steps=1)
    assert dependencies.simulation.reporters == []
    assert dependencies.recordings[1].file.closed
    assert not (tmp_path / "out/md_summary.json").exists()


def test_real_progress_and_cancellation_stop_before_remaining_steps(monkeypatch, tmp_path):
    dependencies = fake_real_dependencies(monkeypatch)
    reports = []
    cancelled = False

    def report(percent, stage, completed):
        nonlocal cancelled
        reports.append((percent, stage, completed))
        if completed == 4:
            cancelled = True

    def check():
        if cancelled:
            raise InterruptedError("검증용 취소")

    with pytest.raises(InterruptedError, match="검증용 취소"):
        md.RealMdSimulator().simulate(public_excerpt(tmp_path), tmp_path / "out", steps=11, report_interval=4,
                                      progress_callback=report, cancel_callback=check)
    assert dependencies.simulation.currentStep == 4
    assert dependencies.simulation.reporters == []
    assert dependencies.recordings[1].file.closed
    assert [row[2] for row in reports if row[1] == "분자동역학(MD) 계산"] == [0, 4]
    assert [row[0] for row in reports] == sorted(row[0] for row in reports)
    assert not (tmp_path / "out/md_summary.json").exists()


def test_cancellation_after_preparation_prevents_next_phase(monkeypatch, tmp_path):
    dependencies = fake_real_dependencies(monkeypatch)

    def check():
        if dependencies.fixer.addMissingAtoms.called:
            raise InterruptedError("구조 준비 중 취소")

    with pytest.raises(InterruptedError, match="구조 준비 중 취소"):
        md.RealMdSimulator().simulate(public_excerpt(tmp_path), tmp_path / "out", cancel_callback=check)
    dependencies.fixer.addMissingHydrogens.assert_not_called()
    dependencies.app.Simulation.assert_not_called()
    assert not (tmp_path / "out/md_summary.json").exists()


def test_mock_reports_stages_and_honours_cancellation_before_summary(tmp_path):
    reports = []

    def report(percent, stage, completed):
        reports.append((percent, stage, completed))
        if percent == 90:
            raise InterruptedError("저장 전 취소")

    with pytest.raises(InterruptedError, match="저장 전 취소"):
        md.MockMdSimulator().simulate(PUBLIC_PDB, tmp_path / "out", progress_callback=report)
    assert [row[0] for row in reports] == [0, 30, 90]
    assert not (tmp_path / "out/md_summary.json").exists()
