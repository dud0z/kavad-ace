"""MD 입력 구조 선택과 외부 실행 패키지·결과의 데이터 계약 검증."""
import csv
import hashlib
import io
import json
import math
import zipfile
from pathlib import Path
from typing import Any

from Bio.Data.PDBData import protein_letters_3to1_extended
from Bio.PDB import PDBParser
from Bio.PDB.Polypeptide import is_aa
from sqlalchemy.orm import Session

from config import settings
from models import AnalysisRun, Artifact, Job, Structure
from storage import is_within, sha256_file

MAX_FILE_BYTES = 20 * 1024 * 1024
COORDINATE_FIELDS = ("chain", "residue_number", "insertion_code", "residue")
METRIC_FIELDS = ("duration_ns", "timestep_fs", "temperature_k", "mean_rmsd_angstrom",
                 "final_rmsd_angstrom", "mean_rmsf_angstrom")


def _finite_number(value: Any, label: str, minimum: float | None = None) -> float:
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError
        if minimum is not None and value < minimum:
            raise ValueError
        return float(value)
    except (ValueError, OverflowError):
        raise ValueError(f"{label}: 허용 범위의 유한한 숫자가 필요합니다.") from None


def read_json(content: bytes) -> dict[str, Any]:
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError("비어 있지 않은 JSON 파일을 20MB 이내로 선택해주세요.")

    def reject_constant(_value):
        raise ValueError("JSON에 NaN 또는 Infinity를 사용할 수 없습니다.")

    def check(value):
        if isinstance(value, dict):
            for item in value.values():
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            _finite_number(value, "JSON 숫자")

    try:
        data = json.loads(content.decode("utf-8-sig"), parse_constant=reject_constant)
        if not isinstance(data, dict):
            raise ValueError("JSON 최상위 값은 객체여야 합니다.")
        check(data)
        return data
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("JSON 파일을 읽을 수 없습니다.") from None


def inspect_pdb(content: bytes) -> dict[str, Any]:
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError("비어 있지 않은 PDB 파일이 필요합니다 (최대 20MB).")
    try:
        structure = PDBParser(QUIET=True, PERMISSIVE=False).get_structure("md", io.StringIO(content.decode("utf-8")))
        if len(structure) != 1:
            raise ValueError("MD 입력은 단일 모델 PDB여야 합니다.")
        coordinates = []
        seen = set()
        for chain in structure[0]:
            for residue in chain:
                for atom in residue.get_unpacked_list():
                    for value in atom.coord:
                        _finite_number(float(value), "PDB 원자 좌표")
                if "CA" not in residue or not (is_aa(residue) or residue.resname == "UNK"):
                    continue
                key = (chain.id.strip(), residue.id[1], residue.id[2].strip())
                if key in seen:
                    raise ValueError("PDB에 중복 CA 잔기 좌표가 있습니다.")
                seen.add(key)
                coordinates.append(dict(zip(COORDINATE_FIELDS, (*key, protein_letters_3to1_extended.get(residue.resname, "X")))))
        if not coordinates:
            raise ValueError("PDB에 단백질 CA 잔기가 없습니다.")
        chains = list(dict.fromkeys(row["chain"] for row in coordinates))
        return {"pdb_sha256": hashlib.sha256(content).hexdigest(), "num_residues": len(coordinates),
                "chain_id": chains[0] if len(chains) == 1 else None, "chain_ids": chains,
                "residue_coordinates": coordinates}
    except ValueError:
        raise
    except Exception:
        raise ValueError("PDB 파일의 잔기와 원자 좌표를 읽을 수 없습니다.") from None


