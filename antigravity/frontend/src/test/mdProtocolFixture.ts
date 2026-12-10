import type { MdProtocolInfo } from "../types";

export const mdProtocolInfo: MdProtocolInfo = {
  "fields": {
    "ph": {
      "label": "수소 추가 pH",
      "default": 7.0,
      "min": 0.0,
      "max": 14.0,
      "group": "전처리"
    },
    "padding_nm": {
      "label": "박스 패딩 (nm)",
      "default": 1.0,
      "exclusive_min": 0.0,
      "group": "시스템 구성"
    },
    "ionic_strength_molar": {
      "label": "이온 농도 (M)",
      "default": 0.15,
      "min": 0.0,
      "group": "시스템 구성"
    },
    "nonbonded_cutoff_nm": {
      "label": "비결합 절단 거리 (nm)",
      "default": 1.0,
      "exclusive_min": 0.0,
      "group": "시스템 구성"
    },
    "timestep_fs": {
      "label": "타임스텝 (fs)",
      "default": 2.0,
      "exclusive_min": 0.0,
      "group": "시뮬레이션 단계"
    },
    "report_interval": {
      "label": "리포트 간격 (steps)",
      "default": 1000,
      "min": 1,
      "integer": true,
      "group": "시뮬레이션 단계"
    },
    "nvt_equilibration_ps": {
      "label": "NVT 평형화 시간 (ps)",
      "default": 100.0,
      "min": 0.0,
      "group": "시뮬레이션 단계"
    },
    "npt_equilibration_ps": {
      "label": "NPT 평형화 시간 (ps)",
      "default": 100.0,
      "min": 0.0,
      "group": "시뮬레이션 단계"
    },
    "pressure_bar": {
      "label": "NPT 압력 (bar)",
      "default": 1.0,
      "exclusive_min": 0.0,
      "group": "시뮬레이션 단계"
    }
  },
  "defaults": {
    "ph": 7.0,
    "padding_nm": 1.0,
    "ionic_strength_molar": 0.15,
    "nonbonded_cutoff_nm": 1.0,
    "timestep_fs": 2.0,
    "report_interval": 1000,
    "nvt_equilibration_ps": 100.0,
    "npt_equilibration_ps": 100.0,
    "pressure_bar": 1.0
  },
  "max_frames": 100000
};
