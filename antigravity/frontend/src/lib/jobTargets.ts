import type { WorkspaceTab } from "./moduleRegistry";

export interface JobTarget { tab: WorkspaceTab; sub?: string }

/** 작업을 실행하고 결과를 확인하는 모듈 화면. 작업 패널에서 해당 화면으로 바로 이동할 때 쓴다. */
const TARGETS: Record<string, JobTarget> = {
  NCBI_COLLECT: { tab: "step1", sub: "list" },
  UPLOAD_VALIDATE: { tab: "step1", sub: "collect" },
  UPLOAD_COMMIT: { tab: "step1", sub: "list" },
  ALIGNMENT: { tab: "step1", sub: "align" },
  RCSB_SEARCH: { tab: "step2" },
  CHAIN_EXTRACT: { tab: "step2" },
  STRUCTURE_PREDICT: { tab: "step3" },
  EXTERNAL_STRUCTURE_EXPORT: { tab: "step3" },
  EXTERNAL_STRUCTURE_IMPORT: { tab: "step3" },
  MD_SIMULATION: { tab: "md" },
  EXTERNAL_MD_EXPORT: { tab: "md" },
  EXTERNAL_MD_IMPORT: { tab: "md" },
  BCELL_PREDICT: { tab: "step4" },
  TCELL_PREDICT: { tab: "step4" },
};

export function jobTarget(jobType: string): JobTarget | null {
  return TARGETS[jobType] ?? null;
}