def artifact_path(db: Session, run_id: int, artifact: Artifact | None) -> Path:
    if artifact is None or artifact.job.run_id != run_id:
        raise ValueError("이 분석에 연결된 산출물을 찾을 수 없습니다.")
    if artifact.restricted is not False:
        raise ValueError("반출이 제한된 산출물은 MD 입력·결과로 제공할 수 없습니다.")
    path = Path(artifact.path)
    if not path.is_file() or not is_within(path, settings.STORAGE_DIR):
        raise ValueError("저장소에 산출물 파일이 없습니다.")
    if artifact.integrity_status != "VERIFIED" or sha256_file(path) != artifact.sha256:
        raise ValueError("산출물 파일의 SHA-256 무결성 검증에 실패했습니다.")
    return path


def resolve_structure(db: Session, run: AnalysisRun, source: str) -> dict[str, Any]:
    if source == "predicted":
        params = run.parameters_json or {}
        prediction_id = params.get("latest_prediction_job")
        if prediction_id:
            prediction = db.get(Job, prediction_id)
            if (prediction is None or prediction.run_id != run.id or prediction.status != "SUCCEEDED"
                    or prediction.job_type not in ("STRUCTURE_PREDICT", "EXTERNAL_STRUCTURE_IMPORT")):
                raise ValueError("완료된 예측 구조 (ColabFold)가 없습니다.")
            structure = db.get(Structure, (prediction.result_json or {}).get("structure_id"))
        elif params.get("predicted_structure_id"):
            structure = db.get(Structure, params["predicted_structure_id"])
        else:
            structure = db.query(Structure).filter(Structure.run_id == run.id, Structure.source.in_(
                ("COLABFOLD", "EXTERNAL_PUBLIC"))).order_by(Structure.id.desc()).first()
        if structure is None or structure.run_id != run.id or structure.source not in ("COLABFOLD", "EXTERNAL_PUBLIC"):
            raise ValueError("예측 구조 (ColabFold)를 먼저 준비해주세요.")
        artifact_id = structure.artifact_id
        file_format = structure.file_format
    elif source == "representative":
        structure = db.query(Structure).filter_by(run_id=run.id, is_representative=True).first()
        extracted = (structure.metadata_json or {}).get("extracted", {}) if structure else {}
        if structure is None or not extracted or extracted.get("chain_id") != structure.chain_id:
            raise ValueError("실험 구조 모듈에서 대표구조를 승인하고 체인 추출을 완료해주세요.")
        extraction = db.get(Job, extracted.get("job_id")) if extracted.get("job_id") else None
        if extraction is None or extraction.run_id != run.id or extraction.job_type != "CHAIN_EXTRACT" or extraction.status != "SUCCEEDED":
            raise ValueError("대표구조의 체인 추출 작업이 완료되지 않았습니다.")
        artifact_id, file_format = extracted.get("artifact_id"), str(extracted.get("format") or "")
    else:
        raise ValueError("지원하지 않는 구조 소스입니다.")
    if file_format != "pdb":
        raise ValueError("MD 실행에는 PDB 형식의 구조가 필요합니다.")
    artifact = db.get(Artifact, artifact_id) if artifact_id else None
    path = artifact_path(db, run.id, artifact)
    content = path.read_bytes()
    inspected = inspect_pdb(content)
    if source == "representative" and inspected["chain_ids"] != [structure.chain_id]:
        raise ValueError("추출 파일의 체인이 승인된 대표 체인과 일치하지 않습니다.")
    return {**inspected, "structure_source": source, "structure_id": structure.id,
            "input_artifact_id": artifact_id, "pdb_bytes": content}


def list_structure_sources(db: Session, run: AnalysisRun) -> list[dict]:
    sources = []
    for source, label in (("predicted", "예측 구조 (ColabFold)"), ("representative", "실험 대표구조 (RCSB)")):
        try:
            data = resolve_structure(db, run, source)
            sources.append({"id": source, "label": label, "available": True,
                            **{key: value for key, value in data.items() if key not in ("pdb_bytes", "residue_coordinates")}})
        except ValueError as exc:
            sources.append({"id": source, "label": label, "available": False, "reason": str(exc)})
    return sources


