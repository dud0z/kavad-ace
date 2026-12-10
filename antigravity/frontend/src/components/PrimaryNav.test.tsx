import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { AuthContext } from "../context/authContext";
import { navigate } from "../lib/navigation";
import { DataBadge } from "./DataBadge";
import { PrimaryNav } from "./PrimaryNav";

const page = (role: "admin" | "researcher" | null) => role === null ? <PrimaryNav />
  : <AuthContext.Provider value={{ user: { id: 1, username: "ui", role, active: true }, signOut: async () => {} }}><PrimaryNav /></AuthContext.Provider>;

it("작업대의 어느 주소에 있든 같은 주요 메뉴에서 내 작업을 현재 위치로 표시한다", async () => {
  window.history.replaceState(null, "", "/projects/2/runs/22/step3");
  render(page("admin"));
  const links = screen.getAllByRole("link").map(link => link.textContent);
  expect(links).toEqual(["홈", "내 작업", "관리자 페이지"]);
  expect(screen.getByRole("link", { name: "내 작업" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "홈" })).not.toHaveAttribute("aria-current");
  await userEvent.setup().click(screen.getByRole("link", { name: "관리자 페이지" }));
  expect(window.location.pathname).toBe("/admin");
  expect(screen.getByRole("link", { name: "관리자 페이지" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "내 작업" })).not.toHaveAttribute("aria-current");
  act(() => navigate("/work"));
  expect(screen.getByRole("link", { name: "내 작업" })).toHaveAttribute("aria-current", "page");
});

it("연구자에게는 관리자 메뉴를, 로그인 전에는 작업 메뉴를 보여 주지 않는다", () => {
  const researcher = render(page("researcher"));
  expect(screen.getAllByRole("link").map(link => link.textContent)).toEqual(["홈", "내 작업"]);
  researcher.unmount();
  window.history.replaceState(null, "", "/register");
  render(page(null));
  expect(screen.getAllByRole("link").map(link => link.textContent)).toEqual(["홈", "로그인", "계정 생성"]);
});

it("데이터 등급은 세 가지 이름으로만 표시하고 좁은 자리에서도 이름을 읽을 수 있게 한다", () => {
  render(<><DataBadge kind="sample" /><DataBadge kind="restricted" detail="서열 포함" /><DataBadge kind="placeholder" /><DataBadge kind="restricted" size="icon" /><DataBadge kind="sample" size="short" /></>);
  expect(screen.getByText("샘플 데이터")).toBeInTheDocument();
  expect(screen.getByText("내보내기 제한 서열 포함")).toBeInTheDocument();
  expect(screen.getByText("자리표시자")).toBeInTheDocument();
  // 아이콘만 보이는 자리도 화면 낭독기와 툴팁으로 같은 이름을 전달한다.
  const iconOnly = screen.getByText("내보내기 제한");
  expect(iconOnly).toHaveClass("sr-only");
  expect(iconOnly.parentElement).toHaveAttribute("title", expect.stringContaining("재배포할 수 없는"));
  expect(screen.getByText("샘플")).toBeInTheDocument();
});
