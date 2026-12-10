import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { AuthContext } from "../context/authContext";
import { PortalHeader } from "./PortalHeader";
import { SkipLink } from "./SkipLink";

beforeEach(() => window.history.replaceState(null, "", "/admin"));

it("현재 페이지를 표시하고 탐색하면 선택 표시를 갱신한다", async () => {
  const user = userEvent.setup();
  render(<AuthContext.Provider value={{ user: { id: 1, username: "review_admin", role: "admin", active: true }, signOut: vi.fn(async () => {}) }}><PortalHeader compact /></AuthContext.Provider>);
  expect(screen.getByRole("link", { name: "관리자 페이지" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "홈" })).not.toHaveAttribute("aria-current");
  await user.click(screen.getByRole("link", { name: "홈" }));
  expect(screen.getByRole("link", { name: "홈" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "관리자 페이지" })).not.toHaveAttribute("aria-current");
});

it("본문 바로가기는 헤더를 건너뛰고 본문에 초점을 전달한다", () => {
  render(<><SkipLink /><PortalHeader compact /><main id="main" tabIndex={-1}><h1>페이지 본문</h1></main></>);
  fireEvent.click(screen.getByRole("link", { name: "본문 바로가기" }));
  expect(screen.getByRole("main")).toHaveFocus();
});
