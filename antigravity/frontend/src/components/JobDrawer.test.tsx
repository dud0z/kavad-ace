import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { ToastProvider } from "../context/Toast";
import { run, summary } from "../test/fixtures";
import { jobResources } from "../test/resourceFixtures";
import type { Job, JobExecution } from "../types";
import { JobDrawer } from "./JobDrawer";

vi.mock("../api");
beforeEach(() => vi.resetAllMocks());

async function openJob(job: Job) {
  vi.mocked(api.getJob).mockResolvedValue(job);
  const view = render(page(job));
  await userEvent.setup().click(screen.getByRole("button", { name: "작업 열기" }));
  return { ...view, dialog: screen.getByRole("dialog", { name: "작업 목록 (1)" }) };
}

function page(job: Job, otherJobs: Job[] = []) {
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: run(1), summary: summary(), jobs: [job, ...otherJobs], dataVersion: "v1", refresh: async () => {}, error: null, loading: false,
  }}><JobDrawer renderTrigger={open => <button onClick={() => open(job.id)}>작업 열기</button>} /></RunWorkspaceContext.Provider></ToastProvider>;
}

const job: Job = { id: "UI-JOB", run_id: 1, job_type: "ALIGNMENT", status: "FAILED", progress: 35, queued_at: "2026-01-01",
  error_class: "UI_ERROR", error_message: "개발 검사 오류" };
const execution: JobExecution = { state: "RUNNING", termination_confirmed: false, stop_reason: null,
  started_at: "2026-01-01T00:00:00Z", heartbeat_at: null, ended_at: null, ram_limit_bytes: 1024 ** 3,
  observed_peak_rss_bytes: null, memory_enforcement: "observed_rss" };

it("실패한 작업의 막대는 마지막 실제 진행률을 유지한다", async () => {
  const { dialog } = await openJob(job);
  const progress = within(dialog).getByRole("progressbar", { name: "진행률" });
  expect(progress).toHaveAttribute("aria-valuenow", "35");
  expect(progress).toHaveAttribute("aria-valuetext", "35%");
  expect(progress.firstElementChild).toHaveStyle({ width: "35%" });
});

it("실패한 작업의 진행률이 없으면 100%로 추정하지 않는다", async () => {
  const { dialog } = await openJob({ ...job, progress: Number.NaN });
  const progress = within(dialog).getByRole("progressbar", { name: "진행률" });
  expect(progress).not.toHaveAttribute("aria-valuenow");
  expect(progress).toHaveAttribute("aria-valuetext", "진행률 미확인");
});

it("취소 중에는 실제 종료 확인 대기를 알리고 재시도·중복 취소를 막는다", async () => {
  const { dialog } = await openJob({ ...job, status: "CANCEL_REQUESTED" });
  expect(within(dialog).getByText("취소를 요청했습니다. 실제 작업 종료를 확인할 때까지 기다려 주세요.")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "취소 중 · 종료 확인 대기" })).toBeDisabled();
  expect(within(dialog).queryByRole("button", { name: "재시도" })).not.toBeInTheDocument();
  expect(api.cancelJob).not.toHaveBeenCalled();
  expect(api.retryJob).not.toHaveBeenCalled();
});

it("상세 캐시가 실행 중이어도 목록의 취소 요청과 종료 확인 상태를 유지한다", async () => {
  const { dialog, rerender } = await openJob({ ...job, status: "RUNNING" });
  await within(dialog).findByRole("button", { name: "취소" });
  rerender(page({ ...job, status: "CANCEL_REQUESTED" }));
  expect(within(dialog).getByRole("button", { name: "취소 중 · 종료 확인 대기" })).toBeDisabled();
  rerender(page({ ...job, status: "CANCELLED" }));
  expect(within(dialog).queryByRole("button", { name: /^(취소|취소 중 · 종료 확인 대기)$/ })).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeEnabled();
});

it("취소 응답 후 목록 갱신이 늦어도 같은 취소를 다시 요청하지 않는다", async () => {
  vi.mocked(api.cancelJob).mockResolvedValue({ status: "CANCEL_REQUESTED" });
  const { dialog } = await openJob({ ...job, status: "RUNNING" });
  await userEvent.setup().click(within(dialog).getByRole("button", { name: "취소" }));
  expect(await within(dialog).findByRole("button", { name: "취소 중 · 종료 확인 대기" })).toBeDisabled();
  expect(api.cancelJob).toHaveBeenCalledExactlyOnceWith("UI-JOB");
});

