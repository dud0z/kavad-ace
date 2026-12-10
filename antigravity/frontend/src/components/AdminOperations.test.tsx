import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../adminApi";
import type { AdminJob, AdminJobDetail } from "../adminApi";
import { AdminJobsPanel, AdminOverviewPanel, AdminSystemPanel } from "./AdminOperations";
import { AdminAuditPanel } from "./AdminAuditPanel";
import type { JobExecution } from "../types";
import { adminResources, jobResources } from "../test/resourceFixtures";

vi.mock("../adminApi", async importOriginal => ({ ...await importOriginal<typeof import("../adminApi")>(),
  listAdminJobs: vi.fn(), getAdminJob: vi.fn(), cancelAdminJob: vi.fn(), retryAdminJob: vi.fn(),
  getAdminOverview: vi.fn(), getAdminSystem: vi.fn(), searchAuditEvents: vi.fn(),
  getAdminResources: vi.fn(), reconcileAdminJobExecution: vi.fn(),
}));
const time = "2026-10-19T00:00:00Z";
const job: AdminJob = { id: "J-admin-test", run_id: 1, project_id: 2, project_name: "운영 검증 프로젝트", owner_name: "owner",
  job_type: "DATA_IMPORT", status: "QUEUED", progress: null, queued_at: time, started_at: null, ended_at: null, heartbeat_at: null, error_class: null, retry_of: null };
const detail: AdminJobDetail = { ...job, error_message: "", logs: "운영 테스트 로그", log_limit: "최근 로그 최대 200건 · 50,000자" };
const page = { checked_at: time, offset: 0, limit: 25, total: 26, items: [job] };
const execution: JobExecution = { state: "RUNNING", termination_confirmed: false, stop_reason: null,
  started_at: time, heartbeat_at: time, ended_at: null, ram_limit_bytes: null,
  observed_peak_rss_bytes: null, memory_enforcement: "observed_rss" };
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.listAdminJobs).mockResolvedValue(page);
  vi.mocked(api.getAdminJob).mockResolvedValue(detail);
  vi.mocked(api.searchAuditEvents).mockResolvedValue({ total: 0, offset: 0, limit: 25, items: [] });
  vi.mocked(api.getAdminResources).mockResolvedValue(adminResources());
});

it("작업 검색은 제출할 때 적용하고 새 검색·초기화 시 첫 페이지로 돌아간다", async () => {
  const user = userEvent.setup(); render(<AdminJobsPanel />);
  await screen.findByText(job.id);
  await user.click(screen.getByRole("button", { name: "다음" }));
  await waitFor(() => expect(api.listAdminJobs).toHaveBeenLastCalledWith({}, 25));
  await user.type(screen.getByLabelText("작업 ID·프로젝트"), "project");
  expect(api.listAdminJobs).toHaveBeenCalledTimes(2);
  await user.selectOptions(screen.getByLabelText("작업 상태"), "FAILED");
  await user.click(screen.getByRole("button", { name: "작업 검색" }));
  await waitFor(() => expect(api.listAdminJobs).toHaveBeenLastCalledWith(expect.objectContaining({ q: "project", status: "FAILED" }), 0));
  await user.click(screen.getByRole("button", { name: "초기화" }));
  await waitFor(() => expect(api.listAdminJobs).toHaveBeenLastCalledWith({}, 0));
});

