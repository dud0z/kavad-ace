import { createContext, useContext } from "react";
import type { AnalysisRun, Job, RunSummary } from "../types";
import type { ResidueId } from "../lib/residue-selection";

export interface RunWorkspaceValue {
  run: AnalysisRun;
  summary: RunSummary | null;
  jobs: Job[];
  /** 서버 데이터가 바뀌면 달라지는 값. 하위 화면은 이 값이 바뀔 때만 다시 불러온다. */
  dataVersion: string;
  refresh: () => Promise<void>;
  /** 서버에 저장을 마친 설정을 화면 이동 후에도 유지한다. */
  updateParameters?: (parameters: NonNullable<AnalysisRun["parameters_json"]>) => void;
  error: string | null;
  loading: boolean;
  /** 상태 API가 제공한 서버 업로드 허용 용량. 알 수 없으면 표시값을 추정하지 않는다. */
  maxUploadMb?: number;
  sharedResidueId?: ResidueId | null;
  /** 번호가 같아도 서로 다른 구조 사이에서는 선택을 전파하지 않는다. */
  sharedStructureId?: number | null;
  setSharedResidueId?: (id: ResidueId | null, structureId?: number | null) => void;
}

export const RunWorkspaceContext = createContext<RunWorkspaceValue | null>(null);

export function useRunWorkspace(): RunWorkspaceValue {
  const ctx = useContext(RunWorkspaceContext);
  if (!ctx) throw new Error("useRunWorkspace must be used within RunWorkspaceProvider");
  return ctx;
}
