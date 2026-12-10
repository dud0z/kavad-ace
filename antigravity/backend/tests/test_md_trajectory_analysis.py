"""공개 PDB의 검증용 궤적으로 선택 로딩과 기존 전체 로딩의 수치 동등성을 확인한다."""
import hashlib
import runpy
import zipfile
from pathlib import Path

import numpy as np
import pytest

from adapters import md_simulator as md
from config import settings
from services.md_package import write_package


def benchmark_pdbs():
    # 프로파일 디렉터리 이름에 의존하지 않고 실험·예측 구조를 모두 검증한다.
    experimental: dict[str, Path] = {}
    for path in sorted((settings.FIXTURE_DIR / "rcsb").glob("*/*.pdb")):
        experimental.setdefault(path.name, path)
    predicted = sorted((settings.FIXTURE_DIR / "colabfold").glob("*/*_predicted_rank_001.pdb"))
    return [*experimental.values(), *predicted]


@pytest.fixture(params=benchmark_pdbs(), ids=lambda path: path.stem)
def recorded_trajectory(request, tmp_path):
    mdtraj = pytest.importorskip("mdtraj")
    app = pytest.importorskip("openmm.app")
    unit = pytest.importorskip("openmm.unit")
    pdb_path = request.param
    pdb = app.PDBFile(str(pdb_path))
    residues = md._read_ca_residues(pdb_path)
    topology = mdtraj.Topology.from_openmm(pdb.topology)
    positions = np.asarray(pdb.positions.value_in_unit(unit.nanometer), dtype=np.float32)
    # 실제 MD를 대신하는 입출력 검증 데이터다. 강체 이동과 내부 변동을 함께 포함한다.
    frame_steps = md._frame_steps(31_501, 1000)
    times_ps = [step * 2.0 / 1000 for step in frame_steps]
    random = np.random.default_rng(42)
    frames = []
    for index in range(len(times_ps)):
        angle = index * 0.03
        rotation = np.array([[np.cos(angle), -np.sin(angle), 0],
                             [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
        frames.append((positions + random.normal(0, 0.01, positions.shape)) @ rotation
                      + np.array([0.05, -0.03, 0.02]) * index)
    path = tmp_path / "traj.dcd"
    mdtraj.Trajectory(np.asarray(frames, dtype=np.float32), topology).save_dcd(str(path))
    return mdtraj, pdb_path, pdb.topology, residues, path, times_ps


@pytest.mark.parametrize("entrypoint", ["adapter", "external_package"])
def test_selected_loading_matches_full_trajectory(recorded_trajectory, entrypoint, monkeypatch, tmp_path):
    mdtraj, pdb_path, topology, residues, path, times_ps = recorded_trajectory
    digest = hashlib.sha256(path.read_bytes()).digest()
    ca_indices, backbone_indices = md._map_atom_indices(topology, residues)

    # 변경 전 계산을 같은 DCD에 그대로 적용한다. 새로운 시뮬레이션끼리 비교하지 않는다.
    original = mdtraj.load(str(path), top=mdtraj.Topology.from_openmm(topology))
    original.time = times_ps
    expected_rmsd = mdtraj.rmsd(original, original, frame=0, atom_indices=backbone_indices)
    original.superpose(original, frame=0, atom_indices=backbone_indices)
    expected_rmsf = mdtraj.rmsf(original, None, atom_indices=ca_indices)

    analyse = md._analyse_trajectory
    if entrypoint == "external_package":
        package = tmp_path / "openmm-md-package.zip"
        write_package(package, pdb_path.read_bytes(), {})
        with zipfile.ZipFile(package) as archive:
            script = archive.extract("run_openmm.py", tmp_path / "external")
            assert archive.read("input.pdb") == pdb_path.read_bytes()
        analyse = runpy.run_path(script)["_analyse_trajectory"]

    # 실제 MDTraj 로더가 읽은 프레임·원자·좌표 배열 크기를 확인한다.
    load = mdtraj.load
    loaded = []

    def observed_load(*args, **kwargs):
        trajectory = load(*args, **kwargs)
        loaded.append((trajectory, kwargs))
        return trajectory

    monkeypatch.setattr(mdtraj, "load", observed_load)
    series, fluctuations = analyse(mdtraj, path, topology, residues, times_ps)

    np.testing.assert_array_equal([row["rmsd_angstrom"] for row in series],
                                  [float(value) * 10 for value in expected_rmsd])
    np.testing.assert_array_equal([row["rmsf_angstrom"] for row in fluctuations],
                                  [float(value) * 10 for value in expected_rmsf])
    assert [row["time_ps"] for row in series] == times_ps
    assert len(series) == 33
    assert series[-1]["time_ps"] == pytest.approx(63.002)
    assert [{key: row[key] for key in md._RESIDUE_FIELDS} for row in fluctuations] == residues
    assert hashlib.sha256(path.read_bytes()).digest() == digest
    assert len(loaded) == 1
    selected, options = loaded[0]
    assert selected.n_frames == original.n_frames
    assert options["atom_indices"] == sorted(set(backbone_indices) | set(ca_indices))
    assert selected.n_atoms < original.n_atoms
    assert selected.xyz.nbytes == len(times_ps) * selected.n_atoms * 3 * 4
    assert selected.xyz.nbytes < original.xyz.nbytes
