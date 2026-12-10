"""공개 구조의 고급 설정 전달·단계 분리·외부 교환 계약 검증."""
import io
import json
import runpy
import zipfile
from unittest.mock import Mock

import pytest

from adapters import md_simulator as md
from adapters.md_protocol import PROTOCOL_DEFAULTS, protocol_plan, validate_protocol
from tests.test_md_simulator import fake_real_dependencies, public_excerpt
from tests.test_md_pipeline import seed_run, export_package, upload_result, simulate


def test_default_protocol_and_plan(client):
    run_id = seed_run()
    data = client.get(f"/api/runs/{run_id}/md-protocol").json()
    assert data["defaults"] == PROTOCOL_DEFAULTS
    plan = protocol_plan(data["defaults"], 1.0)
    assert plan == {"steps": 500000, "nvt_steps": 50000, "npt_steps": 50000, "total_steps": 600000, "frames": 501}


@pytest.mark.parametrize("protocol", [
    {"ph": -1}, {"ph": 15}, {"ph": True}, {"ph": "7"}, {"padding_nm": 0},
    {"ionic_strength_molar": -0.1}, {"nonbonded_cutoff_nm": 0}, {"timestep_fs": 0},
    {"report_interval": 1.5}, {"report_interval": True}, {"report_interval": 0},
    {"nvt_equilibration_ps": -1}, {"npt_equilibration_ps": -1}, {"pressure_bar": 0},
    {"applyMutations": ["A:ALA-140-VAL"]}, {"typo": 1}, None,
])
def test_invalid_protocol_rejected_before_enqueue(client, protocol):
    run_id = seed_run()
    for route in ("md-simulate", "external-md/export"):
        response = client.post(f"/api/runs/{run_id}/{route}", json={"protocol": protocol})
        assert response.status_code == 422, response.text


def test_frame_limit_is_explicit_and_not_silent_truncation():
    with pytest.raises(ValueError, match="프레임"):
        protocol_plan(validate_protocol({"report_interval": 1}), 1)


def test_changed_protocol_roundtrip_and_cli_overrides(client, wait, tmp_path, monkeypatch):
    run_id = seed_run()
    protocol = validate_protocol({"ph": 6.5, "padding_nm": 1.2, "ionic_strength_molar": 0.1,
        "nonbonded_cutoff_nm": 0.9, "timestep_fs": 1.0, "report_interval": 300,
        "nvt_equilibration_ps": 10.0, "npt_equilibration_ps": 20.0, "pressure_bar": 1.2})
    job, result = simulate(client, wait, run_id, protocol=protocol)
    assert result["protocol"] == protocol and result["protocol_applied"] is False
    assert result["stage_steps"]["steps"] == 10000
    assert result["rmsd_series"][1]["time_ps"] == pytest.approx(0.3)
    assert result["stage_steps"]["total_steps"] == 40000
    assert job["params_json"]["protocol"] == protocol
    metadata, package = export_package(client, run_id, protocol=protocol)
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        for name in ("input.pdb", "manifest.json", "run_openmm.py"):
            (tmp_path / name).write_bytes(archive.read(name))
    assert metadata["recommended_parameters"]["protocol"] == protocol
    namespace = runpy.run_path(str(tmp_path / "run_openmm.py"))
    monkeypatch.setitem(namespace["main"].__globals__, "RealMdSimulator", md.MockMdSimulator)
    namespace["main"](["--input", str(tmp_path / "input.pdb"), "--out-dir", str(tmp_path), "--ph", "7.5", "--npt-equilibration-ps", "0"])
    summary = json.loads((tmp_path / "md_summary.json").read_text(encoding="utf-8"))
    assert summary["protocol"] == {**protocol, "ph": 7.5, "npt_equilibration_ps": 0.0}
    log = (tmp_path / "md_state_log.csv").read_bytes()
    response = upload_result(client, run_id, metadata["exchange_id"], summary, log)
    assert response.status_code == 200, response.text
    fetched = client.get(f"/api/runs/{run_id}/md-result").json()
    assert fetched["protocol"] == summary["protocol"]
    summary["protocol"]["report_interval"] = 700
    assert upload_result(client, run_id, metadata["exchange_id"], summary, log).status_code == 422
    summary.pop("protocol")
    assert upload_result(client, run_id, metadata["exchange_id"], summary, log).status_code == 422


