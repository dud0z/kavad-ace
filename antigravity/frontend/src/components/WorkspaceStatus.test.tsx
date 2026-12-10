import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { RunWorkspaceContext, type RunWorkspaceValue } from "../context/runWorkspaceContext";
import { ToastProvider } from "../context/Toast";
import { run, summary } from "../test/fixtures";
import type { Job } from "../types";
import { JobDrawer } from "./JobDrawer";
import { WorkspaceStatus } from "./Workspace";

vi.mock("../api");
vi.mock("./step1/Step1SequenceView", () => ({ Step1SequenceView: () => null }));
vi.mock("./step2/Step2StructureView", () => ({ Step2StructureView: () => null }));
vi.mock("./step3/Step3PredictView", () => ({ Step3PredictView: () => null }));
vi.mock("./step4/Step4EpitopeView", () => ({ Step4EpitopeView: () => null }));
const openJobs = vi.fn();
const job = (id: string, status: Job["status"], queuedAt: string, jobType: string): Job => ({
  id, run_id: 1, job_type: jobType, status, progress: 35, queued_at: queuedAt,
});
const recent = job("recent", "RUNNING", "2026-01-03T09:00:00Z", "RCSB_SEARCH");
const older = job("older", "FAILED", "2026-01-02T09:00:00Z", "CHAIN_EXTRACT");
const oldest = job("oldest", "SUCCEEDED", "2026-01-01T09:00:00Z", "NCBI_COLLECT");
const state = (): RunWorkspaceValue => ({
  run: run(1), summary: { ...summary(), status: "STEP2_COMPLETED", jobs: { RUNNING: 1, CANCEL_REQUESTED: 1, QUEUED: 1, FAILED: 2 } },
  jobs: [oldest, recent, older], dataVersion: "status", refresh: async () => {}, error: null, loading: false,
});
function page(value: RunWorkspaceValue, withDrawer = false) {
  return <ToastProvider><RunWorkspaceContext.Provider value={value}>
    {withDrawer ? <JobDrawer renderTrigger={(open) => <WorkspaceStatus onOpenJobs={open} />} /> : <WorkspaceStatus onOpenJobs={openJobs} />}
  </RunWorkspaceContext.Provider></ToastProvider>;
}
beforeEach(() => vi.resetAllMocks());

it("현재 회차·상태별 건수와 최신 두 작업을 목록 진입 없이 표시한다", async () => {
  const user = userEvent.setup();
  render(page(state()));
  const status = screen.getByRole("region", { name: "현재 작업 현황" });
  expect(within(status).getByRole("heading", { name: "분석 #1" })).toBeInTheDocument();
  expect(within(status).getByText("실험 구조 준비됨")).toBeInTheDocument();
  expect(within(status).getByLabelText("진행 2건")).toBeInTheDocument();
  expect(within(status).getByLabelText("대기 1건")).toBeInTheDocument();
  expect(within(status).getByLabelText("실패 2건")).toBeInTheDocument();
  const jobs = within(status).getByRole("list", { name: "최근 작업" });
  expect(within(jobs).getAllByRole("listitem")).toHaveLength(2);
  expect(jobs).not.toHaveTextContent("NCBI 서열 수집");
  await user.click(within(jobs).getByRole("button", { name: "RCSB 구조 검색 · 실행 중 35% 작업 상세 열기" }));
  expect(openJobs).toHaveBeenCalledWith("recent");
  expect(api.getJob).not.toHaveBeenCalled();
});

it("최초 조회 전이나 실패 시 0건·작업 없음으로 표시하지 않고 기존 값에는 갱신 실패를 표시한다", () => {
  const first = { ...state(), summary: null, jobs: [], loading: true };
  const { rerender } = render(page(first));
  expect(screen.getByText("상태 확인 중")).toBeInTheDocument();
  expect(screen.getByLabelText("진행 —건")).toBeInTheDocument();
  expect(screen.queryByText("작업 없음")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "작업 목록" })).toBeDisabled();
  rerender(page({ ...first, loading: false, error: "조회 실패" }));
  expect(screen.getByText("상태 미확인")).toBeInTheDocument();
  expect(screen.getByText("조회 실패")).toBeInTheDocument();
  rerender(page({ ...state(), error: "연결 끊김" }));
  expect(screen.getByText("갱신 실패 · 마지막 확인값")).toBeInTheDocument();
  expect(screen.getByLabelText("실패 2건")).toBeInTheDocument();
});

it("미등록 상태·진행률은 미확인으로 표시하고 성공한 빈 목록에서만 작업 없음을 표시한다", () => {
  const current = state();
  const { rerender } = render(page({ ...current, summary: { ...summary(), status: "FUTURE" }, jobs: [{ ...recent, progress: Number.NaN }] }));
  expect(screen.getByText("상태 미확인")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /실행 중 진행률 미확인 작업 상세 열기/ })).toBeInTheDocument();
  rerender(page({ ...current, summary: summary(), jobs: [] }));
  expect(screen.getByText("작업 없음")).toBeInTheDocument();
  expect(screen.getByLabelText("진행 0건")).toBeInTheDocument();
});

it("최근 작업을 누르면 기존 작업 모달에서 해당 작업의 상세를 바로 연다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.getJob).mockResolvedValue({ ...recent, logs: "일반 소프트웨어 작업 로그" });
  render(page(state(), true));
  await user.click(screen.getByRole("button", { name: "RCSB 구조 검색 · 실행 중 35% 작업 상세 열기" }));
  const dialog = screen.getByRole("dialog", { name: "작업 목록 (3)" });
  expect(dialog).toBeInTheDocument();
  await waitFor(() => expect(api.getJob).toHaveBeenCalledWith("recent"));
  expect(await within(dialog).findByText("일반 소프트웨어 작업 로그")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: /RCSB 구조 검색.*실행 중/ })).toHaveAttribute("aria-pressed", "true");
});

it("밀집 상태 줄에서도 샘플 경고·이전 설정과 새 분석 경로를 숨기지 않는다", async () => {
  const user = userEvent.setup();
  const onNewRun = vi.fn();
  const current = state();
  render(<RunWorkspaceContext.Provider value={{ ...current, summary: {
    ...current.summary!, adapter_mode: "mock", profile: { code: "UI", version: "1", latest_version: "2", outdated: true },
  } }}><WorkspaceStatus onOpenJobs={openJobs} onNewRun={onNewRun} /></RunWorkspaceContext.Provider>);
  const status = screen.getByRole("region", { name: "현재 작업 현황" });
  expect(status).toHaveTextContent("샘플 데이터 모드 · 연구 결과 사용 금지");
  expect(status).toHaveTextContent("이전 설정 UI v1");
  await user.click(within(status).getByRole("button", { name: "최신 설정으로 새 분석" }));
  expect(onNewRun).toHaveBeenCalledOnce();
  expect(within(status).getByRole("list", { name: "최근 작업" })).toBeInTheDocument();
});
