import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastContext } from "../../context/toastContext";
import { deferred, run, summary } from "../../test/fixtures";
import { jobResources } from "../../test/resourceFixtures";
import { resetUploadTransfers } from "../../lib/uploadTransfer";
import type { Job, UploadSession, UploadValidationReport } from "../../types";
import { GisaidUploadCard } from "./GisaidUploadCard";

vi.mock("../../api");
const toast = { success: vi.fn(), error: vi.fn(), info: vi.fn() };
const refresh = vi.fn(async () => {});
beforeEach(() => {
  // 전송 상태는 화면 밖에서 유지되므로 테스트마다 초기화한다.
  resetUploadTransfers();
  vi.resetAllMocks();
  vi.mocked(api.listUploadSessions).mockResolvedValue([]);
  refresh.mockResolvedValue(undefined);
});

const preview: UploadValidationReport = {
  upload_id: 1, original_name: "1UBQ.csv", sha256: "public-benchmark", size_bytes: 8,
  total_rows: 1, valid_rows: 1, warning_rows: 0, validation_status: "VALIDATED",
  preview_items: [{ row: 1, accession: "1UBQ", host_raw: "human", host_normalized: "human", length: 76, valid: true, issues: [] }], warnings: [],
};
const transfer = (overrides: Partial<UploadSession> = {}): UploadSession => ({
  upload_id: 1, run_id: 1, original_name: "1UBQ.csv", size_bytes: 8, received_bytes: 0,
  chunk_bytes: 4, sha256: null, status: "RECEIVING", expires_at: "2026-11-10T00:00:00Z", report: null, job: null, error: null, ...overrides,
});
const job = (status: NonNullable<UploadSession["job"]>["status"]) => ({ job_id: "공개-벤치마크-작업", status, progress: 0, error_class: null, error_message: null });
const validated = () => transfer({ received_bytes: 8, sha256: preview.sha256, status: "VALIDATED", report: preview });
const file = () => new File(["1UBQ,76\n"], "1UBQ.csv", { type: "text/csv" });
function page(jobs: Job[] = []) {
  return <ToastContext.Provider value={toast}><RunWorkspaceContext.Provider value={{
    run: run(1), summary: summary(), jobs, dataVersion: "upload", refresh, error: null, loading: false,
  }}><GisaidUploadCard /></RunWorkspaceContext.Provider></ToastContext.Provider>;
}
async function ready() {
  await waitFor(() => expect(screen.getByLabelText("서열 파일 선택")).toBeEnabled());
}

it("10GB를 넘는 선언 크기도 선택할 수 있으며 설치 저장 공간 거부를 보존한다", async () => {
  const user = userEvent.setup();
  render(page()); await ready();
  expect(screen.getByText(/파일 크기 상한은 없습니다/)).toBeInTheDocument();
  expect(screen.queryByText(/파일당 최대/)).not.toBeInTheDocument();
  const selected = file();
  Object.defineProperty(selected, "size", { value: 11 * 1024 ** 3 });
  await user.upload(screen.getByLabelText("서열 파일 선택"), selected);
  expect(screen.getByRole("button", { name: "업로드 시작" })).toBeEnabled();
  expect(api.createUploadSession).not.toHaveBeenCalled();
  vi.mocked(api.createUploadSession).mockRejectedValue(new Error("507 임시 저장 공간이 부족합니다. 관리자에게 문의하세요."));
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  expect(toast.error).toHaveBeenCalledWith("업로드 전송·검증 실패", expect.stringContaining("507 임시 저장 공간"));
  expect(screen.getByText(/선택한 파일: 1UBQ.csv/)).toHaveTextContent("11.0 GB");
  expect(api.uploadSessionChunk).not.toHaveBeenCalled();
});

