import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ErrorBoundary } from "./ErrorBoundary";
import { LoadFeedback } from "./LoadFeedback";
import { HelpTooltip, Modal } from "./ui";

describe("도움말과 오류 복구", () => {
  it("도움말 재클릭과 Esc가 설명을 닫고 키보드 포커스를 유지한다", async () => {
    const user = userEvent.setup();
    render(<HelpTooltip content="설명 내용" label="테스트" />);
    const trigger = screen.getByRole("button", { name: "테스트 도움말" });
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    await user.click(trigger);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    await user.click(trigger);
    await user.keyboard("{Escape}");
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("모달 안의 도움말은 모달의 표시·포커스 범위에 속한다", async () => {
    const user = userEvent.setup();
    render(<Modal title="테스트 모달" onClose={vi.fn()}><HelpTooltip content="모달 설명" label="모달" /></Modal>);
    await user.click(screen.getByRole("button", { name: "모달 도움말" }));
    expect(screen.getByRole("dialog")).toContainElement(screen.getByRole("tooltip"));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("상세 오류는 도움말에 두고 재시도 동작을 제공한다", async () => {
    const user = userEvent.setup();
    const reload = vi.fn().mockResolvedValue(undefined);
    render(<LoadFeedback label="목록" resource={{ data: null, loading: false, error: "HTTP 503 상세", reload }} />);
    expect(screen.queryByText("HTTP 503 상세")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "목록 조회 오류 도움말" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("HTTP 503 상세");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(reload).toHaveBeenCalledOnce();
  });

  it("화면 렌더링 오류 후 데이터를 지우지 않고 다시 연다", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    let crash = true;
    function Child() { if (crash) throw new Error("표시 오류"); return <p>복구된 화면</p>; }
    localStorage.setItem("kavad.projectId", "7");
    const user = userEvent.setup();
    render(<ErrorBoundary><Child /></ErrorBoundary>);
    expect(screen.getByRole("alert")).toHaveTextContent("화면을 표시할 수 없습니다.");
    crash = false;
    await user.click(screen.getByRole("button", { name: "화면 다시 열기" }));
    expect(screen.getByText("복구된 화면")).toBeInTheDocument();
    expect(localStorage.getItem("kavad.projectId")).toBe("7");
  });
});
