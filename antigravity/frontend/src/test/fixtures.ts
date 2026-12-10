import type { AnalysisRun, Health, AntigenProfile, Project, RunSummary } from "../types";

// 공통 UI 상태를 검증하는 메타데이터만 사용한다. 서열·생물학적 분석 결과는 포함하지 않는다.
export const profile: AntigenProfile = {
  id: 1, code: "DEMO", name: "화면 확인", version: "1.0", target_protein: "공개 레코드",
  collection_rules_json: {}, host_categories_json: {}, cvv_config_json: {}, active: true,
};
export const health: Health = {
  status: "ok", version: "1.0", adapter_mode: "mock", alignment_engine: "builtin",
  mafft: { available: false, version: null }, ncbi_email_configured: false, ncbi_api_key_configured: false, max_upload_mb: 50,
};
export function project(id: number): Project {
  return { id, name: `프로젝트 ${id}`, pathogen_profile_id: 1, owner_name: "테스트", status: "ACTIVE", created_at: "2026-01-01", profile };
}
export function run(id: number, projectId = id): AnalysisRun {
  return { id, project_id: projectId, profile_snapshot_json: { code: "DEMO", version: "1.0" }, status: "INITIALIZED", started_at: "2026-01-01" };
}
export function summary(id = 1): RunSummary {
  return {
    run_id: id, status: "INITIALIZED", adapter_mode: "mock", profile: { outdated: false },
    sequences: { total: 0, ncbi: 0, gisaid: 0, restricted: 0, mock: 0 }, unmapped_hosts: 0,
    alignment: null, structures: { candidates: 0, representative: null }, jobs: {}, artifacts: 0, data_version: `v${id}`,
  };
}
export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
