import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as adminApi from "../adminApi";
import * as authApi from "../authApi";
import type { AccountRequest, AccountRequestKind, AccountRequestStatus } from "../adminApi";
import { AuthContext } from "../context/authContext";
import { ToastProvider } from "../context/Toast";
import { deferred } from "../test/fixtures";
import { navigate } from "../lib/navigation";
import { AdminPage } from "./AdminPage";

vi.mock("../adminApi");
vi.mock("../authApi");

const account = { id: 1, username: "local_admin", role: "admin" as const, active: true };
const session = {
  id: 7, user_id: 1, username: "local_admin", role: "admin" as const,
  created_at: "2026-01-01T00:00:00Z", last_seen_at: "2026-01-01T00:10:00Z", expires_at: "2026-01-02T00:00:00Z", is_current: true,
};
function application(kind: AccountRequestKind = "signup", overrides: Partial<AccountRequest> = {}): AccountRequest {
  return {
    id: 3, kind, status: "pending", username: "new_user", requested_username: null,
    requested_by_user_id: null, target_user_id: kind === "signup" ? null : 8,
    requires_identity_verification: kind !== "signup", created_at: "2026-01-01T00:00:00Z",
    processed_at: null, processed_by_user_id: null, admin_note: null, ...overrides,
  };
}
const pageOf = (items: AccountRequest[], offset = 0, total = items.length) => ({ total, offset, limit: 25, items });
function page(signOut = vi.fn(async () => {})) {
  return <ToastProvider><AuthContext.Provider value={{ user: account, signOut }}><AdminPage /></AuthContext.Provider></ToastProvider>;
}
const menu = () => within(screen.getByRole("navigation", { name: "관리자 메뉴" }));
// 모든 관리 화면이 한 메뉴에 펼쳐져 있어 한 번에 이동한다.
async function chooseTab(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(menu().getByRole("link", { name }));
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "", "/admin");
  vi.mocked(adminApi.getAdminOverview).mockResolvedValue({ checked_at: "2026-10-19T00:00:00Z", jobs: {}, pending_requests: 0, active_users: 1, long_queued: 0, stale_running: 0, failed_24h: 0 });
  vi.mocked(adminApi.listAdminSessions).mockResolvedValue([session]);
  vi.mocked(adminApi.listAccountRequests).mockResolvedValue(pageOf([]));
  vi.mocked(adminApi.searchAuditEvents).mockResolvedValue({ total: 0, offset: 0, limit: 25, items: [] });
  vi.mocked(authApi.listAccounts).mockResolvedValue([account]);
  vi.mocked(authApi.listAuditEvents).mockResolvedValue({ total: 0, offset: 0, limit: 25, items: [] });
});

