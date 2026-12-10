import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as authApi from "../authApi";
import type { Account, AuditEvent } from "../authApi";
import { AuthContext } from "../context/authContext";
import { deferred } from "../test/fixtures";
import { AccountControls, AuditPanel, UsersPanel } from "./AccountControls";

vi.mock("../authApi");

const administrator: Account = { id: 1, username: "local_admin", role: "admin", active: true };
const researcher: Account = { id: 2, username: "local_researcher", role: "researcher", active: true };

function page(user: Account = administrator, hideNavigation = false, compact = false) {
  return <AuthContext.Provider value={{ user, signOut: vi.fn(async () => {}) }}><AccountControls hideNavigation={hideNavigation} compact={compact} /></AuthContext.Provider>;
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(authApi.listAccounts).mockResolvedValue([administrator]);
});

describe("역할별 계정 관리 화면", () => {
  it("축약 메뉴에서도 역할별 경로를 유지하고 Escape·바깥 클릭으로 닫는다", async () => {
    const user = userEvent.setup();
    render(<><button>본문 영역</button>{page(administrator, false, true)}</>);
    const trigger = screen.getByText("계정").closest("summary")!;
    const details = trigger.closest("details")!;
    expect(details).not.toHaveAttribute("open");
    await user.click(trigger);
    expect(details).toHaveAttribute("open");
    expect(screen.getByRole("link", { name: "프로젝트 홈" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: "관리자 페이지" })).toHaveAttribute("href", "/admin");
    expect(screen.getByRole("link", { name: "계정 변경 요청" })).toHaveAttribute("href", "/account-request");
    await user.keyboard("{Escape}");
    expect(details).not.toHaveAttribute("open");
    expect(trigger).toHaveFocus();
    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: "본문 영역" }));
    expect(details).not.toHaveAttribute("open");
    expect(authApi.listAccounts).not.toHaveBeenCalled();
  });

  it("연구자에게 관리 진입점을 숨기고 관리자 데이터를 요청하지 않는다", () => {
    render(page(researcher));
    expect(screen.getByText("local_researcher · 연구자")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "관리자 페이지" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "내 작업" })).toHaveAttribute("href", "/work");
    expect(screen.getByRole("link", { name: "계정 변경 요청" })).toHaveAttribute("href", "/account-request");
    expect(screen.getByRole("button", { name: "로그아웃" })).toBeEnabled();
    expect(authApi.listAccounts).not.toHaveBeenCalled();
    expect(authApi.listAuditEvents).not.toHaveBeenCalled();
  });

  it("관리자에게 독립 페이지 링크를 제공하고 탐색 메뉴에서는 관리 데이터를 조회하지 않는다", () => {
    render(page());
    expect(screen.getByRole("link", { name: "관리자 페이지" })).toHaveAttribute("href", "/admin");
    expect(screen.queryByRole("button", { name: "계정·감사 관리" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(authApi.listAccounts).not.toHaveBeenCalled();
    expect(authApi.listAuditEvents).not.toHaveBeenCalled();
  });

  it("상단 탐색 메뉴가 있을 때 내 작업·관리자 링크를 중복 표시하지 않는다", () => {
    render(page(administrator, true));
    expect(screen.queryByRole("link", { name: "관리자 페이지" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "내 작업" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "계정 변경 요청" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "로그아웃" })).toBeInTheDocument();
  });

  it("이용자 관리 패널은 본인의 역할 변경·비활성화를 막는다", async () => {
    render(<UsersPanel selfId={administrator.id} />);
    await screen.findByText("local_admin (본인)");
    expect(authApi.listAccounts).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("combobox", { name: "local_admin 역할" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "비활성화" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "비밀번호 변경: local_admin" })).toBeEnabled();
  });

  it("계정 생성 중 중복 제출을 막고 성공하면 목록을 갱신하고 비밀번호를 지운다", async () => {
    const user = userEvent.setup();
    const creation = deferred<Account>();
    const created: Account = { id: 3, username: "new_user", role: "admin", active: true };
    vi.mocked(authApi.createAccount).mockReturnValue(creation.promise);
    vi.mocked(authApi.listAccounts).mockResolvedValueOnce([administrator]).mockResolvedValue([administrator, created]);
    render(<UsersPanel selfId={administrator.id} />);
    await screen.findByText("local_admin (본인)");
    await user.type(screen.getByLabelText("새 사용자 이름"), "new_user");
    await user.type(screen.getByLabelText("초기 비밀번호"), "TestingPassword42!");
    await user.selectOptions(screen.getByLabelText("역할", { exact: true }), "admin");
    await user.click(screen.getByRole("button", { name: "계정 만들기" }));
    expect(authApi.createAccount).toHaveBeenCalledExactlyOnceWith("new_user", "TestingPassword42!", "admin");
    expect(screen.getByRole("button", { name: /계정 만들기/ })).toBeDisabled();
    await act(async () => { creation.resolve(created); });
    await screen.findByText("new_user");
    expect(authApi.listAccounts).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText("새 사용자 이름")).toHaveValue("");
    expect(screen.getByLabelText("초기 비밀번호")).toHaveValue("");
    expect(screen.getByRole("button", { name: "계정 만들기" })).toBeEnabled();
  });

  it("계정 생성 실패를 알리고 입력을 유지해 다시 시도할 수 있게 한다", async () => {
    const user = userEvent.setup();
    vi.mocked(authApi.createAccount).mockRejectedValue(new Error("이미 존재하는 사용자 이름입니다."));
    render(<UsersPanel selfId={administrator.id} />);
    await screen.findByText("local_admin (본인)");
    await user.type(screen.getByLabelText("새 사용자 이름"), "existing_user");
    await user.type(screen.getByLabelText("초기 비밀번호"), "TestingPassword42!");
    await user.click(screen.getByRole("button", { name: "계정 만들기" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("이미 존재하는 사용자 이름입니다.");
    expect(screen.getByLabelText("새 사용자 이름")).toHaveValue("existing_user");
    expect(screen.getByLabelText("초기 비밀번호")).toHaveValue("TestingPassword42!");
    expect(screen.getByRole("button", { name: "계정 만들기" })).toBeEnabled();
    expect(authApi.listAccounts).toHaveBeenCalledTimes(1);
  });

  it("감사 다음 페이지 조회 동안 이전 이력을 숨기고 25건 단위 이동과 경계를 적용한다", async () => {
    const user = userEvent.setup();
    const event = (id: number, username: string): AuditEvent => ({
      id, user_id: id, username, method: "GET", route: "/api/projects", target_json: null,
      status_code: 200, request_id: `request-${id}`, created_at: "2026-01-01T00:00:00Z",
    });
    const firstPage = { total: 26, offset: 0, limit: 25, items: [event(1, "first_actor")] };
    const lastPage = { total: 26, offset: 25, limit: 25, items: [event(26, "last_actor")] };
    const nextPage = deferred<typeof lastPage>();
    vi.mocked(authApi.listAuditEvents).mockImplementation(offset => offset === 25 ? nextPage.promise : Promise.resolve(firstPage));
    render(<AuditPanel />);
    const panel = screen.getByRole("region", { name: "감사 이력" });
    await within(panel).findByText("first_actor");
    expect(within(panel).getByRole("button", { name: "이전" })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "다음" })).toBeEnabled();
    await user.click(within(panel).getByRole("button", { name: "다음" }));
    await waitFor(() => expect(authApi.listAuditEvents).toHaveBeenLastCalledWith(25));
    expect(screen.queryByText("first_actor")).not.toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "이전" })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "다음" })).toBeDisabled();
    await act(async () => { nextPage.resolve(lastPage); });
    await within(panel).findByText("last_actor");
    expect(within(panel).getByText("요청 ID: request-26")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "다음" })).toBeDisabled();
    await user.click(within(panel).getByRole("button", { name: "이전" }));
    await within(panel).findByText("first_actor");
    expect(authApi.listAuditEvents).toHaveBeenLastCalledWith(0);
  });
});

it("작업대 헤더용 설정은 주요 링크를 좁은 화면의 계정 메뉴에만 남긴다", () => {
  render(<AuthContext.Provider value={{ user: administrator, signOut: async () => {} }}><AccountControls compact hideNavigation="md" /></AuthContext.Provider>);
  // 넓은 화면에서는 상단 주요 메뉴가 같은 링크를 제공하므로 숨기고, 계정 관련 항목은 항상 보인다.
  expect(screen.getByRole("link", { name: "프로젝트 홈" })).toHaveClass("md:hidden");
  expect(screen.getByRole("link", { name: "관리자 페이지" })).toHaveClass("md:hidden");
  expect(screen.getByRole("link", { name: "계정 변경 요청" })).not.toHaveClass("md:hidden");
});
