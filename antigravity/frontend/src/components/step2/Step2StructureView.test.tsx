import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import { Step2StructureView } from "./Step2StructureView";

it("빈 검색어는 명확한 안내와 함께 검색 입력에 포커스를 둔다", async () => {
  const user = userEvent.setup();
  render(page());
  await user.click(screen.getByRole("button", { name: "구조 검색 설정·실행" }));
  expect(screen.getByPlaceholderText("단백질명, 유전자명 또는 PDB ID(예: 7LKH)를 입력하세요")).toHaveFocus();
});

vi.mock("../../api");
vi.mock("./ProteinViewer3D", () => ({ ProteinViewer3D: () => <div>저장된 구조 화면</div> }));

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getPdbCandidates).mockResolvedValue([]);
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: false });
});

function page() {
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: run(1), summary: summary(), jobs: [], dataVersion: "layout", refresh: async () => {}, error: null, loading: false,
  }}><Step2StructureView /></RunWorkspaceContext.Provider></ToastProvider>;
}

it("검색 설정은 필요할 때 열고 닫아도 조건을 유지하며 실행 전에는 요청하지 않는다", async () => {
  const user = userEvent.setup();
  render(page());
  await screen.findByText("후보 구조가 없습니다.");
  expect(screen.queryByRole("textbox", { name: "검색어 (full-text)" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "구조 검색 설정·실행" }));
  await user.type(screen.getByRole("textbox", { name: "검색어 (full-text)" }), "UI_FIXTURE_ONLY");
  fireEvent.change(screen.getByRole("spinbutton", { name: "최대 건수" }), { target: { value: "12" } });
  await user.click(screen.getByRole("button", { name: "닫기" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "구조 검색 설정·실행" }));
  expect(screen.getByRole("textbox", { name: "검색어 (full-text)" })).toHaveValue("UI_FIXTURE_ONLY");
  expect(screen.getByRole("spinbutton", { name: "최대 건수" })).toHaveValue(12);
  expect(screen.getByRole("button", { name: "검색 실행" })).toBeEnabled();
  expect(api.triggerStructureSearch).not.toHaveBeenCalled();
});

it("검색 설정·승인 상태를 뷰어 열에 쌓고 후보 목록을 반대 열 상단에서 시작한다", async () => {
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: true, structure: {
    id: 1, run_id: 1, source: "RCSB", pdb_id: "UI", chain_id: "A", is_representative: true, metadata_json: {}, created_at: "2026-01-01",
  } });
  render(page());
  const approval = await screen.findByText("승인된 대표구조: UI · 체인 A");
  const search = screen.getByRole("region", { name: "RCSB PDB 구조 후보 검색" });
  const left = search.parentElement!;
  const candidates = screen.getByRole("region", { name: "후보 구조 (0)" });
  expect(left).toContainElement(approval);
  expect(left).toContainElement(screen.getByText("구조 검색을 실행하세요."));
  expect(left.parentElement).toBe(candidates.parentElement!.parentElement);
  expect(left).not.toContainElement(candidates);
});

it("후보가 없으면 주 행동 버튼 하나만 강조해 두고 같은 동작의 버튼을 본문에 반복하지 않는다", async () => {
  const user = userEvent.setup();
  render(page());
  await screen.findByText("구조 검색을 실행하세요.");
  expect(screen.getAllByRole("button", { name: /구조 검색/ })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "구조 검색 설정·실행" })).toHaveClass("bg-primary-50");
  await user.click(screen.getByRole("button", { name: "구조 검색 설정·실행" }));
  expect(screen.getByRole("dialog", { name: "RCSB PDB 구조 검색" })).toBeInTheDocument();
  expect(api.triggerStructureSearch).not.toHaveBeenCalled();
});
