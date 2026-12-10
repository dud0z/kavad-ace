import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import * as authApi from "../authApi";
import * as adminApi from "../adminApi";
import * as accountApi from "../accountApi";
import { AuthContext } from "../context/authContext";
import type { Project } from "../types";
import { profile, project } from "../test/fixtures";
import { HomePage } from "./HomePage";

vi.mock("../api");
vi.mock("../authApi");
vi.mock("../adminApi");
vi.mock("../accountApi");
// 공지와 프로젝트 목록의 내부 조회는 별도 테스트에서 검증한다.
vi.mock("./NoticeBoard", () => ({ NoticeBoard: () => <section aria-label="공지사항"><h2>공지사항</h2></section> }));
vi.mock("./ResultsDashboard", () => ({ ResultsDashboard: ({ onCreate }: { onCreate: () => void }) =>
  <section aria-label="분석 결과 대시보드"><button onClick={onCreate}>프로젝트 만들기</button></section> }));
vi.mock("./PortalWorkList", () => ({
  PortalWorkList: ({ onOpen, onCreate }: { onOpen: (projectId: number, runId: number | null) => void; onCreate: () => void }) => <section aria-label="작업 목록">
    <h2>작업 목록</h2>
    <button onClick={() => onOpen(12, 34)}>회차 있는 프로젝트 열기</button>
    <button onClick={() => onOpen(56, null)}>회차 없는 프로젝트 열기</button>
    <button onClick={onCreate}>프로젝트 만들기</button>
  </section>,
}));
vi.mock("./Modals", () => ({
  CreateProjectModal: ({ onCreated }: { onCreated: (item: Project) => void }) => <button onClick={() => onCreated(project(77))}>새 프로젝트 확정</button>,
}));

function page(role?: "researcher" | "admin") {
  const content = <HomePage loginForm={<form aria-label="주입한 로그인 양식"><label>로그인 ID<input /></label><button>로그인 제출</button></form>} />;
  return role ? <AuthContext.Provider value={{ user: { id: 1, username: "current_user", role, active: true }, signOut: vi.fn(async () => {}) }}>{content}</AuthContext.Provider> : content;
}

function expectNoAdminRequests() {
  expect(authApi.listAccounts).not.toHaveBeenCalled();
  expect(adminApi.listAdminSessions).not.toHaveBeenCalled();
  expect(adminApi.listAccountRequests).not.toHaveBeenCalled();
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "", "/");
  vi.mocked(api.getProfiles).mockResolvedValue([profile]);
  vi.mocked(authApi.listAccounts).mockResolvedValue([]);
  vi.mocked(adminApi.listAdminSessions).mockResolvedValue([]);
  vi.mocked(adminApi.listAccountRequests).mockResolvedValue({ total: 0, offset: 0, limit: 3, items: [] });
});