it("명시적 전송만 서버 크기의 File.slice 청크를 보내며 검증 접수를 완료로 알리지 않는다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.createUploadSession).mockResolvedValue(transfer());
  vi.mocked(api.uploadSessionChunk).mockResolvedValueOnce(transfer({ received_bytes: 4 })).mockResolvedValueOnce(transfer({ received_bytes: 8 }));
  vi.mocked(api.finishUploadSession).mockResolvedValue(transfer({ received_bytes: 8, status: "VALIDATING", job: job("QUEUED") }));
  render(page()); await ready();
  const selected = file();
  const slice = vi.spyOn(selected, "slice");
  const readWholeFile = vi.fn(() => { throw new Error("전체 파일 읽기 금지"); });
  Object.defineProperty(selected, "arrayBuffer", { value: readWholeFile });
  await user.upload(screen.getByLabelText("서열 파일 선택"), selected);
  expect(api.createUploadSession).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  expect(api.createUploadSession).toHaveBeenCalledExactlyOnceWith(1, selected, expect.any(AbortSignal));
  expect(slice.mock.calls).toEqual([[0, 4], [4, 8]]);
  expect(vi.mocked(api.uploadSessionChunk).mock.calls.map(([, , offset, chunk]) => [offset, chunk.size])).toEqual([[0, 4], [4, 4]]);
  expect(readWholeFile).not.toHaveBeenCalled();
  expect(screen.getByRole("status")).toHaveTextContent("검증 작업 대기 중");
  expect(screen.getByRole("button", { name: "업로드 폐기" })).toBeDisabled();
  expect(screen.queryByRole("region", { name: "업로드 검증 미리보기" })).not.toBeInTheDocument();
  expect(api.commitUploadSession).not.toHaveBeenCalled();
  expect(toast.success).not.toHaveBeenCalled();
});

it("전송 중단 뒤 서버 수신 위치를 조회하며 같은 파일을 명시적으로 선택해야 계속한다", async () => {
  const user = userEvent.setup();
  const paused = transfer({ received_bytes: 4 });
  vi.mocked(api.createUploadSession).mockResolvedValue(transfer());
  vi.mocked(api.getUploadSession).mockResolvedValue(paused);
  vi.mocked(api.uploadSessionChunk)
    .mockResolvedValueOnce(paused)
    .mockImplementationOnce((_runId, _id, _offset, _chunk, signal) => new Promise((_resolve, reject) => {
      signal?.addEventListener("abort", () => reject(new DOMException("중지", "AbortError")), { once: true });
    }))
    .mockResolvedValueOnce(transfer({ received_bytes: 8 }));
  vi.mocked(api.finishUploadSession).mockResolvedValue(transfer({ received_bytes: 8, status: "VALIDATING", job: job("QUEUED") }));
  render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  await waitFor(() => expect(api.uploadSessionChunk).toHaveBeenCalledTimes(2));
  await user.click(screen.getByRole("button", { name: "전송 일시 중지" }));
  expect(await screen.findByText(/전송을 일시 중지했습니다/)).toBeInTheDocument();
  expect(api.getUploadSession).toHaveBeenCalledWith(1, 1);
  await user.upload(screen.getByLabelText("서열 파일 선택"), new File(["1UBQ,76\n"], "7LKH.csv", { type: "text/csv" }));
  expect(screen.getByRole("button", { name: "업로드 계속" })).toBeDisabled();
  expect(api.uploadSessionChunk).toHaveBeenCalledTimes(2);
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  expect(api.uploadSessionChunk).toHaveBeenCalledTimes(2);
  await user.click(screen.getByRole("button", { name: "업로드 계속" }));
  expect(api.createUploadSession).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.uploadSessionChunk).mock.calls.map(([, , offset]) => offset)).toEqual([0, 4, 4]);
  expect(vi.mocked(api.getUploadSession).mock.invocationCallOrder.at(-1)).toBeLessThan(vi.mocked(api.uploadSessionChunk).mock.invocationCallOrder.at(-1)!);
});

it("응답이 유실된 청크를 재전송하기 전에 서버 위치를 확인해 받은 구간을 건너뛴다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.createUploadSession).mockResolvedValue(transfer());
  vi.mocked(api.uploadSessionChunk).mockRejectedValueOnce(new Error("응답 유실")).mockResolvedValueOnce(transfer({ received_bytes: 8 }));
  vi.mocked(api.getUploadSession).mockResolvedValue(transfer({ received_bytes: 4 }));
  vi.mocked(api.finishUploadSession).mockResolvedValue(validated());
  render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  expect(vi.mocked(api.uploadSessionChunk).mock.calls.map(([, , offset]) => offset)).toEqual([0, 4]);
  expect(vi.mocked(api.getUploadSession).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.uploadSessionChunk).mock.invocationCallOrder[1]);
  expect(screen.getByRole("button", { name: "검증 통과 1건 적재" })).toBeEnabled();
});