it("같은 유형의 작업이 취소 중이면 이전 실패 작업도 재시도할 수 없다", async () => {
  const { rerender } = await openJob(job);
  const cancelling: Job = { ...job, id: "UI-CANCELLING", status: "CANCEL_REQUESTED" };
  rerender(page(job, [cancelling]));
  const dialog = screen.getByRole("dialog", { name: "작업 목록 (2)" });
  await userEvent.setup().click(within(dialog).getByRole("button", { name: /UI-JOB/ }));
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  rerender(page(job, [{ ...cancelling, status: "CANCELLED" }]));
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeEnabled();
  expect(api.retryJob).not.toHaveBeenCalled();
});

it("재시도 응답 뒤 새 작업 목록이 도착하기 전에는 다시 등록하지 않는다", async () => {
  vi.mocked(api.retryJob).mockResolvedValue({ job_id: "UI-RETRY", job_type: "ALIGNMENT", run_id: 1, status: "QUEUED" });
  const { dialog, rerender } = await openJob(job);
  await userEvent.setup().click(within(dialog).getByRole("button", { name: "재시도" }));
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  expect(api.retryJob).toHaveBeenCalledExactlyOnceWith("UI-JOB");
  rerender(page(job, [{ ...job, id: "UI-RETRY", status: "CANCELLED" }]));
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeEnabled();
});

it("결과가 저장되어도 프로세스 정리 중에는 완료로 표시하거나 취소하지 않는다", async () => {
  const { dialog } = await openJob({ ...job, status: "RUNNING", progress: 100, result_committed: true, execution });
  expect(within(dialog).getByText("결과 저장 완료 · 실행 프로세스 정리 확인 중")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "정리 확인 대기" })).toBeDisabled();
  expect(within(dialog).queryByRole("button", { name: "재시도" })).not.toBeInTheDocument();
  expect(within(dialog).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  expect(within(dialog).getAllByText("정리 확인 중")).toHaveLength(2);
  expect(api.cancelJob).not.toHaveBeenCalled();
});

it("종료 미확인은 실패 상태에서도 재시도와 자원 반환을 보류한다", async () => {
  const { dialog } = await openJob({ ...job, execution: { ...execution, state: "UNVERIFIED", stop_reason: "PROCESS_EXIT_UNVERIFIED" } });
  expect(within(dialog).getByText(/확인될 때까지 재시도와 입력 삭제를 막고 자원을 계속 잡아 둡니다/)).toBeInTheDocument();
  // 사용자가 풀 수 없는 상태이므로 누구에게 무엇을 전달할지 알려 주고, 운영 명령은 보여 주지 않는다.
  expect(within(dialog).getByText(/관리자에게 작업 ID/)).toHaveTextContent("UI-JOB");
  expect(within(dialog).queryByText(/reconcile_stopped_worker/)).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "종료 미확인 · 관리자 확인 필요" })).toBeDisabled();
  expect(within(dialog).queryByText(/OOM|메모리 부족으로 종료/)).not.toBeInTheDocument();
});

it.each(["RESOURCE_LIMIT_RAM", "RESOURCE_LIMIT_TIME"])("%s 중단 요청은 종료 전까지 중복 취소를 막는다", async reason => {
  const { dialog } = await openJob({ ...job, status: "RUNNING", execution: { ...execution, state: "STOPPING", stop_reason: reason } });
  expect(within(dialog).getByText(reason === "RESOURCE_LIMIT_RAM" ? "메모리 한도 초과 · 중단 확인 중" : "실행 시간 한도 초과 · 중단 확인 중")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "중단 중 · 종료 확인 대기" })).toBeDisabled();
});

it("큐 전달 실패는 자동 재전달 대기와 취소 가능 상태로 안내한다", async () => {
  const { dialog } = await openJob({ ...job, status: "QUEUED", delivery: { state: "RETRY_WAIT", attempts: 2,
    error_code: "QUEUE_UNAVAILABLE", next_attempt_at: "2026-01-01T00:00:30Z" } });
  expect(within(dialog).getByText("작업 큐 전달 지연 · 자동 재전달 대기")).toBeInTheDocument();
  expect(within(dialog).getByText(/자동으로 다시 전달하며 대기 중인 작업은 취소할 수 있습니다/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "취소" })).toBeEnabled();
});

