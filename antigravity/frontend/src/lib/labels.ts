import type { AnalysisRun, Project } from "../types";

export const JOB_LABEL: Record<string, string> = {
  NCBI_COLLECT: "NCBI 서열 수집",
  UPLOAD_VALIDATE: "업로드 파일 검증",
  UPLOAD_COMMIT: "업로드 파일 적재",
  ALIGNMENT: "정렬 · CVV 비교",
  RCSB_SEARCH: "RCSB 구조 검색",
  CHAIN_EXTRACT: "체인 추출",
  STRUCTURE_PREDICT: "구조 예측 (ColabFold)",
  EXTERNAL_STRUCTURE_EXPORT: "공개 벤치마크 입력 내보내기",
  EXTERNAL_STRUCTURE_IMPORT: "외부 구조 결과 가져오기",
  MD_SIMULATION: "분자동역학(MD)",
  EXTERNAL_MD_EXPORT: "외부 GPU MD 패키지 내보내기",
  EXTERNAL_MD_IMPORT: "외부 MD 결과 가져오기",
  BCELL_PREDICT: "B-cell 에피토프 예측 (DiscoTope-3.0)",
  TCELL_PREDICT: "T-cell 결합 예측 (MHC)",
};

export function projectDisplayName(p: Project): string {
  if (!p.profile || p.profile.code === "CUSTOM") return p.name;
  const version = p.profile?.version;
  if (!version) return p.name;
  const suffix = `(v${version})`;
  return p.name.endsWith(suffix) ? p.name : `${p.name} ${suffix}`;
}

export function projectTargetLabel(p: Project): string {
  if (p.profile && p.profile.code !== "CUSTOM") return p.profile.code;
  return p.description?.split(/\r?\n/)[0].match(/^대상 단백질: (.+)$/)?.[1] || "자유 설정";
}

export function runLabel(r: AnalysisRun): string {
  const label = r.parameters_json?.label;
  const snap = r.profile_snapshot_json;
  const target = !snap.code || snap.code === "CUSTOM" || snap.is_custom
    ? r.parameters_json?.target_protein || (snap.target_protein !== "사용자 지정 항원" ? snap.target_protein : null) || "자유 설정" : snap.code;
  return `분석 #${r.id}${label ? ` · ${label}` : ""} (${target})`;
}

