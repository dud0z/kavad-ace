import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import { Step1SequenceView } from "./Step1SequenceView";
vi.mock("../../api");

it("기준 서열이 없으면 직접 입력을 기본으로 표시하고 미등록 CVV를 비활성화한다", async () => {
  render(<ToastProvider><RunWorkspaceContext.Provider value={{ run: run(1), summary: summary(), jobs: [], dataVersion: "v1", refresh: async () => {}, error: null, loading: false }}>
    <Step1SequenceView />
  </RunWorkspaceContext.Provider></ToastProvider>);
  await userEvent.setup().click(screen.getByRole("tab", { name: "정렬 · CVV 비교" }));
  expect(screen.getByRole("button", { name: "직접 입력", pressed: true })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "프로파일 CVV (미등록)" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "정렬 · Identity 계산" })).toBeDisabled();
});

it("작업대가 넘긴 하위 화면을 열고 탭 이동은 작업대에 알려 주소에 반영하게 한다", async () => {
  const onSubChange = vi.fn();
  const view = (sub: string | null) => <ToastProvider><RunWorkspaceContext.Provider value={{ run: run(1), summary: summary(), jobs: [], dataVersion: "v1", refresh: async () => {}, error: null, loading: false }}>
    <Step1SequenceView sub={sub} onSubChange={onSubChange} />
  </RunWorkspaceContext.Provider></ToastProvider>;
  const current = render(view("align"));
  expect(screen.getByRole("tab", { name: "정렬 · CVV 비교" })).toHaveAttribute("aria-selected", "true");
  await userEvent.setup().click(screen.getByRole("tab", { name: /숙주 정규화/ }));
  expect(onSubChange).toHaveBeenCalledExactlyOnceWith("host", undefined);
  // 주소가 바뀌기 전에는 화면을 스스로 바꾸지 않는다. 주소가 유일한 기준이다.
  expect(screen.getByRole("tab", { name: "정렬 · CVV 비교" })).toHaveAttribute("aria-selected", "true");
  current.rerender(view("unknown-screen"));
  expect(screen.getByRole("tab", { name: "데이터 수집" })).toHaveAttribute("aria-selected", "true");
});