def export_manifest(db: Session, run_id: int, exchange: Job) -> dict:
    artifact = db.query(Artifact).filter_by(job_id=exchange.id, type="EXTERNAL_MD_PACKAGE_ZIP").first()
    path = artifact_path(db, run_id, artifact)
    try:
        with zipfile.ZipFile(path) as archive:
            with archive.open("manifest.json") as stream:
                manifest = read_json(stream.read(MAX_FILE_BYTES + 1))
            with archive.open("input.pdb") as stream:
                inspected = inspect_pdb(stream.read(MAX_FILE_BYTES + 1))
        if manifest.get("exchange_id") != exchange.id or manifest.get("run_id") != run_id:
            raise ValueError("내보내기 패키지의 분석·교환 식별자가 일치하지 않습니다.")
        for key, value in inspected.items():
            if manifest.get(key) != value:
                raise ValueError("내보내기 패키지의 입력 구조 정보가 일치하지 않습니다.")
        return manifest
    except (KeyError, zipfile.BadZipFile, OSError):
        raise ValueError("내보내기 패키지를 읽을 수 없습니다.") from None


def _validate_execution(value: object, mode: str) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("MD 실행 플랫폼 정보의 형식이 올바르지 않습니다.")
    expected = {"CPU": "cpu", "Reference": "cpu", "CUDA": "gpu", "HIP": "gpu", "Metal": "gpu", "OpenCL": "unknown", "Mock": "none"}
    name, requested, kind = value.get("platform"), value.get("requested_platform"), value.get("device_type")
    if (not isinstance(name, str) or name not in expected or expected[name] != kind
            or requested not in ("auto", "CPU", "CUDA", "OpenCL", "HIP", "Metal")
            or (mode == "mock") != (name == "Mock")):
        raise ValueError("MD 실행 모드와 플랫폼 정보가 일치하지 않습니다.")
    props = value.get("properties", {})
    allowed = {"DeviceIndex", "DeviceName", "Precision", "Threads", "OpenCLPlatformIndex"}
    if not isinstance(props, dict) or any(key not in allowed or not isinstance(val, str) or len(val) > 256 for key, val in props.items()):
        raise ValueError("MD 실행 장치 속성이 올바르지 않습니다.")
    return {"platform": name, "requested_platform": requested, "device_type": kind, "properties": props}


