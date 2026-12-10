"""MD 입력 조건과 단위 검증. 서버·외부 패키지에서 같은 계약을 사용한다."""
import math


PROTOCOL_FIELDS: dict[str, dict] = {
    "ph": {"label": "수소 추가 pH", "default": 7.0, "min": 0.0, "max": 14.0, "group": "전처리"},
    "padding_nm": {"label": "박스 패딩 (nm)", "default": 1.0, "exclusive_min": 0.0, "group": "시스템 구성"},
    "ionic_strength_molar": {"label": "이온 농도 (M)", "default": 0.15, "min": 0.0, "group": "시스템 구성"},
    "nonbonded_cutoff_nm": {"label": "비결합 절단 거리 (nm)", "default": 1.0, "exclusive_min": 0.0, "group": "시스템 구성"},
    "timestep_fs": {"label": "타임스텝 (fs)", "default": 2.0, "exclusive_min": 0.0, "group": "시뮬레이션 단계"},
    "report_interval": {"label": "리포트 간격 (steps)", "default": 1000, "min": 1, "integer": True, "group": "시뮬레이션 단계"},
    "nvt_equilibration_ps": {"label": "NVT 평형화 시간 (ps)", "default": 100.0, "min": 0.0, "group": "시뮬레이션 단계"},
    "npt_equilibration_ps": {"label": "NPT 평형화 시간 (ps)", "default": 100.0, "min": 0.0, "group": "시뮬레이션 단계"},
    "pressure_bar": {"label": "NPT 압력 (bar)", "default": 1.0, "exclusive_min": 0.0, "group": "시뮬레이션 단계"},
}
PROTOCOL_DEFAULTS: dict[str, float | int] = {key: field["default"] for key, field in PROTOCOL_FIELDS.items()}
MAX_MD_FRAMES = 100_000


def validate_protocol(value: dict | None, *, legacy: bool = False) -> dict:
    if value is not None and not isinstance(value, dict):
        raise ValueError("고급 프로토콜 설정은 객체여야 합니다.")
    if value and set(value) - set(PROTOCOL_DEFAULTS):
        raise ValueError("지원하지 않는 고급 프로토콜 항목이 있습니다. 변이 비교는 공개된 구조를 별도 입력하세요.")
    result = {**PROTOCOL_DEFAULTS}
    if legacy:
        result.update(nvt_equilibration_ps=0.0, npt_equilibration_ps=0.0)
    result.update(value or {})
    for key, number in result.items():
        spec = PROTOCOL_FIELDS[key]
        if type(number) not in (int, float) or not math.isfinite(number):
            raise ValueError(f"{spec['label']}: 유한한 숫자를 입력하세요.")
        if spec.get("integer") and type(number) is not int:
            raise ValueError(f"{spec['label']}: 정수를 입력하세요.")
        if (("min" in spec and number < spec["min"]) or ("max" in spec and number > spec["max"])
                or ("exclusive_min" in spec and number <= spec["exclusive_min"])):
            raise ValueError(f"{spec['label']}: 허용 범위를 벗어났습니다.")
    return result


def protocol_steps(duration_ps: float, timestep_fs: float) -> int:
    value = duration_ps * 1000 / timestep_fs
    if not math.isfinite(value) or value > 2**53 - 1:
        raise ValueError("요청 시간과 타임스텝으로 표현 가능한 스텝 수를 초과했습니다.")
    steps = round(value)
    if duration_ps > 0 and steps == 0:
        raise ValueError("실행 구간은 최소 한 타임스텝 이상이어야 합니다.")
    return steps


def protocol_plan(protocol: dict, duration_ns: float) -> dict:
    steps = protocol_steps(duration_ns * 1000, protocol["timestep_fs"])
    nvt = protocol_steps(protocol["nvt_equilibration_ps"], protocol["timestep_fs"])
    npt = protocol_steps(protocol["npt_equilibration_ps"], protocol["timestep_fs"])
    frames = math.ceil(steps / protocol["report_interval"]) + 1
    if frames > MAX_MD_FRAMES:
        raise ValueError(f"예상 프레임 {frames:,}개가 처리 한도 {MAX_MD_FRAMES:,}개를 초과합니다. 리포트 간격을 늘리세요. 결과를 자동으로 생략하지 않습니다.")
    return {"steps": steps, "nvt_steps": nvt, "npt_steps": npt, "total_steps": steps + nvt + npt, "frames": frames}