describe("독립 관리자 페이지", () => {
  it("콘텐츠의 프로파일 탭으로 직접 진입하며 해당 목록만 조회한다", async () => {
    window.history.replaceState(null, "", "/admin?section=content&tab=profiles");
    vi.mocked(adminApi.listAdminProfiles).mockResolvedValue([]);
    render(page());
    expect(menu().getByRole("link", { name: "항원 프로파일" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByText(/등록된 프로파일이 없습니다/)).toBeInTheDocument();
    expect(adminApi.listAdminProfiles).toHaveBeenCalledTimes(1);
    expect(adminApi.listAdminSessions).not.toHaveBeenCalled();
  });
  it("기존 가입 승인 링크와 같은 경로의 새 탭 링크·뒤로 가기를 반영한다", async () => {
    window.history.replaceState(null, "", "/admin?tab=signup");
    render(page());
    expect(menu().getByRole("link", { name: "가입 승인" })).toHaveAttribute("aria-current", "page");
    await screen.findByText("해당 조건의 신청이 없습니다.");
    await act(async () => navigate("/admin?section=audit"));
    expect(menu().getByRole("link", { name: "감사 검색" })).toHaveAttribute("aria-current", "page");
    await act(async () => {
      window.history.replaceState(null, "", "/admin?tab=sessions");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(await screen.findByText("세션 #7")).toBeInTheDocument();
  });

  it("개요에서 작업 조건을 URL과 운영 하위 탭에 전달한다", async () => {
    vi.mocked(adminApi.listAdminJobs).mockResolvedValue({ checked_at: "2026-10-19T00:00:00Z", total: 0, offset: 0, limit: 25, items: [] });
    const user = userEvent.setup();
    render(page());
    await user.click(await screen.findByRole("button", { name: "30분 이상 대기 목록 보기" }));
    await waitFor(() => expect(adminApi.listAdminJobs).toHaveBeenCalledWith({ attention: "long_queued" }, 0));
    expect(menu().getByRole("link", { name: "전체 작업" })).toHaveAttribute("aria-current", "page");
    expect(menu().getAllByRole("link", { current: "page" })).toHaveLength(1);
    expect(window.location.search).toBe("?section=operations&attention=long_queued&tab=jobs");
    expect(screen.getByLabelText("확인이 필요한 작업")).toHaveValue("long_queued");
  });
  it("연구자의 관리자 경로를 차단하고 관리 정보를 조회하지 않는다", () => {
    render(<AuthContext.Provider value={{ user: { ...account, role: "researcher" }, signOut: vi.fn(async () => {}) }}><AdminPage /></AuthContext.Provider>);
    expect(screen.getByRole("alert")).toHaveTextContent("관리자 권한이 필요합니다.");
    expect(screen.queryByRole("navigation", { name: "관리자 메뉴" })).not.toBeInTheDocument();
    expect(adminApi.listAdminSessions).not.toHaveBeenCalled();
    expect(adminApi.listAccountRequests).not.toHaveBeenCalled();
    expect(authApi.listAccounts).not.toHaveBeenCalled();
  });

  it("모든 관리 화면을 묶음별 메뉴 한 곳에서 제공하고 현재 세션은 확인 후에만 종료하며 로그아웃한다", async () => {
    const user = userEvent.setup();
    const signOut = vi.fn(async () => {});
    vi.mocked(adminApi.revokeAdminSession).mockResolvedValue();
    render(page(signOut));
    expect(menu().getAllByRole("link").map(link => link.textContent)).toEqual([
      "개요", "전체 작업", "시스템 상태", "접속 현황", "가입 승인", "이용자 관리", "계정 수정 요청", "공지사항", "항원 프로파일", "감사 검색", "접속·보안"]);
    expect(menu().getAllByRole("list").map(list => list.getAttribute("aria-labelledby") && document.getElementById(list.getAttribute("aria-labelledby")!)?.textContent))
      .toEqual(["운영", "계정", "콘텐츠", "감사"]);
    expect(menu().getByRole("link", { name: "개요" })).toHaveAttribute("aria-current", "page");
    // 메뉴 항목은 주소를 가진 링크라서 새 탭으로도 열 수 있다.
    expect(menu().getByRole("link", { name: "시스템 상태" })).toHaveAttribute("href", "/admin?section=operations&tab=system");
    expect(adminApi.listAccountRequests).not.toHaveBeenCalled();
    await chooseTab(user, "접속 현황");
    await user.click(await screen.findByRole("button", { name: "local_admin 세션 7 종료" }));
    const dialog = screen.getByRole("dialog", { name: "로그인 세션 종료" });
    expect(within(dialog).getByText("현재 관리자 로그인도 종료됩니다.")).toBeInTheDocument();
    expect(adminApi.revokeAdminSession).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "종료 확인" }));
    await waitFor(() => expect(signOut).toHaveBeenCalledTimes(1));
    expect(adminApi.revokeAdminSession).toHaveBeenCalledExactlyOnceWith(7);
  });

  it("가입 승인은 확인 단계를 거치며 실패해도 처리 메모를 보존해 재시도한다", async () => {
    const user = userEvent.setup();
    const item = application();
    vi.mocked(adminApi.listAccountRequests).mockResolvedValue(pageOf([item]));
    vi.mocked(adminApi.reviewAccountRequest).mockRejectedValueOnce(new Error("처리 요청에 실패했습니다.")).mockResolvedValueOnce({ ...item, status: "approved" });
    render(page());
    await chooseTab(user, "가입 승인");
    await user.click(await screen.findByRole("button", { name: "new_user 신청 3 승인" }));
    expect(adminApi.reviewAccountRequest).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog", { name: "회원가입 승인 확인" });
    await user.type(within(dialog).getByLabelText("처리 메모 (선택)"), "멘토 승인 확인");
    await user.click(within(dialog).getByRole("button", { name: "승인 확정" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("처리 요청에 실패했습니다.");
    expect(within(dialog).getByLabelText("처리 메모 (선택)")).toHaveValue("멘토 승인 확인");
    await user.click(within(dialog).getByRole("button", { name: "승인 확정" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(adminApi.reviewAccountRequest).toHaveBeenLastCalledWith(3, "approve", false, "멘토 승인 확인");
    expect(screen.getByText("new_user의 회원가입 신청을 승인했습니다.").closest('[role="status"]')).toBeInTheDocument();
  });

  it("공개 비밀번호 재설정은 본인 확인 체크가 있어야 승인한다", async () => {
    const user = userEvent.setup();
    const item = application("password_reset");
    vi.mocked(adminApi.listAccountRequests).mockResolvedValue(pageOf([item]));
    vi.mocked(adminApi.reviewAccountRequest).mockResolvedValue({ ...item, status: "approved" });
    render(page());
    await chooseTab(user, "계정 수정 요청");
    await user.click(await screen.findByRole("button", { name: "new_user 신청 3 승인" }));
    const dialog = screen.getByRole("dialog", { name: "비밀번호 재설정 승인 확인" });
    expect(within(dialog).getByRole("button", { name: "승인 확정" })).toBeDisabled();
    expect(within(dialog).queryByLabelText(/비밀번호/)).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("checkbox", { name: "별도 절차로 신청자의 본인 여부를 확인했습니다." }));
    await user.click(within(dialog).getByRole("button", { name: "승인 확정" }));
    await waitFor(() => expect(adminApi.reviewAccountRequest).toHaveBeenCalledExactlyOnceWith(3, "approve", true, ""));
  });

  it("아이디 변경 신청은 변경할 아이디를 보여주고 본인 확인 없이 반려할 수 있다", async () => {
    const user = userEvent.setup();
    const item = application("username_change", { requested_username: "changed_id" });
    vi.mocked(adminApi.listAccountRequests).mockImplementation(kind => Promise.resolve(pageOf(kind === "username_change" ? [item] : [])));
    vi.mocked(adminApi.reviewAccountRequest).mockResolvedValue({ ...item, status: "rejected" });
    render(page());
    await chooseTab(user, "계정 수정 요청");
    await user.selectOptions(screen.getByLabelText("요청 종류"), "username_change");
    await user.click(await screen.findByRole("button", { name: "new_user 신청 3 반려" }));
    const dialog = screen.getByRole("dialog", { name: "아이디 변경 반려 확인" });
    expect(within(dialog).getByText("changed_id")).toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("처리 메모 (선택)"), "요청자 확인 필요");
    await user.click(within(dialog).getByRole("button", { name: "반려 확정" }));
    await waitFor(() => expect(adminApi.reviewAccountRequest).toHaveBeenCalledExactlyOnceWith(3, "reject", false, "요청자 확인 필요"));
  });

  it("신청 페이지·상태 변경 시 이전 목록을 숨기고 처리 완료 행에는 승인 버튼을 제공하지 않는다", async () => {
    const user = userEvent.setup();
    const pending = application();
    const approved = application("signup", { id: 26, username: "approved_user", status: "approved", admin_note: "확인 완료" });
    const next = deferred<ReturnType<typeof pageOf>>();
    vi.mocked(adminApi.listAccountRequests).mockImplementation((_kind, status: AccountRequestStatus, offset) => {
      if (status === "approved") return Promise.resolve(pageOf([approved]));
      return offset === 25 ? next.promise : Promise.resolve(pageOf([pending], 0, 26));
    });
    render(page());
    await chooseTab(user, "가입 승인");
    await screen.findByText("new_user");
    await user.click(screen.getByRole("button", { name: "다음" }));
    await waitFor(() => expect(adminApi.listAccountRequests).toHaveBeenLastCalledWith("signup", "pending", 25));
    expect(screen.queryByText("new_user")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "다음" })).toBeDisabled();
    await act(async () => { next.resolve(pageOf([application("signup", { id: 27, username: "last_user" })], 25, 26)); });
    await screen.findByText("last_user");
    await user.selectOptions(screen.getByLabelText("신청 상태"), "approved");
    await screen.findByText("approved_user");
    expect(adminApi.listAccountRequests).toHaveBeenLastCalledWith("signup", "approved", 0);
    expect(screen.queryByRole("button", { name: /신청 26 승인/ })).not.toBeInTheDocument();
    expect(screen.getByText("확인 완료")).toBeInTheDocument();
  });
});