it("취소는 별도 확인 후 실행하고 실패하면 대화상자와 확인 단계를 유지한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.cancelAdminJob).mockRejectedValueOnce(new Error("취소 요청 실패")).mockResolvedValueOnce({ status: "CANCEL_REQUESTED" });
  render(<AdminJobsPanel />);
  await user.click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog", { name: "작업 상세" });
  await within(dialog).findByText("운영 테스트 로그");
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  await user.click(within(dialog).getByRole("button", { name: "작업 취소 요청" }));
  expect(api.cancelAdminJob).not.toHaveBeenCalled();
  expect(within(dialog).getByRole("button", { name: "돌아가기" })).toHaveFocus();
  await user.click(within(dialog).getByRole("button", { name: "취소 요청 확인" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("취소 요청 실패");
  await user.click(within(dialog).getByRole("button", { name: "취소 요청 확인" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("취소 요청을 접수했습니다.");
  expect(api.cancelAdminJob).toHaveBeenCalledTimes(2);
});

it("실패한 작업의 재시도는 새 작업 등록 효과를 알린 뒤 확인한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, status: "FAILED" });
  vi.mocked(api.retryAdminJob).mockResolvedValue({ job_id: "J-new" });
  render(<AdminJobsPanel />);
  await user.click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog");
  await within(dialog).findByText("운영 테스트 로그");
  expect(within(dialog).getByRole("button", { name: "작업 취소 요청" })).toBeDisabled();
  await user.click(within(dialog).getByRole("button", { name: "재시도" }));
  expect(api.retryAdminJob).not.toHaveBeenCalled();
  expect(within(dialog).getByText(/서버 자원을 사용/)).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "재시도 등록 확인" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("새 작업 J-new을 등록했습니다.");
  expect(api.retryAdminJob).toHaveBeenCalledExactlyOnceWith(job.id);
});

it("상태 확인 오류에서 정상 상태와 전체 건수를 만들어 표시하지 않는다", async () => {
  vi.mocked(api.listAdminJobs).mockRejectedValue(new Error("조회 실패"));
  render(<AdminJobsPanel />);
  expect(await screen.findByRole("alert")).toHaveTextContent("전체 작업 조회에 실패했습니다.");
  expect(screen.getByText("전체 건수 미확인")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "다음" })).toBeDisabled();
});

it("상태판은 DB 장애와 워커 무응답을 각각 구분한다", async () => {
  vi.mocked(api.getAdminSystem).mockResolvedValue({ checked_at: time, cache_seconds: 10, components: [
    { key: "api", state: "healthy", message: "API 응답" }, { key: "database", state: "unavailable", message: "연결 실패" },
    { key: "workers", state: "unknown", message: "제한 시간 내 응답 없음" },
  ] });
  render(<AdminSystemPanel />);
  await screen.findByText("연결 실패");
  expect(screen.getByText("응답 확인")).toBeInTheDocument();
  expect(screen.getByText("확인 실패")).toBeInTheDocument();
  expect(screen.getByText("미확인")).toBeInTheDocument();
});

it("개요 지표는 해당 조건의 작업 목록으로 연결한다", async () => {
  vi.mocked(api.getAdminOverview).mockResolvedValue({ checked_at: time, jobs: { QUEUED: 4 }, pending_requests: 0, active_users: 1, long_queued: 2, stale_running: 1, failed_24h: 3 });
  const onOpen = vi.fn(); const user = userEvent.setup();
  render(<AdminOverviewPanel onOpen={onOpen} />);
  await user.click(await screen.findByRole("button", { name: "생존 확인 지연 목록 보기" }));
  expect(onOpen).toHaveBeenCalledWith("operations", "jobs", { attention: "stale_running" });
});

it("조치가 필요한 항목만 급한 순서로 모으고 해당 화면과 조건으로 보낸다", async () => {
  const resources = adminResources(); resources.pool.paused = true; resources.pool.slots_reserved = 3;
  vi.mocked(api.getAdminResources).mockResolvedValue(resources);
  vi.mocked(api.getAdminOverview).mockResolvedValue({ checked_at: time, jobs: {}, pending_requests: 2, active_users: 1, long_queued: 0, stale_running: 0, failed_24h: 3, unverified_executions: 1 });
  const onOpen = vi.fn(); const user = userEvent.setup();
  render(<AdminOverviewPanel onOpen={onOpen} />);
  const list = within(await screen.findByRole("region", { name: /조치가 필요한 항목/ }));
  await list.findByText("새 작업 배정이 일시 중지된 상태입니다");
  expect(list.getAllByRole("listitem").map(item => item.querySelector("p")?.textContent)).toEqual([
    "종료를 확인하지 못한 작업 1건", "최근 24시간에 실패한 작업 3건", "새 작업 배정이 일시 중지된 상태입니다", "승인을 기다리는 신청 2건", "배정 용량이 거의 찼습니다"]);
  // 0건인 항목은 만들지 않는다.
  expect(list.queryByText(/생존 확인이 지연된 작업|30분 넘게 대기/)).not.toBeInTheDocument();
  await user.click(list.getByRole("button", { name: "종료를 확인하지 못한 작업 1건 확인" }));
  expect(onOpen).toHaveBeenLastCalledWith("operations", "jobs", { attention: "unverified" });
  await user.click(list.getByRole("button", { name: "새 작업 배정이 일시 중지된 상태입니다 확인" }));
  expect(onOpen).toHaveBeenLastCalledWith("operations", "system", undefined);
  await user.click(list.getByRole("button", { name: "승인을 기다리는 신청 2건 확인" }));
  expect(onOpen).toHaveBeenLastCalledWith("accounts", "signup", undefined);
});

it("조치할 일이 없으면 그렇게 알리고, 자원 상태를 확인하지 못한 것은 정상과 구분한다", async () => {
  vi.mocked(api.getAdminOverview).mockResolvedValue({ checked_at: time, jobs: {}, pending_requests: 0, active_users: 1, long_queued: 0, stale_running: 0, failed_24h: 0 });
  const calm = render(<AdminOverviewPanel onOpen={vi.fn()} />);
  expect(await screen.findByText("지금 조치가 필요한 항목이 없습니다.")).toBeInTheDocument();
  expect(screen.queryByText(/확인하지 못했습니다/)).not.toBeInTheDocument();
  calm.unmount();
  vi.mocked(api.getAdminResources).mockRejectedValue(new Error("자원 조회 실패"));
  render(<AdminOverviewPanel onOpen={vi.fn()} />);
  expect(await screen.findByText(/용량·저장 공간 상태는 확인하지 못했습니다/)).toBeInTheDocument();
});

it("감사 검색은 한국 시간 날짜 경계를 전송하고 요청 ID·대상 정보를 상세에서 확인한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.searchAuditEvents).mockResolvedValue({ total: 1, offset: 0, limit: 25, items: [{ id: 8, user_id: 1, username: "admin", method: "POST", route: "/api/admin/jobs/{job_id}/cancel", status_code: 200, request_id: "request-8", created_at: time, target_json: { job_id: "J-8" } }] });
  render(<AdminAuditPanel />);
  await screen.findByText("admin");
  await user.type(screen.getByLabelText("사용자 아이디"), "admin");
  await user.click(screen.getByText("상세 검색 조건"));
  await user.type(screen.getByLabelText("요청 ID"), "request-8");
  await user.type(screen.getByLabelText("기록 시작일"), "2026-10-19");
  await user.type(screen.getByLabelText("기록 종료일"), "2026-10-19");
  await user.click(screen.getByRole("button", { name: "감사 검색 실행" }));
  await waitFor(() => expect(api.searchAuditEvents).toHaveBeenLastCalledWith(expect.objectContaining({ username: "admin", request_id: "request-8", since: "2026-10-19T00:00:00+09:00", until: "2026-10-19T15:00:00.000Z" }), 0));
  await user.click(screen.getByRole("button", { name: "감사 이벤트 8 상세" }));
  const dialog = screen.getByRole("dialog", { name: "감사 이벤트 상세" });
  expect(within(dialog).getByText("request-8")).toBeInTheDocument();
  expect(within(dialog).getByLabelText("감사 대상 정보")).toHaveTextContent('"job_id": "J-8"');
});

it("관리자는 결과 저장 후 정리 중인 작업을 취소하거나 재시도할 수 없다", async () => {
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, status: "RUNNING", result_committed: true, execution });
  render(<AdminJobsPanel />);
  await userEvent.setup().click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog", { name: "작업 상세" });
  expect(await within(dialog).findByText("결과 저장 완료 · 실행 프로세스 정리 확인 중")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "정리 확인 대기" })).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  expect(api.cancelAdminJob).not.toHaveBeenCalled();
});

