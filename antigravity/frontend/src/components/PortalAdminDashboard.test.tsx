import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as adminApi from "../adminApi";
import * as authApi from "../authApi";
import type { AccountRequest, AccountRequestKind } from "../adminApi";
import { deferred } from "../test/fixtures";
import { PortalAdminDashboard } from "./PortalAdminDashboard";

vi.mock("../adminApi");
vi.mock("../authApi");

function request(id: number, kind: AccountRequestKind, username: string, created_at: string): AccountRequest {
  return {
    id, kind, username, created_at, status: "pending", requested_username: null, requested_by_user_id: null,
    target_user_id: null, requires_identity_verification: false, processed_at: null, processed_by_user_id: null, admin_note: null,
  };
}
function metric(name: string) {
  return screen.getByRole("link", { name }).closest("div")!;
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(authApi.listAccounts).mockResolvedValue([
    { id: 1, username: "admin", role: "admin", active: true },
    { id: 2, username: "researcher", role: "researcher", active: true },
    { id: 3, username: "inactive", role: "researcher", active: false },
  ]);
  vi.mocked(adminApi.listAdminSessions).mockResolvedValue([]);
  vi.mocked(adminApi.listAccountRequests).mockResolvedValue({ total: 0, offset: 0, limit: 3, items: [] });
});

describe("관리자 홈 요약", () => {
  it("활성 계정·유효 세션·신청 총건수를 표시하고 각 관리 탭으로 연결한다", async () => {
    vi.mocked(adminApi.listAccountRequests).mockImplementation(kind => Promise.resolve({ total: kind === "signup" ? 12 : kind === "password_reset" ? 4 : 3, offset: 0, limit: 3, items: [] }));
    render(<PortalAdminDashboard />);
    await waitFor(() => expect(metric("가입 대기")).toHaveTextContent("12"));
    expect(metric("활성 사용자")).toHaveTextContent("2명");
    expect(metric("유효 세션")).toHaveTextContent("0건");
    expect(metric("수정 대기")).toHaveTextContent("7건");
    for (const [label, tab] of [["활성 사용자", "users"], ["유효 세션", "sessions"], ["가입 대기", "signup"], ["수정 대기", "requests"], ["감사 이력", "audit"]]) {
      expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", `/admin?tab=${tab}`);
    }
    for (const kind of ["signup", "password_reset", "username_change"]) {
      expect(adminApi.listAccountRequests).toHaveBeenCalledWith(kind, "pending", 0, 3);
    }
  });

  it("세 신청 종류를 시각순으로 합쳐 최근 네 행만 표시한다", async () => {
    const items = [
      request(1, "signup", "oldest", "2026-01-01T00:00:00Z"),
      request(2, "signup", "signup_user", "2026-01-03T00:00:00Z"),
      request(3, "password_reset", "password_user", "2026-01-05T00:00:00Z"),
      request(4, "username_change", "id_user", "2026-01-04T00:00:00Z"),
      request(5, "username_change", "last_included", "2026-01-02T00:00:00Z"),
    ];
    vi.mocked(adminApi.listAccountRequests).mockImplementation(kind => Promise.resolve({ total: 5, offset: 0, limit: 3, items: items.filter(item => item.kind === kind) }));
    render(<PortalAdminDashboard />);
    await screen.findByText("password_user");
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(4);
    expect(rows.map(row => within(row).getByRole("link").textContent)).toEqual(["password_user비밀번호", "id_user아이디", "signup_user가입", "last_included아이디"]);
    expect(screen.queryByText("oldest")).not.toBeInTheDocument();
    expect(rows[0].querySelector("time")).toHaveAttribute("dateTime", "2026-01-05T00:00:00Z");
  });

  it("수정 신청 일부 조회가 실패하면 합계를 만들지 않고 실패 항목만 재시도한다", async () => {
    const user = userEvent.setup();
    let failed = true;
    vi.mocked(adminApi.listAccountRequests).mockImplementation(kind => {
      if (kind === "username_change" && failed) return Promise.reject(new Error("아이디 신청 연결 실패"));
      return Promise.resolve({ total: kind === "password_reset" ? 4 : kind === "username_change" ? 2 : 8, offset: 0, limit: 3, items: [] });
    });
    render(<PortalAdminDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("아이디 수정 대기: 아이디 신청 연결 실패");
    expect(metric("수정 대기")).toHaveTextContent("조회 실패");
    expect(metric("가입 대기")).toHaveTextContent("8");
    expect(metric("활성 사용자")).toHaveTextContent("2명");
    expect(screen.queryByText("대기 신청 없음")).not.toBeInTheDocument();
    failed = false;
    await user.click(screen.getByRole("button", { name: "아이디 수정 대기 다시 시도" }));
    await waitFor(() => expect(metric("수정 대기")).toHaveTextContent("6건"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(authApi.listAccounts).toHaveBeenCalledTimes(1);
    expect(adminApi.listAccountRequests).toHaveBeenCalledTimes(4);
  });

  it("사용자 조회 실패를 0명으로 표시하지 않고 다른 조회는 유지한다", async () => {
    vi.mocked(authApi.listAccounts).mockRejectedValue(new Error("사용자 조회 오류"));
    render(<PortalAdminDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("활성 사용자: 사용자 조회 오류");
    expect(metric("활성 사용자")).toHaveTextContent("조회 실패");
    expect(metric("활성 사용자")).not.toHaveTextContent("0명");
    expect(metric("유효 세션")).toHaveTextContent("0건");
  });

  it("로딩 중 실제 0건과 구분하고 전체 새로고침으로 다섯 조회를 갱신한다", async () => {
    const user = userEvent.setup();
    const pending = deferred<authApi.Account[]>();
    vi.mocked(authApi.listAccounts).mockReturnValueOnce(pending.promise).mockResolvedValue([]);
    render(<PortalAdminDashboard />);
    expect(within(metric("활성 사용자")).getByLabelText("불러오는 중")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "관리 현황 새로고침" })).toBeDisabled();
    await act(async () => { pending.resolve([]); });
    await waitFor(() => expect(metric("활성 사용자")).toHaveTextContent("0명"));
    await user.click(screen.getByRole("button", { name: "관리 현황 새로고침" }));
    await waitFor(() => expect(adminApi.listAccountRequests).toHaveBeenCalledTimes(6));
    expect(authApi.listAccounts).toHaveBeenCalledTimes(2);
    expect(adminApi.listAdminSessions).toHaveBeenCalledTimes(2);
  });
});