it("새로 열린 화면에서 서버 검증 보고서를 복원하고 폐기 실패 시 보고서를 유지한다", async () => {
  vi.mocked(api.listUploadSessions).mockResolvedValue([validated()]);
  vi.mocked(api.discardUpload).mockRejectedValue(new Error("폐기할 수 없습니다."));
  render(page());
  expect(await screen.findByRole("region", { name: "업로드 검증 미리보기" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "검증 통과 1건 적재" })).toBeEnabled();
  expect(api.createUploadSession).not.toHaveBeenCalled();
  await userEvent.setup().click(screen.getByRole("button", { name: "업로드 폐기" }));
  expect(toast.error).toHaveBeenCalledWith("업로드 폐기 실패", "폐기할 수 없습니다.");
  expect(screen.getByRole("region", { name: "업로드 검증 미리보기" })).toBeInTheDocument();
});

it("대기·실행·취소 요청 중에는 중복 적재와 폐기를 막고 COMMITTED 확인 후 한 번만 갱신한다", async () => {
  vi.useFakeTimers();
  vi.mocked(api.listUploadSessions).mockResolvedValue([validated()]);
  vi.mocked(api.commitUploadSession).mockResolvedValue(transfer({ ...validated(), status: "COMMITTING", job: job("QUEUED") }));
  vi.mocked(api.getUploadSession)
    .mockResolvedValueOnce(transfer({ ...validated(), status: "COMMITTING", job: job("RUNNING") }))
    .mockResolvedValueOnce(transfer({ ...validated(), status: "COMMITTING", job: job("CANCEL_REQUESTED") }))
    .mockResolvedValue(transfer({ ...validated(), status: "COMMITTED", job: job("SUCCEEDED") }));
  const view = render(page());
  await act(async () => {});
  fireEvent.click(screen.getByRole("button", { name: "검증 통과 1건 적재" }));
  await act(async () => {});
  for (const status of ["대기 중", "실행 중", "취소 요청 처리 중"]) {
    expect(screen.getByRole("status")).toHaveTextContent(`적재 작업 ${status}`);
    expect(screen.getByRole("button", { name: "검증 통과 1건 적재" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "업로드 폐기" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "검증 통과 1건 적재" }));
    expect(api.commitUploadSession).toHaveBeenCalledTimes(1);
    expect(toast.success).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  }
  expect(toast.success).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledTimes(1);
  view.rerender(page());
  await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
  expect(refresh).toHaveBeenCalledTimes(1);
});

it("세션 생성 실패 시 파일 선택을 보존하고 선택 취소는 서버에 요청하지 않는다", async () => {
  const user = userEvent.setup();
  const pending = deferred<UploadSession>();
  vi.mocked(api.createUploadSession).mockReturnValue(pending.promise);
  render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  expect(screen.getByRole("button", { name: "선택 취소" })).toBeDisabled();
  await act(async () => pending.reject(new Error("연결 실패")));
  expect(toast.error).toHaveBeenCalledWith("업로드 전송·검증 실패", "연결 실패");
  expect(screen.getByText(/선택한 파일: 1UBQ.csv/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "선택 취소" }));
  expect(api.discardUpload).not.toHaveBeenCalled();
});

