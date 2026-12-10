import { useContext, type ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, createProject } from "../api";
import { AuthContext } from "../context/authContext";
import { AUTH_EXPIRED_EVENT, getCsrfToken, setCsrfToken } from "../lib/authSession";
import { navigate } from "../lib/navigation";
import { AuthGate } from "./AuthGate";
import { PageLink } from "./PageLink";

// 게이트 검증에서 홈의 공지·관리 정보 조회를 분리한다.
vi.mock("./HomePage", () => ({
  HomePage: ({ loginForm }: { loginForm?: ReactNode }) => {
    const auth = useContext(AuthContext);
    return <main><h1>역할별 홈</h1>{auth ? <p>{auth.user.username} 홈</p> : loginForm}<PageLink href="/register">가입 페이지</PageLink></main>;
  },
}));
vi.mock("./AdminPage", () => ({ AdminPage: () => <p>관리자 전용 내용</p> }));

afterEach(() => setCsrfToken(null));
beforeEach(() => window.history.replaceState(null, "", "/workspace"));
const session = { user: { id: 1, username: "reviewer", role: "researcher", active: true }, csrf_token: "test-csrf" };
const response = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value });

it.each(["/work", "/workspace"])("미로그인 %s 경로는 작업대를 숨긴다", async path => {
  window.history.replaceState(null, "", path);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({ detail: "로그인 필요" }, 401)));
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  expect(await screen.findByLabelText("사용자 이름")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "KAVAD-ACE 로그인" })).toBeInTheDocument();
  expect(screen.queryByText("보호된 화면")).not.toBeInTheDocument();
});

it("로그인 후 역할별 홈으로 이동하고 보호 작업대와 CSRF 세션을 유지한다", async () => {
  const fetch = vi.fn().mockImplementation((url: string, _init?: RequestInit) => {
    if (url === "/api/auth/me") return Promise.resolve(response({ detail: "로그인 필요" }, 401));
    if (url === "/api/auth/login") return Promise.resolve(response(session));
    if (url === "/api/projects") return Promise.resolve(response({ id: 1 }));
    return Promise.reject(new Error(`예상하지 않은 요청: ${url}`));
  });
  vi.stubGlobal("fetch", fetch);
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  fireEvent.change(await screen.findByLabelText("사용자 이름"), { target: { value: "reviewer" } });
  fireEvent.change(screen.getByLabelText("비밀번호"), { target: { value: "test-password-only" } });
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByRole("heading", { name: "역할별 홈" })).toBeInTheDocument();
  expect(screen.getByText("reviewer 홈")).toBeInTheDocument();
  expect(screen.queryByText("보호된 화면")).not.toBeInTheDocument();
  expect(window.location.pathname).toBe("/");
  await createProject("일반 메타데이터", 1);
  const write = fetch.mock.calls.find(call => call[0] === "/api/projects");
  expect(new Headers(write?.[1]?.headers).get("X-CSRF-Token")).toBe("test-csrf");
  expect(localStorage.length).toBe(0);
  act(() => navigate("/work"));
  expect(await screen.findByText("보호된 화면")).toBeInTheDocument();
});

it("세션 만료 이벤트는 기존 작업대를 제거하고 로그인으로 이동한다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(session)));
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  expect(await screen.findByText("보호된 화면")).toBeInTheDocument();
  act(() => window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT)));
  expect(await screen.findByText("로그인이 만료되었습니다. 다시 로그인해주세요.")).toBeInTheDocument();
  expect(window.location.pathname).toBe("/login");
  expect(screen.queryByText("보호된 화면")).not.toBeInTheDocument();
  expect(getCsrfToken()).toBeNull();
});

it("로그아웃 204 본문을 파싱하지 않고 화면과 메모리 세션을 비운다", async () => {
  window.history.replaceState(null, "", "/account-request");
  const emptyBody = vi.fn().mockRejectedValue(new SyntaxError("empty"));
  const fetch = vi.fn().mockImplementation((url: string) => Promise.resolve(url === "/api/auth/me"
    ? response(session) : { ok: true, status: 204, json: emptyBody }));
  vi.stubGlobal("fetch", fetch);
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  fireEvent.click(await screen.findByRole("button", { name: "로그아웃" }));
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
  expect(window.location.pathname).toBe("/");
  expect(emptyBody).not.toHaveBeenCalled();
  expect(getCsrfToken()).toBeNull();
});

