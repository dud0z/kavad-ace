import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { run, summary } from "../test/fixtures";
import { ModuleSearchDialog } from "./ModuleSearchDialog";

function setup() {
  const onSelect = vi.fn();
  function Page() {
    const [open, setOpen] = useState(false);
    const current = summary();
    current.md = { job_id: "md", status: "SUCCEEDED", mean_rmsd_angstrom: 1.234, is_mock: true };
    return <RunWorkspaceContext.Provider value={{ run: run(1), summary: current, dataVersion: "v1", jobs: [], refresh: async () => {}, error: null, loading: false }}>
      <label>본문 입력<input aria-label="본문 입력" defaultValue="유지할 검색 조건" /></label>
      <button onClick={() => setOpen(true)}>전체 모듈 열기</button>
      {open && <ModuleSearchDialog current="step1" onSelect={onSelect} onClose={() => setOpen(false)} />}
    </RunWorkspaceContext.Provider>;
  }
  render(<Page />);
  return { user: userEvent.setup(), onSelect };
}

it("열 때 검색창에 초점을 두고 현재 모듈과 저장된 결과를 표시한다", async () => {
  const { user } = setup();
  await user.click(screen.getByRole("button", { name: "전체 모듈 열기" }));
  expect(screen.getByRole("searchbox", { name: "모듈 검색" })).toHaveFocus();
  expect(screen.getByRole("status")).toHaveTextContent("6개 모듈");
  expect(screen.getByRole("button", { name: "서열 · 정렬 열기" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByText(/MD RMSD 1.23 Å · Mock/)).toBeInTheDocument();
});

it.each([
  ["  oPeNmM   rmsf  ", "분자동역학(MD) 열기", "md"],
  ["구조예측", "구조 예측 열기", "step3"],
  ["체크섬", "산출물 · 이력 열기", "artifacts"],
])("이름·설명·여러 키워드 '%s'를 검색하고 선택 후 본문 입력을 보존한다", async (query, label, key) => {
  const { user, onSelect } = setup();
  const opener = screen.getByRole("button", { name: "전체 모듈 열기" });
  await user.click(opener);
  await user.type(screen.getByRole("searchbox"), query);
  expect(within(screen.getByRole("list", { name: "모듈 검색 결과" })).getAllByRole("button")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: label }));
  expect(onSelect).toHaveBeenCalledWith(key);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
  expect(screen.getByRole("textbox", { name: "본문 입력" })).toHaveValue("유지할 검색 조건");
});

it("검색 결과가 없으면 입력을 초기화하고, 조합 중 Enter는 모듈을 열지 않는다", async () => {
  const { user, onSelect } = setup();
  await user.click(screen.getByRole("button", { name: "전체 모듈 열기" }));
  const search = screen.getByRole("searchbox");
  await user.type(search, "없는모듈xyz");
  expect(screen.getByRole("status")).toHaveTextContent("0개 모듈");
  expect(screen.getByText("일치하는 모듈이 없습니다.")).toBeInTheDocument();
  await user.keyboard("{ArrowDown}{Enter}");
  expect(onSelect).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "검색 초기화" }));
  expect(search).toHaveFocus();
  expect(screen.getByRole("status")).toHaveTextContent("6개 모듈");
  await user.type(search, "OpenMM");
  fireEvent.keyDown(search, { key: "Enter", isComposing: true });
  expect(onSelect).not.toHaveBeenCalled();
  await user.keyboard("{Enter}");
  expect(onSelect).toHaveBeenCalledWith("md");
});

it("검색 결과를 상하·Home·End로 탐색하며 Enter 전에는 모듈을 바꾸지 않는다", async () => {
  const { user, onSelect } = setup();
  await user.click(screen.getByRole("button", { name: "전체 모듈 열기" }));
  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("button", { name: "산출물 · 이력 열기" })).toHaveFocus();
  await user.keyboard("{Home}{ArrowDown}");
  expect(screen.getByRole("button", { name: "실험 구조 열기" })).toHaveFocus();
  await user.keyboard("{End}{ArrowDown}");
  expect(screen.getByRole("button", { name: "서열 · 정렬 열기" })).toHaveFocus();
  expect(onSelect).not.toHaveBeenCalled();
  await user.keyboard("{Enter}");
  expect(onSelect).toHaveBeenCalledWith("step1");
});

it.each(["", "OpenMM", "없는모듈"])("검색어 '%s'와 무관하게 Escape 한 번으로 닫고 열기 버튼에 초점을 돌려준다", async query => {
  const { user, onSelect } = setup();
  const opener = screen.getByRole("button", { name: "전체 모듈 열기" });
  await user.click(opener);
  if (query) await user.type(screen.getByRole("searchbox"), query);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
  expect(onSelect).not.toHaveBeenCalled();
});