def prepare_phased_engine(monkeypatch):
    engine = fake_real_dependencies(monkeypatch)
    system = Mock()
    engine.forcefield.createSystem.return_value = system
    engine.openmm.MonteCarloBarostat = Mock()
    engine.simulation.context.reinitialize = Mock()
    engine.simulation.context.setTime = Mock()
    engine.simulation.context.getState.return_value.getPeriodicBoxVectors = Mock(return_value="평형화 후 박스")
    engine.modeller.topology.setPeriodicBoxVectors = Mock()
    deps = md._load_real_dependencies()
    deps[4].bar = 1
    return engine, system


def test_real_stages_exclude_equilibration_from_trajectory(monkeypatch, tmp_path):
    engine, system = prepare_phased_engine(monkeypatch)
    protocol = validate_protocol({"ph": 6.5, "padding_nm": 1.2, "ionic_strength_molar": 0.1,
        "nonbonded_cutoff_nm": 0.8, "timestep_fs": 1.0, "report_interval": 2,
        "nvt_equilibration_ps": 0.003, "npt_equilibration_ps": 0.005, "pressure_bar": 1.2})
    reports = []
    result = md.RealMdSimulator().simulate(public_excerpt(tmp_path), tmp_path / "out", steps=5,
        protocol=protocol, progress_callback=lambda *args: reports.append(args))
    engine.fixer.addMissingHydrogens.assert_called_once_with(6.5)
    engine.modeller.addSolvent.assert_called_once_with(engine.forcefield, padding=1.2, ionicStrength=0.1)
    assert engine.forcefield.createSystem.call_args.kwargs["nonbondedCutoff"] == 0.8
    engine.openmm.LangevinMiddleIntegrator.assert_called_once_with(300.0, 1.0, 0.001)
    engine.openmm.MonteCarloBarostat.assert_called_once_with(1.2, 300.0)
    system.addForce.assert_called_once()
    engine.simulation.context.reinitialize.assert_called_once_with(preserveState=True)
    engine.simulation.context.setTime.assert_called_once_with(0)
    engine.modeller.topology.setPeriodicBoxVectors.assert_called_once_with("평형화 후 박스")
    assert [call.args[0] for call in engine.simulation.step.call_args_list] == [3, 5, 2, 2, 1]
    assert [reporter.frames for reporter in engine.recordings] == [[0, 2, 4, 5], [0, 2, 4, 5]]
    assert [row["time_ps"] for row in result.rmsd_series] == [0, 0.002, 0.004, 0.005]
    assert [p[0] for p in reports] == sorted(p[0] for p in reports)
    summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert summary["protocol"] == protocol
    assert summary["stage_steps"]["total_steps"] == 13 and summary["production_ensemble"] == "NPT"
    assert "평형화 완료" in summary["reference"]


@pytest.mark.parametrize("stage", ["NVT 평형화", "NPT 평형화"])
def test_equilibration_cancellation_prevents_production(monkeypatch, tmp_path, stage):
    engine, _ = prepare_phased_engine(monkeypatch)
    cancelled = False

    def report(percent, name, completed):
        nonlocal cancelled
        if name == stage and completed:
            cancelled = True

    def check():
        if cancelled:
            raise InterruptedError("평형화 취소")

    with pytest.raises(InterruptedError, match="평형화 취소"):
        md.RealMdSimulator().simulate(public_excerpt(tmp_path), tmp_path / "out", steps=5,
            protocol={"nvt_equilibration_ps": 4, "npt_equilibration_ps": 4},
            progress_callback=report, cancel_callback=check)
    assert not engine.recordings
    assert not (tmp_path / "out/md_summary.json").exists()