it("적재 완료 보고서와 이력을 보존하고 다른 파일 업로드로 전환해 두 번째 세션을 생성한다", async () => {
  const user = userEvent.setup();
  const firstFile = file();
  const secondFile = new File(["7LKH,UI\n"], "7LKH.csv", { type: "text/csv" });
  const secondSession = transfer({ upload_id: 2, original_name: secondFile.name });
  const committed = transfer({ ...validated(), status: "COMMITTED", job: job("SUCCEEDED") });
  vi.mocked(api.createUploadSession).mockResolvedValueOnce(transfer()).mockResolvedValueOnce(secondSession);
  vi.mocked(api.uploadSessionChunk).mockImplementation(async (_runId, uploadId, offset, chunk) => (
    transfer({ ...(uploadId === 2 ? secondSession : {}), received_bytes: offset + chunk.size })
  ));
  vi.mocked(api.finishUploadSession).mockResolvedValueOnce(validated()).mockResolvedValueOnce({ ...secondSession, received_bytes: 8, status: "VALIDATING", job: job("QUEUED") });
  vi.mocked(api.commitUploadSession).mockResolvedValue(committed);
  vi.mocked(api.getUploadSession).mockResolvedValue(committed);
  render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), firstFile);
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  await user.click(screen.getByRole("button", { name: "검증 통과 1건 적재" }));
  expect(screen.getByRole("region", { name: "업로드 검증 미리보기" })).toBeInTheDocument();
  expect(toast.success).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledTimes(1);

  await user.click(screen.getByRole("button", { name: "다른 파일 업로드" }));
  expect(screen.getByLabelText("서열 파일 선택")).toBeEnabled();
  expect(screen.getByRole("option", { name: "1UBQ.csv · 적재 완료 · #1" })).toBeInTheDocument();
  expect(api.discardUpload).not.toHaveBeenCalled();
  // 완료 이력을 다시 열어도 새 업로드로 돌아갈 수 있고 완료 알림은 반복하지 않는다.
  await user.selectOptions(screen.getByRole("combobox", { name: "저장된 업로드" }), "1");
  expect(screen.getByRole("region", { name: "업로드 검증 미리보기" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "다른 파일 업로드" }));
  await user.upload(screen.getByLabelText("서열 파일 선택"), secondFile);
  expect(api.createUploadSession).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  expect(api.createUploadSession).toHaveBeenNthCalledWith(2, 1, secondFile, expect.any(AbortSignal));
  expect(screen.getByRole("option", { name: "1UBQ.csv · 적재 완료 · #1" })).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "7LKH.csv · 검증 중 · #2" })).toBeInTheDocument();
  expect(toast.success).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledTimes(1);
});

it("저장 공간 부족은 사라지지 않는 안내와 폐기할 미완료 업로드를 함께 보여 준다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.listUploadSessions).mockResolvedValue([transfer({ upload_id: 9, original_name: "7LKH.csv", received_bytes: 8, status: "SEALED" })]);
  const rejected = Object.assign(Object.create(api.ApiError.prototype) as Error, { status: 507, message: "임시 저장 공간이 부족합니다." });
  vi.mocked(api.createUploadSession).mockRejectedValue(rejected);
  render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  expect(screen.getByText(/미완료 업로드는 폐기하기 전까지 임시 저장 공간을 차지합니다/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "새 업로드 시작" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("임시 저장 공간이 부족해 전송을 시작하지 못했습니다");
  expect(alert).toHaveTextContent("끝나지 않은 업로드 1건(8 B)");
  expect(alert).not.toHaveTextContent("507");
  expect(screen.getByText(/선택한 파일: 1UBQ.csv/)).toBeInTheDocument();
});

it("다른 화면으로 이동해도 전송을 계속하고 돌아오면 진행 상태를 다시 보여 준다", async () => {
  const user = userEvent.setup();
  const second = deferred<UploadSession>();
  vi.mocked(api.createUploadSession).mockResolvedValue(transfer());
  vi.mocked(api.uploadSessionChunk).mockResolvedValueOnce(transfer({ received_bytes: 4 })).mockReturnValueOnce(second.promise);
  vi.mocked(api.finishUploadSession).mockResolvedValue(transfer({ received_bytes: 8, status: "VALIDATING", job: job("QUEUED") }));
  const view = render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  await waitFor(() => expect(api.uploadSessionChunk).toHaveBeenCalledTimes(2));
  view.unmount();
  expect(vi.mocked(api.uploadSessionChunk).mock.calls[1][4]?.aborted).toBe(false);

  vi.mocked(api.listUploadSessions).mockResolvedValue([transfer({ received_bytes: 4 })]);
  render(page());
  expect(await screen.findByText("1UBQ.csv · 전송 중")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "파일 전송 진행률" })).toHaveAttribute("aria-valuenow", "50");
  expect(screen.getByRole("button", { name: "전송 일시 중지" })).toBeEnabled();
  await act(async () => second.resolve(transfer({ received_bytes: 8 })));
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("검증 작업 대기 중"));
  expect(api.createUploadSession).toHaveBeenCalledTimes(1);
  expect(api.finishUploadSession).toHaveBeenCalledTimes(1);
});

