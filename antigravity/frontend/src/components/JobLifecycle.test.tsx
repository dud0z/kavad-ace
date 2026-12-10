import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { ToastProvider } from "../context/Toast";
import { run, summary } from "../test/fixtures";
import type { Job, JobStatus } from "../types";
import { AlignmentPanel } from "./step1/AlignmentPanel";
import { NcbiCollectCard } from "./step1/NcbiCollectCard";
import { Step2StructureView } from "./step2/Step2StructureView";
import { Step3PredictView } from "./step3/Step3PredictView";
import { Step4EpitopeView } from "./step4/Step4EpitopeView";

vi.mock("../api");
vi.mock("./step2/ProteinViewer3D", () => ({ ProteinViewer3D: () => null }));

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.previewNcbiQuery).mockResolvedValue({ query: "UI_QUERY", mode: "mock", estimated_count: 1 });
  vi.mocked(api.getPdbCandidates).mockResolvedValue([{
    id: 1, run_id: 1, source: "RCSB", pdb_id: "UI_1", is_representative: false, created_at: "2026-01-01",
    metadata_json: { chains: [{ id: "A", residues: 1, atoms: 1 }] },
  }]);
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: false });
  vi.mocked(api.getPredictedStructure).mockResolvedValue(null);
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([]);
});

function page(child: ReactNode, jobType: string, status: JobStatus) {
  const currentRun = run(1);
  currentRun.profile_snapshot_json = {
    collection_rules: { query: "UI_QUERY" }, structure_rules: { query: "UI_QUERY" },
    cvv_config: { sequence: "UI_REFERENCE_MARKER" },
  };
  const currentSummary = summary();
  currentSummary.sequences.total = 1;
  const job: Job = { id: "UI-JOB", run_id: 1, job_type: jobType, status, progress: 35, queued_at: "2026-01-01" };
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: currentRun, summary: currentSummary, jobs: [job], dataVersion: "v1", refresh: async () => {}, error: null, loading: false,
  }}>{child}</RunWorkspaceContext.Provider></ToastProvider>;
}

const cases = [
  { type: "NCBI_COLLECT", label: "수집", view: <NcbiCollectCard />, button: /^(NCBI 서열 수집 시작|수집 작업 대기 중…|수집 작업 실행 중…)$/,
    open: async () => { await screen.findByText("UI_QUERY"); } },
  { type: "ALIGNMENT", label: "정렬", view: <AlignmentPanel reference={{ spec: { type: "profile" }, label: "기준" }} onReferenceChange={() => {}} />,
    button: /^(정렬 대기 중…|정렬 실행 중…|정렬 · Identity 계산)$/ },
  { type: "RCSB_SEARCH", label: "구조 검색", view: <Step2StructureView />, button: /^(검색 대기 중…|검색 중…|검색 실행)$/,
    open: async () => { await userEvent.setup().click(screen.getByRole("button", { name: /^구조 검색 (설정·실행|중 · 설정 보기|대기 중 · 설정 보기)$/ })); } },
  { type: "CHAIN_EXTRACT", label: "체인 추출", view: <Step2StructureView />, button: /UI_1 체인 A 승인 · 추출/,
    open: async () => { await screen.findByRole("button", { name: /UI_1 체인 A 승인 · 추출/ }); } },
  { type: "STRUCTURE_PREDICT", label: "구조 예측", view: <Step3PredictView />, button: /^(예측 대기 중…|예측 실행 중…|ColabFold 예측 실행)$/,
    open: async () => { await userEvent.setup().click(screen.getByRole("button", { name: /^(예측 실행 중 · 설정 보기|예측 대기 중 · 설정 보기|예측 설정·실행)$/ })); } },
  { type: "TCELL_PREDICT", label: "T-cell 예측", view: <Step4EpitopeView />, button: /^(예측 대기 중…|예측 실행 중…|T-cell 예측 실행)$/,
    open: async () => { await userEvent.setup().click(screen.getByRole("button", { name: /^(분석 설정·실행|T-cell 예측 (대기|실행) 중 · 설정 보기)$/ })); } },
];

it.each(cases)("$label 버튼은 취소 요청 뒤 종료가 확인될 때까지 비활성이다", async testCase => {
  const view = render(page(testCase.view, testCase.type, "QUEUED"));
  await testCase.open?.();
  for (const status of ["QUEUED", "RUNNING", "CANCEL_REQUESTED"] as const) {
    view.rerender(page(testCase.view, testCase.type, status));
    expect(screen.getByRole("button", { name: testCase.button })).toBeDisabled();
  }
  view.rerender(page(testCase.view, testCase.type, "CANCELLED"));
  await waitFor(() => expect(screen.getByRole("button", { name: testCase.button })).toBeEnabled());
  expect(api.triggerNcbiCollection).not.toHaveBeenCalled();
  expect(api.triggerAlignment).not.toHaveBeenCalled();
  expect(api.triggerStructureSearch).not.toHaveBeenCalled();
  expect(api.approveStructure).not.toHaveBeenCalled();
  expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  expect(api.triggerTCellPrediction).not.toHaveBeenCalled();
});
