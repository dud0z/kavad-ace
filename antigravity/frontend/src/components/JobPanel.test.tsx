import { useState } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { ToastProvider } from "../context/Toast";
import { run, summary } from "../test/fixtures";
import type { Job } from "../types";
import { JobPanel, type JobPanelProps } from "./JobPanel";

vi.mock("../api");
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getJob).mockImplementation(async id => ({ ...jobs.find(job => job.id === id)!, logs: `${id} 로그` }));
});

const running: Job = { id: "UI-RUNNING", run_id: 1, job_type: "STRUCTURE_PREDICT", status: "RUNNING", progress: 42, queued_at: "2026-01-01T00:02:00Z" };
const done: Job = { id: "UI-DONE", run_id: 1, job_type: "ALIGNMENT", status: "SUCCEEDED", progress: 100, queued_at: "2026-01-01T00:01:00Z" };
const failed: Job = { id: "UI-FAILED", run_id: 1, job_type: "RCSB_SEARCH", status: "FAILED", progress: 10, queued_at: "2026-01-01T00:00:00Z",
  error_class: "UI_ERROR", error_message: "개발 검사 오류" };
const jobs = [running, done, failed];

function Harness({ list = jobs, initial = null, ...props }: Partial<JobPanelProps> & { list?: Job[]; initial?: string | null }) {
  const [selectedId, setSelectedId] = useState<string | null>(initial);
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: run(1), summary: summary(), jobs: list, dataVersion: "v1", refresh: async () => {}, error: null, loading: false,
  }}>
    <button>패널을 연 버튼</button>
    <JobPanel open docked selectedId={selectedId} onSelect={id => { props.onSelect?.(id); setSelectedId(id); }}
      onClose={props.onClose ?? (() => {})} onOpenModule={props.onOpenModule} {...("open" in props ? { open: props.open } : {})} {...("docked" in props ? { docked: props.docked } : {})} />
  </RunWorkspaceContext.Provider></ToastProvider>;
}

it("고정 패널은 본문을 가리는 대화상자가 아니며 전체 작업의 진행 상황을 한눈에 보여 준다", () => {
  render(<Harness />);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  const panel = screen.getByRole("complementary", { name: "작업 패널" });
  expect(within(panel).getByRole("heading", { name: /작업 3건/ })).toBeInTheDocument();
  expect(panel).toHaveTextContent("진행·대기 1");
  expect(panel).toHaveTextContent("실패 1");
  const bars = within(panel).getAllByRole("progressbar", { name: "진행률" });
  expect(bars.map(bar => bar.getAttribute("aria-valuenow"))).toEqual(["42", "100", "10"]);
  // 목록에서는 상세·로그를 불러오지 않는다.
  expect(within(panel).queryByRole("log")).not.toBeInTheDocument();
  expect(api.getJob).not.toHaveBeenCalled();
});

it("작업을 고르면 같은 패널에서 상세로 바뀌고 목록으로 돌아올 수 있다", async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  render(<Harness onSelect={onSelect} />);
  const panel = screen.getByRole("complementary", { name: "작업 패널" });
  await user.click(within(panel).getByRole("button", { name: /UI-FAILED/ }));
  expect(onSelect).toHaveBeenLastCalledWith("UI-FAILED");
  expect(within(panel).getByRole("heading", { name: "RCSB 구조 검색" })).toBeInTheDocument();
  expect(within(panel).getByRole("progressbar", { name: "진행률" })).toHaveAttribute("aria-valuenow", "10");
  expect(await within(panel).findByRole("log")).toHaveTextContent("UI-FAILED 로그");
  expect(within(panel).getByText("개발 검사 오류")).toBeInTheDocument();
  expect(within(panel).getByRole("button", { name: "재시도" })).toBeEnabled();
  expect(within(panel).queryByRole("list", { name: "작업 목록" })).not.toBeInTheDocument();
  await user.click(within(panel).getByRole("button", { name: "작업 목록으로" }));
  expect(onSelect).toHaveBeenLastCalledWith(null);
  expect(within(panel).getByRole("list", { name: "작업 목록" })).toBeInTheDocument();
});