def validate_summary(content: bytes, manifest: dict, *, external: bool = True) -> dict:
    from adapters.md_protocol import validate_protocol, protocol_plan
    data = read_json(content)
    if external and data.get("exchange_id") != manifest["exchange_id"]:
        raise ValueError("결과의 exchange_id가 선택한 내보내기 기록과 다릅니다.")
    if data.get("pdb_sha256") != manifest["pdb_sha256"]:
        raise ValueError("결과의 입력 PDB SHA-256이 내보낸 구조와 다릅니다.")
    try:
        metrics = {key: _finite_number(data[key], key, 0) for key in METRIC_FIELDS}
        if not 0.01 - metrics["timestep_fs"] / 2_000_000 <= metrics["duration_ns"] <= 100 + metrics["timestep_fs"] / 2_000_000 or metrics["timestep_fs"] <= 0 or metrics["temperature_k"] <= 0:
            raise ValueError("MD 시간은 0.01~100ns, 시간 간격과 온도는 양수여야 합니다.")
        steps = data["steps"]
        if type(steps) is not int or steps <= 0 or not math.isclose(steps * metrics["timestep_fs"] / 1_000_000, metrics["duration_ns"], rel_tol=1e-8, abs_tol=1e-10):
            raise ValueError("MD 스텝 수·시간 간격·실행 시간이 일치하지 않습니다.")
        protocol = None
        stage_steps = None
        if data.get("protocol") is not None:
            protocol = validate_protocol(data["protocol"])
            if protocol["timestep_fs"] != metrics["timestep_fs"]:
                raise ValueError("프로토콜과 결과의 타임스텝이 다릅니다.")
            stage_steps = protocol_plan(protocol, metrics["duration_ns"])
            expected_times = [step * metrics["timestep_fs"] / 1000 for step in range(0, steps + 1, protocol["report_interval"])]
            if steps % protocol["report_interval"]:
                expected_times.append(steps * metrics["timestep_fs"] / 1000)
        elif manifest.get("recommended_parameters", {}).get("protocol") is not None:
            raise ValueError("이 패키지의 결과에는 실제 실행한 protocol 설정이 필요합니다.")
        mode, placeholder = data["mode"], data.get("is_placeholder", False)
        if mode not in ("mock", "real") or type(placeholder) is not bool or (mode == "real" and placeholder):
            raise ValueError("MD 실행 모드 또는 자리표시자 표시가 올바르지 않습니다.")
        if "is_mock" in data and (type(data["is_mock"]) is not bool or data["is_mock"] != (mode == "mock")):
            raise ValueError("MD 실행 모드와 is_mock 표시가 일치하지 않습니다.")
        series, fluctuations = data["rmsd_series"], data["rmsf_per_residue"]
        if not isinstance(series, list) or len(series) < 2 or not isinstance(fluctuations, list):
            raise ValueError("MD 시계열과 잔기별 RMSF 배열이 필요합니다.")
        clean_series = [{"time_ps": _finite_number(row["time_ps"], "RMSD 시각", 0),
                         "rmsd_angstrom": _finite_number(row["rmsd_angstrom"], "RMSD", 0)} for row in series]
        times = [row["time_ps"] for row in clean_series]
        if protocol and (len(times) != len(expected_times) or any(not math.isclose(a, b, abs_tol=1e-6) for a, b in zip(times, expected_times))):
            raise ValueError("리포트 간격과 RMSD 프레임 시각이 일치하지 않습니다.")
        if times[0] != 0 or any(a >= b for a, b in zip(times, times[1:])) or not math.isclose(times[-1], metrics["duration_ns"] * 1000, rel_tol=1e-8, abs_tol=1e-6):
            raise ValueError("RMSD 시각은 0부터 실행 종료 시각까지 엄격히 증가해야 합니다.")
        expected = {tuple(row[key] for key in COORDINATE_FIELDS[:3]): row for row in manifest["residue_coordinates"]}
        actual = {}
        for row in fluctuations:
            if (not isinstance(row["chain"], str) or type(row["residue_number"]) is not int
                    or not isinstance(row["insertion_code"], str) or not isinstance(row["residue"], str)):
                raise ValueError("RMSF 잔기 좌표의 자료형이 올바르지 않습니다.")
            key = tuple(row[field] for field in COORDINATE_FIELDS[:3])
            if key in actual or key not in expected or row["residue"] != expected[key]["residue"]:
                raise ValueError("RMSF 잔기 좌표·아미노산이 입력 PDB와 다르거나 중복됩니다.")
            actual[key] = {**expected[key], "rmsf_angstrom": _finite_number(row["rmsf_angstrom"], "RMSF", 0)}
        num_residues = data.get("num_residues", len(actual))
        if set(actual) != set(expected) or type(num_residues) is not int or num_residues != manifest["num_residues"]:
            raise ValueError("RMSF 잔기 수가 입력 PDB와 일치하지 않습니다.")
        if data.get("chain_id", manifest["chain_id"]) != manifest["chain_id"]:
            raise ValueError("결과의 체인 식별자가 입력 PDB와 다릅니다.")
        clean_rmsf = [actual[key] for key in expected]
        calculated = {"mean_rmsd_angstrom": sum(row["rmsd_angstrom"] for row in clean_series) / len(clean_series),
                      "final_rmsd_angstrom": clean_series[-1]["rmsd_angstrom"],
                      "mean_rmsf_angstrom": sum(row["rmsf_angstrom"] for row in clean_rmsf) / len(clean_rmsf)}
        if any(not math.isclose(metrics[key], value, rel_tol=1e-5, abs_tol=1e-5) for key, value in calculated.items()):
            raise ValueError("MD 요약 통계가 시계열·잔기별 값과 일치하지 않습니다.")
        log_hash = data.get("log_sha256")
        if log_hash is not None and (not isinstance(log_hash, str) or len(log_hash) != 64 or any(char not in "0123456789abcdef" for char in log_hash)):
            raise ValueError("MD 상태 로그의 SHA-256 형식이 올바르지 않습니다.")
        return {**metrics, **calculated, "steps": steps, "mode": mode, "is_placeholder": placeholder,
                "rmsd_series": clean_series, "rmsf_per_residue": clean_rmsf,
                "pdb_sha256": manifest["pdb_sha256"], "num_residues": manifest["num_residues"],
                "chain_id": manifest["chain_id"], "structure_source": manifest["structure_source"],
                "structure_id": manifest["structure_id"], "exchange_id": manifest.get("exchange_id"),
                "log_sha256": log_hash, "execution": _validate_execution(data.get("execution"), mode),
                "protocol": protocol, "stage_steps": stage_steps,
                "protocol_applied": mode == "real" if protocol else None,
                "production_ensemble": ("NPT" if stage_steps["npt_steps"] else "NVT") if stage_steps else None,
                "summary_path": "md_summary.json", "log_csv_path": None, "trajectory_path": None}
    except (KeyError, TypeError, AttributeError, ZeroDivisionError):
        raise ValueError("MD 요약 JSON의 필수 필드 또는 배열 형식이 올바르지 않습니다.") from None