describe("역할별 프로젝트 홈", () => {
  it("하단의 기술 스택 링크에서 버전 창을 열고 닫으면 초점을 돌려준다", async () => {
    const user = userEvent.setup();
    render(page());
    const trigger = within(screen.getByRole("contentinfo")).getByRole("button", { name: "기술 스택 · 버전" });
    await user.click(trigger);
    expect(screen.getByRole("dialog", { name: "기술 스택 · 버전" })).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: "React" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "닫기" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
  it.each([undefined, "researcher", "admin"] as const)("역할 %s의 홈 헤더와 푸터에 정식 명칭을 표시한다", async role => {
    render(page(role));
    expect(screen.getByRole("banner")).toHaveTextContent("KAVAD-ACE");
    expect(screen.getByRole("contentinfo")).toHaveTextContent("KAVAD-ACE · Antigen Candidate Evaluation Platform");
    await act(async () => {});
  });

  it("공개 홈은 공지와 로그인 양식을 표시하고 보호 데이터를 조회하지 않는다", async () => {
    render(page());
    expect(screen.getByRole("heading", { name: "프로젝트 홈" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "공지사항" })).toBeInTheDocument();
    expect(screen.getByRole("form", { name: "주입한 로그인 양식" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "로그인" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("region", { name: "작업 목록" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "관리 현황" })).not.toBeInTheDocument();
    await act(async () => {});
    expect(api.getProfiles).not.toHaveBeenCalled();
    expectNoAdminRequests();
  });

  it("홈 회원가입 탭에서 신청한 뒤 로그인 탭으로 돌아간다", async () => {
    const user = userEvent.setup();
    vi.mocked(accountApi.requestRegistration).mockResolvedValue({ message: "접수" });
    render(page());
    await user.click(screen.getByRole("tab", { name: "회원가입" }));
    expect(screen.queryByRole("form", { name: "주입한 로그인 양식" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("ID"), { target: { value: "new-user" } });
    for (const label of ["비밀번호", "비밀번호 확인"]) fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value: "testing-password-123" } });
    await user.click(screen.getByRole("button", { name: "승인 신청" }));
    expect(await screen.findByText("가입 신청 접수 · 관리자 승인 대기")).toBeInTheDocument();
    expect(accountApi.requestRegistration).toHaveBeenCalledExactlyOnceWith("new-user", "testing-password-123");
    await user.click(screen.getByRole("button", { name: "로그인으로" }));
    expect(screen.getByRole("form", { name: "주입한 로그인 양식" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "로그인" })).toHaveAttribute("aria-selected", "true");
    expectNoAdminRequests();
  });

  it("연구자는 결과 대시보드를 먼저 보고 작업 목록은 탭으로 전환한다", async () => {
    render(page("researcher"));
    expect(screen.getByRole("heading", { name: "프로젝트 홈" })).toHaveClass("sr-only");
    expect(screen.queryByText("마지막 작업 이어가기")).not.toBeInTheDocument();
    // 공지사항이 결과 목록보다 먼저 온다.
    const notices = screen.getByRole("region", { name: "공지사항" });
    expect(notices.compareDocumentPosition(screen.getByRole("tablist", { name: "홈 메뉴" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("region", { name: "분석 결과 대시보드" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "작업 목록" })).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("tab", { name: "작업 목록" }));
    expect(screen.getByRole("region", { name: "작업 목록" })).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: "계정 메뉴" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "관리 현황" })).not.toBeInTheDocument();
    await waitFor(() => expect(api.getProfiles).toHaveBeenCalledOnce());
    expectNoAdminRequests();
  });

  it("관리자에게만 실조회 관리 패널을 추가한다", async () => {
    render(page("admin"));
    expect(screen.getByRole("region", { name: "분석 결과 대시보드" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "관리 현황" })).toBeInTheDocument();
    await waitFor(() => expect(adminApi.listAccountRequests).toHaveBeenCalledTimes(3));
    expect(authApi.listAccounts).toHaveBeenCalledOnce();
    expect(adminApi.listAdminSessions).toHaveBeenCalledOnce();
    expect(screen.queryByRole("form", { name: "주입한 로그인 양식" })).not.toBeInTheDocument();
  });

  it.each([
    ["회차 있는 프로젝트 열기", "/projects/12/runs/34"],
    ["회차 없는 프로젝트 열기", "/projects/56"],
  ])("%s는 작업대의 프로젝트·회차 주소로 연결한다", async (label, target) => {
    const user = userEvent.setup();
    render(page("researcher"));
    await user.click(screen.getByRole("tab", { name: "작업 목록" }));
    await user.click(screen.getByRole("button", { name: label }));
    expect(`${window.location.pathname}${window.location.search}`).toBe(target);
    expectNoAdminRequests();
  });

  it("홈에서 프로젝트를 만들면 새 프로젝트 작업대로 연다", async () => {
    const user = userEvent.setup();
    render(page("researcher"));
    await waitFor(() => expect(api.getProfiles).toHaveBeenCalledOnce());
    await user.click(screen.getByRole("button", { name: "프로젝트 만들기" }));
    await user.click(await screen.findByRole("button", { name: "새 프로젝트 확정" }));
    expect(`${window.location.pathname}${window.location.search}`).toBe("/projects/77");
    expectNoAdminRequests();
  });
});