it("상세에서 그 작업을 실행한 모듈 화면으로 바로 이동할 수 있다", async () => {
  const user = userEvent.setup();
  const onOpenModule = vi.fn();
  const view = render(<Harness initial="UI-DONE" onOpenModule={onOpenModule} />);
  await user.click(screen.getByRole("button", { name: "결과 보기 · 서열 · 정렬" }));
  expect(onOpenModule).toHaveBeenCalledExactlyOnceWith({ tab: "step1", sub: "align" });
  view.unmount();
  render(<Harness initial="UI-RUNNING" onOpenModule={onOpenModule} />);
  expect(screen.getByRole("button", { name: "구조 예측 화면으로 이동" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "취소" })).toBeEnabled();
});

it("이동할 곳을 받지 않은 단독 배치에서는 이동 버튼을 만들지 않는다", () => {
  render(<Harness initial="UI-DONE" />);
  expect(screen.getByRole("heading", { name: "정렬 · CVV 비교" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /결과 보기/ })).not.toBeInTheDocument();
});

it("닫기 버튼과 Esc로 닫아 본문에 전체 폭을 돌려준다", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  render(<Harness onClose={onClose} />);
  const panel = screen.getByRole("complementary", { name: "작업 패널" });
  await user.click(within(panel).getByRole("button", { name: "작업 패널 닫기" }));
  within(panel).getByRole("button", { name: /UI-RUNNING/ }).focus();
  await user.keyboard("{Escape}");
  expect(onClose).toHaveBeenCalledTimes(2);
});

it("사용자가 연 패널은 초점을 받고 닫으면 열었던 버튼으로 돌려주며, 복원된 패널은 초점을 가져가지 않는다", async () => {
  const restored = render(<Harness />);
  expect(screen.getByRole("complementary", { name: "작업 패널" })).not.toHaveFocus();
  restored.unmount();
  const view = render(<Harness open={false} />);
  const opener = screen.getByRole("button", { name: "패널을 연 버튼" });
  opener.focus();
  view.rerender(<Harness open />);
  expect(screen.getByRole("complementary", { name: "작업 패널" })).toHaveFocus();
  view.rerender(<Harness open={false} />);
  expect(opener).toHaveFocus();
});

it("주소가 가리킨 작업이 없으면 빈 상세 대신 목록과 사유를 보여 준다", () => {
  render(<Harness initial="UI-GONE" />);
  expect(screen.getByRole("status")).toHaveTextContent("UI-GONE");
  expect(screen.getByRole("list", { name: "작업 목록" })).toBeInTheDocument();
});

it("고정 패널은 새 작업이 시작돼도 보고 있던 화면을 바꾸지 않고 목록에만 추가한다", () => {
  const onSelect = vi.fn();
  const view = render(<Harness list={[done]} onSelect={onSelect} />);
  const fresh: Job = { ...running, id: "UI-NEW" };
  view.rerender(<Harness list={[fresh, done]} onSelect={onSelect} />);
  expect(screen.getByRole("button", { name: /UI-NEW/ })).toBeInTheDocument();
  expect(onSelect).not.toHaveBeenCalled();
});

it("닫혀 있어도 작업 종료를 알린다", async () => {
  const view = render(<Harness open={false} list={[running]} />);
  expect(screen.queryByRole("complementary", { name: "작업 패널" })).not.toBeInTheDocument();
  view.rerender(<Harness open={false} list={[{ ...running, status: "SUCCEEDED", progress: 100 }]} />);
  expect(await screen.findByText("구조 예측 (ColabFold) 완료")).toBeInTheDocument();
});

it("대화상자에서는 목록과 상세를 나란히 보여 주고 처음 보여 준 작업을 선택으로 고정한다", async () => {
  const onSelect = vi.fn();
  render(<Harness docked={false} onSelect={onSelect} />);
  const dialog = screen.getByRole("dialog", { name: "작업 목록 (3)" });
  // 고르지 않았으면 진행 중인 작업부터 보여 준다.
  expect(onSelect).toHaveBeenCalledExactlyOnceWith("UI-RUNNING");
  expect(within(dialog).getByRole("list", { name: "작업 목록" })).toBeInTheDocument();
  expect(within(dialog).getByRole("heading", { name: "구조 예측 (ColabFold)" })).toBeInTheDocument();
  expect(await within(dialog).findByRole("log")).toHaveTextContent("UI-RUNNING 로그");
  expect(within(dialog).getByRole("button", { name: /UI-RUNNING/ })).toHaveAttribute("aria-pressed", "true");
  expect(within(dialog).queryByRole("button", { name: "작업 목록으로" })).not.toBeInTheDocument();
});
