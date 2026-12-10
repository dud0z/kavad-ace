import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../adminApi";
import { AdminSecurityPanel } from "./AdminSecurityPanel";

vi.mock("../adminApi", async importOriginal => ({ ...await importOriginal<typeof import("../adminApi")>(), getSecurityOverview: vi.fn(), searchAccessEvents: vi.fn() }));
const event: api.AccessEvent = { id: 11, request_id: "request-11", username: null, attempted_username: "example-user", session_ref: null,
  client_ip: "192.0.2.10", ip_source: "peer", user_agent: "Example Browser", method: "POST", route: "/api/auth/login", status_code: 401,
  duration_ms: 10, event_type: "login_failure", reason: null, created_at: "2026-10-20T00:00:00Z" };
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getSecurityOverview).mockResolvedValue({ checked_at: event.created_at, period_hours: 24, counts: { login_failure: 2 }, failure_sources: [], retention_days: 30, expired_pending: 1, oldest_at: null, capture: { failures: 0, last_failure_at: null, last_success_at: null }, trusted_proxy_cidrs: [] });
  vi.mocked(api.searchAccessEvents).mockResolvedValue({ total: 1, offset: 0, limit: 25, items: [event] });
});

it("실패 대상·IP 검색과 요청 ID를 통한 감사 연결을 제공한다", async () => {
  const user = userEvent.setup();
  const onAudit = vi.fn();
  render(<AdminSecurityPanel onAudit={onAudit} />);
  expect(await screen.findByText("시도: example-user")).toBeInTheDocument();
  expect(screen.getByText("삭제 대기 1건")).toBeInTheDocument();
  expect(screen.queryByText(/건이 삭제 대기 중입니다/)).not.toBeInTheDocument();
  const help = screen.getByRole("button", { name: "접속 기록 삭제 대기 도움말" });
  await user.click(help);
  expect(screen.getByRole("tooltip")).toHaveTextContent("별도 유지관리 명령");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("접속 IP"), "192.0.2.10");
  await user.selectOptions(screen.getByLabelText("보안 이벤트"), "login_failure");
  expect(api.searchAccessEvents).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "접속 기록 검색" }));
  await waitFor(() => expect(api.searchAccessEvents).toHaveBeenLastCalledWith(expect.objectContaining({ client_ip: "192.0.2.10", event_type: "login_failure" }), 0));
  await user.click(screen.getByRole("button", { name: "접속 기록 11 상세" }));
  const dialog = screen.getByRole("dialog", { name: "접속 기록 상세" });
  expect(within(dialog).getByText("Example Browser")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "연결된 세션 관리" })).not.toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "연결된 감사 기록" }));
  expect(onAudit).toHaveBeenCalledExactlyOnceWith("request-11");
});

it("현황 조회 실패를 0건으로 표시하지 않는다", async () => {
  vi.mocked(api.getSecurityOverview).mockRejectedValue(new Error("현황 실패"));
  render(<AdminSecurityPanel onAudit={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("보안 현황 조회에 실패");
  expect(screen.queryByText("최근 24시간 · 로그인 실패·제한")).not.toBeInTheDocument();
});

it("IP 요약은 서버 확인 시각의 최근 24시간과 로그인 실패·제한을 함께 검색한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.getSecurityOverview).mockResolvedValue({ checked_at: event.created_at, period_hours: 24, counts: {}, failure_sources: [{ client_ip: "192.0.2.10", count: 3 }, { client_ip: null, count: 1 }], retention_days: 30, expired_pending: 0, oldest_at: null, capture: { failures: 0, last_failure_at: null, last_success_at: null }, trusted_proxy_cidrs: [] });
  render(<AdminSecurityPanel onAudit={vi.fn()} />);
  await user.click(await screen.findByRole("button", { name: "192.0.2.10 · 3회" }));
  await waitFor(() => expect(api.searchAccessEvents).toHaveBeenLastCalledWith({ client_ip: "192.0.2.10", event_type: "login_problem", since: "2026-10-19T00:00:00.000Z", until: event.created_at }, 0));
  expect(screen.getByRole("button", { name: "미확인 · 1회" })).toBeDisabled();
});