it("관측되지 않은 메모리는 0으로 만들지 않으며 종료 확인 후에는 재시도할 수 있다", async () => {
  const { dialog } = await openJob({ ...job, execution: { ...execution, state: "EXITED", termination_confirmed: true,
    ended_at: "2026-01-01T00:01:00Z", ram_limit_bytes: 0 } });
  await userEvent.setup().click(within(dialog).getByText("실행 상세"));
  expect(within(dialog).getByText("최대 사용 메모리").nextElementSibling).toHaveTextContent("측정값 없음");
  expect(within(dialog).getByText("메모리 한도").nextElementSibling).toHaveTextContent("0 B");
  expect(within(dialog).getByText("종료 확인").nextElementSibling).not.toHaveTextContent("미확인");
  expect(within(dialog).getByText(/운영체제가 강제하는 메모리 상한이 아니므로/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeEnabled();
});

it("목록에서 확인된 결과 저장을 상세 캐시가 이전 실행 상태로 되돌리지 않는다", async () => {
  const { dialog, rerender } = await openJob({ ...job, status: "RUNNING", execution });
  await within(dialog).findByRole("button", { name: "취소" });
  rerender(page({ ...job, status: "RUNNING", result_committed: true, execution }));
  expect(within(dialog).getByRole("button", { name: "정리 확인 대기" })).toBeDisabled();
});

it("서버가 허용한 RAM 등급만 선택하고 새 작업 재시도 본문에 담는다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.retryJob).mockResolvedValue({ job_id: "UI-GRADE-RETRY", job_type: "ALIGNMENT", run_id: 1, status: "QUEUED" });
  const resources = jobResources(); resources.reservation.state = "RELEASED";
  const { dialog } = await openJob({ ...job, resources, execution: { ...execution, state: "EXITED", termination_confirmed: true } });
  const select = within(dialog).getByLabelText("재시도 메모리 등급");
  expect(within(select).queryByRole("option", { name: /large/ })).not.toBeInTheDocument();
  await user.selectOptions(select, "medium");
  await user.click(within(dialog).getByRole("button", { name: "재시도" }));
  expect(api.retryJob).toHaveBeenCalledExactlyOnceWith(job.id, { ram_grade: "medium" });
  expect(within(dialog).getByText(/새 작업을 처음부터 실행/)).toBeInTheDocument();
});

it("종료 미확인 작업의 RAM·GPU 예약과 등급 재시도 제한을 함께 유지한다", async () => {
  const { dialog } = await openJob({ ...job, resources: jobResources(), execution: { ...execution, state: "UNVERIFIED" } });
  expect(within(dialog).getByText("종료가 확인될 때까지 이 작업의 메모리·GPU를 계속 잡아 둡니다.")).toBeInTheDocument();
  expect(within(dialog).getByLabelText("재시도 메모리 등급")).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  expect(within(dialog).getByText("배정 메모리").nextElementSibling).toHaveTextContent("2.0 GB");
});

it("메모리 한도 초과로 끝난 작업은 한 단계 큰 등급을 재시도 기본값으로 제안한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.retryJob).mockResolvedValue({ job_id: "UI-RAM-RETRY", job_type: "ALIGNMENT", run_id: 1, status: "QUEUED" });
  const resources = jobResources(); resources.reservation.state = "RELEASED";
  const { dialog } = await openJob({ ...job, error_class: "RESOURCE_LIMIT_RAM", error_message: "관측된 작업 메모리가 설정 예산을 초과하여 종료했습니다.",
    resources, execution: { ...execution, state: "EXITED", termination_confirmed: true, stop_reason: "RESOURCE_LIMIT_RAM" } });
  expect(within(dialog).getByText("메모리 한도 초과로 중단")).toBeInTheDocument();
  expect(within(dialog).getByText(/더 큰 메모리 등급을 선택해 재시도하세요/)).toBeInTheDocument();
  expect(within(dialog).getByLabelText("재시도 메모리 등급")).toHaveValue("medium");
  expect(within(dialog).getByText(/한 단계 큰/)).toHaveTextContent("medium");
  await user.click(within(dialog).getByRole("button", { name: "재시도" }));
  expect(api.retryJob).toHaveBeenCalledExactlyOnceWith(job.id, { ram_grade: "medium" });
});

it("더 큰 등급이 없으면 같은 등급을 유지하고 다음 행동을 안내한다", async () => {
  const resources = jobResources(); resources.reservation.state = "RELEASED";
  resources.request = { ...resources.request, ram_grade: "medium", ram_bytes: 4 * 1024 ** 3 };
  const { dialog } = await openJob({ ...job, error_class: "RESOURCE_LIMIT_RAM", resources,
    execution: { ...execution, state: "EXITED", termination_confirmed: true, stop_reason: "RESOURCE_LIMIT_RAM" } });
  expect(within(dialog).getByLabelText("재시도 메모리 등급")).toHaveValue("");
  expect(within(dialog).getByText(/선택할 수 있는 더 큰 등급이 없습니다/)).toBeInTheDocument();
});

it("모르는 오류 코드는 뜻을 추정하지 않고 서버 메시지와 코드를 그대로 보여 준다", async () => {
  const { dialog } = await openJob(job);
  const alert = within(dialog).getByText("작업 실패").closest("[role]") ?? dialog;
  expect(alert).toHaveTextContent("개발 검사 오류");
  expect(alert).toHaveTextContent("오류 코드 UI_ERROR");
});