it("관리자 상세의 종료 미확인은 실패 이력이어도 재시도를 차단한다", async () => {
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, status: "FAILED", execution: { ...execution, state: "UNVERIFIED" } });
  render(<AdminJobsPanel />);
  await userEvent.setup().click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog", { name: "작업 상세" });
  expect(await within(dialog).findByText("실행 프로세스 종료 미확인")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "작업 취소 요청" })).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  // 관리자에게는 재확인의 한계와 호스트 점검 명령을 작업 ID까지 채워 보여 준다.
  expect(within(dialog).getByText(/재시작된 뒤에는 이 요청으로 확인할 수 없습니다/)).toBeInTheDocument();
  expect(within(dialog).getByText(/reconcile_stopped_worker.py/)).toHaveTextContent(`--job-id ${job.id}`);
  await userEvent.setup().click(within(dialog).getByText("실행 상세"));
  expect(within(dialog).getByText("최대 사용 메모리").nextElementSibling).toHaveTextContent("측정값 없음");
  expect(within(dialog).getByText("종료 확인").nextElementSibling).toHaveTextContent("확인하지 못함");
  expect(api.retryAdminJob).not.toHaveBeenCalled();
});

it("관리자 관제도 큐 재전달 대기 상태와 취소 가능 여부를 보여 준다", async () => {
  const delivery = { state: "RETRY_WAIT" as const, attempts: 2, error_code: "QUEUE_UNAVAILABLE", next_attempt_at: time };
  vi.mocked(api.listAdminJobs).mockResolvedValue({ ...page, items: [{ ...job, delivery }] });
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, delivery });
  render(<AdminJobsPanel />);
  expect(await screen.findByText("전달 재시도 대기")).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog", { name: "작업 상세" });
  expect(await within(dialog).findByText("작업 큐 전달 지연 · 자동 재전달 대기")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "작업 취소 요청" })).toBeEnabled();
});