it("로그인 거부와 쓰기 요청의 401 오류를 알린다", async () => {
  const fetch = vi.fn().mockResolvedValue(response({ detail: "로그인 필요" }, 401));
  vi.stubGlobal("fetch", fetch);
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  fireEvent.change(await screen.findByLabelText("사용자 이름"), { target: { value: "reviewer" } });
  fireEvent.change(screen.getByLabelText("비밀번호"), { target: { value: "test-password-only" } });
  fetch.mockResolvedValueOnce(response({ detail: "계정 또는 비밀번호 오류" }, 401));
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByText("계정 또는 비밀번호 오류")).toBeInTheDocument();
  const expired = vi.fn();
  window.addEventListener(AUTH_EXPIRED_EVENT, expired);
  try {
    await act(async () => { await expect(createProject("메타데이터", 1)).rejects.toBeInstanceOf(ApiError); });
    await waitFor(() => expect(expired).toHaveBeenCalledOnce());
  } finally { window.removeEventListener(AUTH_EXPIRED_EVENT, expired); }
});

it("미로그인 홈에서 가입 페이지로 이동한다", async () => {
  window.history.replaceState(null, "", "/");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({ detail: "로그인 필요" }, 401)));
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  expect(await screen.findByRole("heading", { name: "역할별 홈" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("link", { name: "가입 페이지" }));
  expect(await screen.findByRole("heading", { name: "계정 생성 신청" })).toBeInTheDocument();
  expect(screen.getByRole("main")).toHaveFocus();
  expect(window.location.pathname).toBe("/register");
});

it("연구자의 관리자 페이지 진입을 차단한다", async () => {
  window.history.replaceState(null, "", "/admin");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(session)));
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  expect(await screen.findByText("관리자 권한이 필요합니다.")).toBeInTheDocument();
  expect(screen.queryByText("관리자 전용 내용")).not.toBeInTheDocument();
});

it("공유받은 분석 주소는 로그인 전에는 숨기고 로그인하면 그 주소의 화면을 그대로 연다", async () => {
  window.history.replaceState(null, "", "/projects/2/runs/22/step4?filter=both");
  const fetch = vi.fn().mockImplementation((url: string) => {
    if (url === "/api/auth/me") return Promise.resolve(response({ detail: "로그인 필요" }, 401));
    if (url === "/api/auth/login") return Promise.resolve(response(session));
    return Promise.reject(new Error(`예상하지 않은 요청: ${url}`));
  });
  vi.stubGlobal("fetch", fetch);
  render(<AuthGate><p>보호된 화면</p></AuthGate>);
  fireEvent.change(await screen.findByLabelText("사용자 이름"), { target: { value: "reviewer" } });
  expect(screen.queryByText("보호된 화면")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("비밀번호"), { target: { value: "test-password-only" } });
  fireEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByText("보호된 화면")).toBeInTheDocument();
  expect(window.location.pathname + window.location.search).toBe("/projects/2/runs/22/step4?filter=both");
});

it("작업대 안에서 모듈을 옮길 때는 누른 자리의 초점을 본문으로 빼앗지 않는다", async () => {
  window.history.replaceState(null, "", "/projects/2/runs/22/step1");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(session)));
  render(<AuthGate><main id="main" tabIndex={-1}><button>모듈 탭</button></main></AuthGate>);
  const tab = await screen.findByRole("button", { name: "모듈 탭" });
  tab.focus();
  act(() => navigate("/projects/2/runs/22/step2"));
  expect(tab).toHaveFocus();
  // 작업대를 벗어나는 이동은 새 페이지이므로 기존처럼 본문 시작으로 초점을 옮긴다.
  act(() => navigate("/admin"));
  expect(tab).not.toBeInTheDocument();
});