it("일시 중지한 전송은 화면을 다시 열어도 파일을 다시 고르지 않고 이어 보낸다", async () => {
  const user = userEvent.setup();
  const paused = transfer({ received_bytes: 4 });
  vi.mocked(api.createUploadSession).mockResolvedValue(transfer());
  vi.mocked(api.getUploadSession).mockResolvedValue(paused);
  vi.mocked(api.uploadSessionChunk)
    .mockResolvedValueOnce(paused)
    .mockImplementationOnce((_runId, _id, _offset, _chunk, signal) => new Promise((_resolve, reject) => {
      signal?.addEventListener("abort", () => reject(new DOMException("중지", "AbortError")), { once: true });
    }))
    .mockResolvedValueOnce(transfer({ received_bytes: 8 }));
  vi.mocked(api.finishUploadSession).mockResolvedValue(transfer({ received_bytes: 8, status: "VALIDATING", job: job("QUEUED") }));
  const view = render(page()); await ready();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  await user.click(screen.getByRole("button", { name: "업로드 시작" }));
  await waitFor(() => expect(api.uploadSessionChunk).toHaveBeenCalledTimes(2));
  await user.click(screen.getByRole("button", { name: "전송 일시 중지" }));
  expect(await screen.findByText(/전송을 일시 중지했습니다/)).toBeInTheDocument();
  view.unmount();

  vi.mocked(api.listUploadSessions).mockResolvedValue([paused]);
  render(page());
  expect(await screen.findByText("1UBQ.csv · 전송 미완료")).toBeInTheDocument();
  const resume = await screen.findByRole("button", { name: "업로드 계속" });
  await waitFor(() => expect(resume).toBeEnabled());
  expect(screen.getByText(/서버가 받은 위치부터 이어서 전송합니다/)).toBeInTheDocument();
  await user.click(resume);
  await waitFor(() => expect(api.finishUploadSession).toHaveBeenCalledTimes(1));
  expect(vi.mocked(api.uploadSessionChunk).mock.calls.map(([, , offset]) => offset)).toEqual([0, 4, 4]);
  expect(api.createUploadSession).toHaveBeenCalledTimes(1);
});

it("새로 연 화면의 미완료 전송은 같은 파일을 선택하도록 안내하고 계속 버튼을 먼저 보여 준다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.listUploadSessions).mockResolvedValue([transfer({ received_bytes: 4 })]);
  render(page()); await ready();
  expect(screen.getByText(/같은 파일.이름·크기 동일.을 다시 선택하세요/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "업로드 계속" })).toBeDisabled();
  await user.upload(screen.getByLabelText("서열 파일 선택"), file());
  expect(screen.getByRole("button", { name: "업로드 계속" })).toBeEnabled();
  // 같은 파일이면 새 업로드를 권하지 않는다.
  expect(screen.queryByRole("button", { name: "새 업로드 시작" })).not.toBeInTheDocument();
  expect(screen.getByText(/보관 기한 2026-11-10 09:00:00/)).toBeInTheDocument();
});

it("검증·적재 단계는 임의의 퍼센트 대신 대기 사유와 경과 시간을 안내한다", async () => {
  const resources = jobResources();
  resources.reservation.state = "WAITING";
  resources.queue = { reason: "WAITING_EXECUTION_SLOT", reason_since: "2026-11-09T00:00:00Z", checked_at: "2026-11-09T00:03:00Z" };
  const waiting: Job = { id: "공개-벤치마크-작업", run_id: 1, job_type: "UPLOAD_VALIDATE", status: "QUEUED", progress: 5, queued_at: "2026-11-09T00:00:00Z", resources };
  vi.mocked(api.listUploadSessions).mockResolvedValue([transfer({ received_bytes: 8, status: "VALIDATING", job: { ...job("QUEUED"), progress: 5 } })]);
  render(page([waiting]));
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("검증 작업 대기 중 · 실행 슬롯 대기 · 대기 3분"));
  expect(screen.getByText(/자원이 확보되면 자동으로 시작합니다/)).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "검증 작업 진행" })).not.toHaveAttribute("aria-valuenow");
  expect(screen.queryByRole("progressbar", { name: "파일 전송 진행률" })).not.toBeInTheDocument();
  expect(screen.queryByText(/5%/)).not.toBeInTheDocument();
  expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("검증");
});