it("관리자 등급 재시도는 새 작업에 적용할 서버 허용 등급만 전송한다", async () => {
  const user = userEvent.setup();
  const resources = jobResources(); resources.reservation.state = "RELEASED";
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, status: "FAILED", resources, execution: { ...execution, state: "EXITED", termination_confirmed: true } });
  vi.mocked(api.retryAdminJob).mockResolvedValue({ job_id: "UI-ADMIN-RETRY" });
  render(<AdminJobsPanel />);
  await user.click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog");
  await within(dialog).findByText("운영 테스트 로그");
  await user.click(within(dialog).getByRole("button", { name: "재시도" }));
  const grade = within(dialog).getByLabelText("재시도 메모리 등급");
  expect(within(grade).queryByRole("option", { name: /large/ })).not.toBeInTheDocument();
  await user.selectOptions(grade, "medium");
  await user.click(within(dialog).getByRole("button", { name: "재시도 등록 확인" }));
  await waitFor(() => expect(api.retryAdminJob).toHaveBeenCalledExactlyOnceWith(job.id, { ram_grade: "medium" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("처음부터 실행");
});

it("종료 미확인의 관리자 재확인은 요청만 보내고 예약·재시도 제한을 유지한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.getAdminJob).mockResolvedValue({ ...detail, status: "FAILED", resources: jobResources(), execution: { ...execution, state: "UNVERIFIED" } });
  vi.mocked(api.reconcileAdminJobExecution).mockResolvedValue({ id: job.id, run_id: 1, job_type: "DATA_IMPORT", status: "FAILED", progress: 0, queued_at: time });
  render(<AdminJobsPanel />);
  await user.click(await screen.findByRole("button", { name: `${job.id} 작업 상세` }));
  const dialog = screen.getByRole("dialog");
  await within(dialog).findByText("실행 프로세스 종료 미확인");
  await user.click(within(dialog).getByRole("button", { name: "종료 상태 재확인" }));
  expect(api.reconcileAdminJobExecution).not.toHaveBeenCalled();
  await user.click(within(dialog).getByRole("button", { name: "종료 상태 재확인 요청" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("실제 종료 확인 전까지 예약과 재시도 제한을 유지");
  expect(api.reconcileAdminJobExecution).toHaveBeenCalledExactlyOnceWith(job.id);
  expect(within(dialog).getByRole("button", { name: "재시도" })).toBeDisabled();
  expect(within(dialog).getByText("배정 메모리").nextElementSibling).toHaveTextContent("2.0 GB");
});