def validate_log(content: bytes, summary: dict) -> None:
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError("비어 있지 않은 상태 로그 CSV를 20MB 이내로 선택해주세요.")
    if summary.get("log_sha256") and hashlib.sha256(content).hexdigest() != summary["log_sha256"]:
        raise ValueError("상태 로그 CSV의 SHA-256이 MD 요약에 기록된 값과 다릅니다.")
    aliases = {"time (ps)": "time_ps", "potential energy (kj/mole)": "potential_energy_kj_mol", "temperature (k)": "temperature_k"}
    try:
        rows = csv.reader(io.StringIO(content.decode("utf-8-sig")))
        header = [name.strip().lstrip("#").strip('"').lower() for name in next(rows)]
        header = [aliases.get(name, name) for name in header]
        required = {"step", "time_ps", "potential_energy_kj_mol", "temperature_k"}
        if len(set(header)) != len(header) or not required.issubset(header):
            raise ValueError("상태 로그에 스텝·시각·위치 에너지·온도 열이 필요합니다.")
        index = 0
        final_step = None
        for row in rows:
            if len(row) != len(header) or index >= len(summary["rmsd_series"]):
                raise ValueError("상태 로그의 행·열 수가 MD 요약과 맞지 않습니다.")
            values = {key: _finite_number(float(value), "상태 로그") for key, value in zip(header, row)}
            time_ps, step = values["time_ps"], values["step"]
            if (step < 0 or not step.is_integer() or values["temperature_k"] < 0
                    or not math.isclose(time_ps, summary["rmsd_series"][index]["time_ps"], rel_tol=1e-8, abs_tol=1e-6)
                    or not math.isclose(time_ps, step * summary["timestep_fs"] / 1000, rel_tol=1e-8, abs_tol=1e-6)):
                raise ValueError("상태 로그의 스텝·시각·온도가 MD 요약과 맞지 않습니다.")
            final_step = step
            index += 1
        if index != len(summary["rmsd_series"]) or final_step != summary["steps"]:
            raise ValueError("상태 로그의 프레임 수·마지막 스텝이 MD 요약과 맞지 않습니다.")
    except (UnicodeError, StopIteration, csv.Error):
        raise ValueError("상태 로그 CSV를 읽을 수 없습니다.") from None
