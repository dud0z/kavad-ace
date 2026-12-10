import { StrictMode } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { run, summary } from "../test/fixtures";
import { RunWorkspaceProvider } from "./RunWorkspace";
import { useRunWorkspace } from "./runWorkspaceContext";

vi.mock("../api");
function Probe() {
  const state = useRunWorkspace();
  return <><p>버전 {state.dataVersion}</p><p>{state.error}</p><button onClick={() => void state.refresh()}>상태 갱신</button></>;
}
function SelectionProbe() {
  const { sharedResidueId, sharedStructureId, setSharedResidueId } = useRunWorkspace();
  return <><output data-testid="shared-selection">{JSON.stringify({ sharedResidueId, sharedStructureId })}</output>
    <button onClick={() => setSharedResidueId?.({ chainId: "A", residueNumber: 42, insertionCode: "B" }, 11)}>관심 좌표 저장</button></>;
}
function ParametersProbe() {
  const { run, updateParameters } = useRunWorkspace();
  return <><output data-testid="saved-rules">{JSON.stringify(run.parameters_json?.custom_collection_rules ?? {})}</output>
    <button onClick={() => updateParameters?.({ custom_collection_rules: { gene: "SCAP" } })}>저장된 조건 반영</button></>;
}
beforeEach(() => { vi.resetAllMocks(); });

describe("분석 상태 동기화", () => {
  it("취소 요청 뒤에도 빠른 폴링을 유지하고 실제 종료 후 기본 주기로 돌아간다", async () => {
    vi.useFakeTimers();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const job = { id: "UI-CANCEL", run_id: 1, job_type: "ALIGNMENT", status: "CANCEL_REQUESTED" as const,
      progress: 35, queued_at: "2026-01-01" };
    vi.mocked(api.getRunSummary).mockResolvedValue(summary());
    vi.mocked(api.getRunJobs).mockResolvedValue([job]);
    render(<RunWorkspaceProvider run={run(1)}><Probe /></RunWorkspaceProvider>);
    await act(() => vi.advanceTimersByTimeAsync(0));
    const initialReads = vi.mocked(api.getRunJobs).mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(1499));
    expect(api.getRunJobs).toHaveBeenCalledTimes(initialReads);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(api.getRunJobs).toHaveBeenCalledTimes(initialReads + 1);
    vi.mocked(api.getRunJobs).mockResolvedValue([{ ...job, status: "CANCELLED" }]);
    await act(() => vi.advanceTimersByTimeAsync(1500));
    const terminalReads = vi.mocked(api.getRunJobs).mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(api.getRunJobs).toHaveBeenCalledTimes(terminalReads);
  });

  it("저장한 수집 조건은 화면 이동 뒤에도 유지하고 다른 Run에는 전달하지 않는다", async () => {
    vi.mocked(api.getRunSummary).mockResolvedValue(summary()); vi.mocked(api.getRunJobs).mockResolvedValue([]);
    const view = render(<RunWorkspaceProvider run={run(1)}><ParametersProbe /></RunWorkspaceProvider>);
    await userEvent.setup().click(screen.getByRole("button", { name: "저장된 조건 반영" }));
    view.rerender(<RunWorkspaceProvider run={run(1)}><ParametersProbe key="remounted" /></RunWorkspaceProvider>);
    expect(screen.getByTestId("saved-rules")).toHaveTextContent('"gene":"SCAP"');
    view.rerender(<RunWorkspaceProvider run={run(2)}><ParametersProbe /></RunWorkspaceProvider>);
    expect(screen.getByTestId("saved-rules")).toHaveTextContent("{}");
  });
  it("관심 잔기를 구조 ID와 함께 저장하고 다른 회차에는 노출하지 않는다", async () => {
    vi.mocked(api.getRunSummary).mockResolvedValue(summary());
    vi.mocked(api.getRunJobs).mockResolvedValue([]);
    const view = render(<RunWorkspaceProvider run={run(1)}><SelectionProbe /></RunWorkspaceProvider>);
    await userEvent.setup().click(screen.getByRole("button", { name: "관심 좌표 저장" }));
    expect(screen.getByTestId("shared-selection")).toHaveTextContent('"sharedStructureId":11');
    expect(screen.getByTestId("shared-selection")).toHaveTextContent('"insertionCode":"B"');
    view.rerender(<RunWorkspaceProvider run={run(2)}><SelectionProbe /></RunWorkspaceProvider>);
    expect(screen.getByTestId("shared-selection")).toHaveTextContent('"sharedResidueId":null');
  });
  it("StrictMode에서도 최초 요약과 작업 목록을 한 번만 조회한다", async () => {
    vi.mocked(api.getRunSummary).mockResolvedValue(summary());
    vi.mocked(api.getRunJobs).mockResolvedValue([]);
    render(<StrictMode><RunWorkspaceProvider run={run(1)}><Probe /></RunWorkspaceProvider></StrictMode>);
    await screen.findByText("버전 v1");
    expect(api.getRunSummary).toHaveBeenCalledTimes(1);
    expect(api.getRunJobs).toHaveBeenCalledTimes(1);
  });

  it("한 조회가 실패하면 다른 조회의 새 값만 부분적으로 반영하지 않는다", async () => {
    vi.mocked(api.getRunSummary).mockResolvedValueOnce(summary()).mockResolvedValueOnce({ ...summary(), data_version: "v2" });
    vi.mocked(api.getRunJobs).mockResolvedValueOnce([]).mockRejectedValueOnce(new Error("작업 목록 중단"));
    const user = userEvent.setup();
    render(<RunWorkspaceProvider run={run(1)}><Probe /></RunWorkspaceProvider>);
    await screen.findByText("버전 v1");
    await user.click(screen.getByRole("button", { name: "상태 갱신" }));
    await waitFor(() => expect(screen.getByText("작업 목록 중단")).toBeInTheDocument());
    expect(screen.getByText("버전 v1")).toBeInTheDocument();
    expect(screen.queryByText("버전 v2")).not.toBeInTheDocument();
  });
});
