import { useState, type ReactNode } from "react";
import type { ResidueId } from "../lib/residue-selection";
import { getRunJobs, getRunSummary } from "../api";
import { usePolling } from "../hooks/usePolling";
import type { AnalysisRun } from "../types";
import { useLoader } from "../hooks/useLoader";
import { RunWorkspaceContext } from "./runWorkspaceContext";
import { isActiveJobStatus } from "../lib/jobStatus";

/**
 * Run 단위 상태 허브: 요약/Job 목록을 한 곳에서 폴링한다.
 * (각 화면이 4초마다 개별 폴링하던 구조를 대체 - 실행 중 Job이 있을 때만 빠르게 폴링)
 */
export function RunWorkspaceProvider({ run, children, maxUploadMb }: { run: AnalysisRun; children: ReactNode; maxUploadMb?: number }) {
  const [savedParams, setSavedParams] = useState<{ runId: number; parameters: NonNullable<AnalysisRun["parameters_json"]> } | null>(null);
  const parameters = savedParams?.runId === run.id ? savedParams.parameters : {};
  const currentRun = { ...run, parameters_json: { ...run.parameters_json, ...parameters } };
  const updateParameters = (updates: NonNullable<AnalysisRun["parameters_json"]>) => setSavedParams(previous => ({
    runId: run.id, parameters: { ...(previous?.runId === run.id ? previous.parameters : {}), ...updates },
  }));
  const [selection, setSelection] = useState<{ runId: number; structureId: number | null; id: ResidueId | null } | null>(null);
  const setSharedResidueId = (id: ResidueId | null, structureId?: number | null) => setSelection({ runId: run.id, structureId: structureId ?? null, id });
  const state = useLoader(async () => {
    const [summary, jobs] = await Promise.all([getRunSummary(run.id), getRunJobs(run.id)]);
    return { summary, jobs };
  }, [run.id], { keepPreviousData: false, autoLoad: false });
  const summary = state.data?.summary ?? null;
  const jobs = state.data?.jobs ?? [];
  const refresh = state.reload;

  const active = jobs.some((j) => isActiveJobStatus(j.status));
  usePolling(refresh, active ? 1500 : 5000);

  return (
    <RunWorkspaceContext.Provider value={{ run: currentRun, summary, jobs, dataVersion: summary?.data_version ?? "", refresh, updateParameters, error: state.error, loading: state.loading, maxUploadMb,
      sharedResidueId: selection?.runId === run.id ? selection.id : null,
      sharedStructureId: selection?.runId === run.id ? selection.structureId : null, setSharedResidueId }}>
      {children}
    </RunWorkspaceContext.Provider>
  );
}

