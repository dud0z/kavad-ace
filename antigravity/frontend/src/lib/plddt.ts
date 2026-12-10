import type { Tone } from "./format";

/**
 * pLDDT(예측 신뢰도) 구간 정의.
 *
 * 색상은 AlphaFold/ColabFold가 쓰는 관례 색이며 KRDS 팔레트가 아니다.
 * 3D 뷰어(WebGL)가 같은 값으로 모델을 칠하므로, 범례·막대·뷰어가 어긋나지 않도록
 * 이 파일을 단일 출처로 삼는다. 등급은 색 외에 이름(label)으로도 항상 함께 표기한다.
 */
export interface PlddtBand {
  key: "veryHigh" | "confident" | "low" | "veryLow";
  label: string;
  range: string;
  /** AlphaFold 관례 색 (Mol*의 신뢰도 색상과 동일) */
  color: string;
  /** 표·배지에 쓰는 KRDS 색 계열 */
  tone: Tone;
}

export const PLDDT_BANDS: PlddtBand[] = [
  { key: "veryHigh", label: "매우 높음", range: "90 이상", color: "#0053d6", tone: "primary" },
  { key: "confident", label: "양호", range: "70 이상 · 90 미만", color: "#65cbf3", tone: "info" },
  { key: "low", label: "낮음", range: "50 이상 · 70 미만", color: "#ffdb13", tone: "warning" },
  { key: "veryLow", label: "매우 낮음", range: "50 미만", color: "#ff7d45", tone: "danger" },
];

export function plddtBand(score: number): PlddtBand {
  if (score >= 90) return PLDDT_BANDS[0];
  if (score >= 70) return PLDDT_BANDS[1];
  if (score >= 50) return PLDDT_BANDS[2];
  return PLDDT_BANDS[3];
}
