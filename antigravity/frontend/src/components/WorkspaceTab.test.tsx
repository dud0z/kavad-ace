import type { ReactNode } from "react";
import { act, cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthContext } from "../context/authContext";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { run, summary } from "../test/fixtures";
import { Workspace } from "./Workspace";

vi.mock("../context/RunWorkspace", () => ({ RunWorkspaceProvider: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock("./JobPanel", () => ({
  JOB_PANEL_DOCK_QUERY: "(min-width: 96rem)", JOB_PANEL_ID: "job-panel",
  JobPanel: ({ open, docked, selectedId, onSelect, onClose, onOpenModule }: { open: boolean; docked: boolean; selectedId: string | null;
    onSelect: (id: string | null) => void; onClose: () => void; onOpenModule: (target: { tab: "step1"; sub: string }) => void }) => open
    ? <aside aria-label="작업 패널">{docked ? "고정" : "대화상자"} · 선택 {selectedId ?? "없음"}
      <button onClick={() => onSelect("J-2")}>다른 작업 선택</button>
      <button onClick={() => onOpenModule({ tab: "step1", sub: "align" })}>정렬 화면으로 이동</button>
      <button onClick={onClose}>패널 닫기</button></aside> : null,
}));
vi.mock("./step1/Step1SequenceView", () => ({ Step1SequenceView: ({ sub, onSubChange }: { sub?: string | null; onSubChange?: (sub: string) => void }) =>
  <div><p>서열 패널</p><p>하위 화면 {sub ?? "기본"}</p><button onClick={() => onSubChange?.("host")}>숙주 정규화 열기</button></div> }));
vi.mock("./step2/Step2StructureView", () => ({ Step2StructureView: () => <p>구조 패널</p> }));
vi.mock("./step3/Step3PredictView", () => ({ Step3PredictView: () => <p>저장 결과 패널</p> }));
vi.mock("./step3/MdSimulationPanel", () => ({ MdSimulationPanel: () => <p>독립 MD 패널</p> }));
vi.mock("./step4/Step4EpitopeView", () => ({ Step4EpitopeView: ({ initialFilter, onFilterChange }: { initialFilter: string; onFilterChange: (filter: "bcell") => void }) =>
  <div>상세 필터 {initialFilter}<button onClick={() => onFilterChange("bcell")}>B 필터 변경</button></div> }));
vi.mock("./ArtifactsView", () => ({ ArtifactsView: () => null }));

function page(userId: number | null = 7, runId = 3) {
  const currentRun = run(runId);
  return <AuthContext.Provider value={userId === null ? null : {
    user: { id: userId, username: "test-user", role: "researcher", active: true }, signOut: async () => {},
  }}><RunWorkspaceContext.Provider value={{
    run: currentRun, summary: { ...summary(), run_id: runId }, jobs: [], dataVersion: "tab", refresh: async () => {}, error: null, loading: false,
  }}><Workspace run={currentRun} onNewRun={() => {}} /></RunWorkspaceContext.Provider></AuthContext.Provider>;
}
const here = () => `${window.location.pathname}${window.location.search}`;
const sidebar = () => within(screen.getByRole("complementary", { name: "분석 사이드패널" }));
const wide = (matches: boolean) => vi.stubGlobal("matchMedia", (query: string) => ({ matches, media: query, addEventListener() {}, removeEventListener() {} }));
beforeEach(() => { localStorage.clear(); window.history.replaceState(null, "", "/work"); });
afterEach(() => vi.restoreAllMocks());

it("6개 모듈을 표시하고 MD를 독립 화면으로 복원한다", async () => {
  localStorage.setItem("kavad.workspaceTab:7:3", "md");
  render(page());
  expect(await screen.findByText("독립 MD 패널")).toBeInTheDocument();
  expect(screen.getAllByRole("tab")).toHaveLength(6);
  expect(screen.getByRole("tab", { name: /분자동역학/ })).toHaveAttribute("aria-selected", "true");
  // 마지막으로 본 모듈로 열고 주소도 그 화면의 완전한 형태로 맞춘다.
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/md"));
  await userEvent.setup().click(sidebar().getByRole("button", { name: "분석 현황" }));
  expect(screen.getByRole("complementary", { name: "분자동역학(MD) 사용 안내" })).toHaveTextContent("내보낸 패키지의 ID");
});

it("사용자·회차별 저장 탭을 복원하고 탭 변경 후 재진입해도 선택을 유지한다", async () => {
  const user = userEvent.setup();
  localStorage.setItem("kavad.workspaceTab:7:3", "step3");
  const view = render(page());
  expect(screen.getByRole("tab", { name: /구조 예측/ })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByText("저장 결과 패널")).toBeInTheDocument();
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  expect(localStorage.getItem("kavad.workspaceTab:7:3")).toBe("step2");
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step2"));
  view.unmount();
  window.history.replaceState(null, "", "/work");
  render(page());
  expect(screen.getByRole("tab", { name: /실험 구조/ })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByText("구조 패널")).toBeInTheDocument();
});

it.each(["unexpected", "__proto__", ""])("잘못 저장된 탭 %s는 기본 단계로 복구한다", async (stored) => {
  localStorage.setItem("kavad.workspaceTab:7:3", stored);
  render(page());
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByText("서열 패널")).toBeInTheDocument();
});

it("다른 사용자나 회차의 선택을 가져오지 않고 비로그인 테스트 컨텍스트도 처리한다", () => {
  localStorage.setItem("kavad.workspaceTab:7:3", "step3");
  const otherUser = render(page(8, 3));
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
  otherUser.unmount();
  window.history.replaceState(null, "", "/work");
  const otherRun = render(page(7, 4));
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
  otherRun.unmount();
  window.history.replaceState(null, "", "/work");
  localStorage.setItem("kavad.workspaceTab:guest:3", "step2");
  render(page(null));
  expect(screen.getByRole("tab", { name: /실험 구조/ })).toHaveAttribute("aria-selected", "true");
});

it("저장소가 차단되면 기본 단계로 열고 현재 화면의 탭 선택은 계속 사용할 수 있다", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  const user = userEvent.setup();
  render(page());
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  expect(screen.getByRole("tab", { name: /실험 구조/ })).toHaveAttribute("aria-selected", "true");
});

it("세로 사이드패널에서 상하 화살표·Home·End로 패널과 선택을 함께 이동한다", async () => {
  const user = userEvent.setup();
  render(page());
  expect(screen.getByRole("tablist", { name: "분석 모듈" })).toHaveAttribute("aria-orientation", "vertical");
  await user.click(screen.getByRole("tab", { name: /서열 · 정렬/ }));
  const entries = window.history.length;
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("tab", { name: /실험 구조/ })).toHaveFocus();
  expect(await screen.findByText("구조 패널")).toBeInTheDocument();
  await user.keyboard("{ArrowUp}");
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveFocus();
  await user.keyboard("{End}");
  expect(screen.getByRole("tab", { name: "산출물 · 이력" })).toHaveAttribute("aria-selected", "true");
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/artifacts"));
  await user.keyboard("{Home}");
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveFocus();
  expect(screen.getByText("서열 패널")).toBeInTheDocument();
  // 방향키로 훑은 모듈은 이력에 쌓지 않아 뒤로 가기가 한 칸씩 되돌아가지 않는다.
  expect(window.history.length).toBe(entries);
});

it("모듈을 누르면 이력에 남고 뒤로 가기로 이전 모듈을 다시 연다", async () => {
  const user = userEvent.setup();
  render(page());
  const entries = window.history.length;
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  expect(await screen.findByText("구조 패널")).toBeInTheDocument();
  expect(window.history.length).toBe(entries + 1);
  await act(async () => { window.history.back(); await new Promise(resolve => setTimeout(resolve, 0)); });
  expect(await screen.findByText("서열 패널")).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
});

it("모듈 안의 하위 화면도 주소에 싣고 모듈을 옮기면 비운다", async () => {
  window.history.replaceState(null, "", "/projects/3/runs/3/step1/align");
  const user = userEvent.setup();
  render(page());
  expect(await screen.findByText("하위 화면 align")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "숙주 정규화 열기" }));
  expect(screen.getByText("하위 화면 host")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step1/host"));
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step2"));
  await user.click(screen.getByRole("tab", { name: /서열 · 정렬/ }));
  expect(screen.getByText("하위 화면 기본")).toBeInTheDocument();
});

it("모듈 검색은 키보드 탐색 중 유지하고 선택·Escape로 닫아 초점을 돌려준다", async () => {
  const user = userEvent.setup();
  render(page());
  const toggle = screen.getByRole("button", { name: "전체 모듈" });
  // 넓은 화면의 사이드 메뉴에는 모듈이 모두 보이므로 같은 버튼을 두지 않는다.
  expect(sidebar().queryByRole("button", { name: "전체 모듈" })).not.toBeInTheDocument();
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("searchbox", { name: "모듈 검색" })).toHaveFocus();
  await user.keyboard("{ArrowDown}{ArrowDown}");
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: "실험 구조 열기" })).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(toggle).toHaveFocus();
  expect(await screen.findByText("구조 패널")).toBeInTheDocument();
  await user.click(toggle);
  fireEvent(screen.getByRole("dialog", { name: "전체 모듈" }), new Event("cancel", { cancelable: true }));
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(toggle).toHaveFocus();
});

it("텍스트 메뉴에서 이름을 읽고 별도 대화상자로 현황을 조회한 뒤 현재 모듈로 돌아온다", async () => {
  const user = userEvent.setup();
  render(page());
  const status = sidebar().getByRole("button", { name: "분석 현황" });
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("title", expect.stringContaining("서열 · 정렬"));
  expect(sidebar().getByRole("button", { name: /작업 목록 · 진행·대기/ })).toHaveAttribute("aria-haspopup", "dialog");
  expect(screen.queryByRole("region", { name: "현재 작업 현황" })).not.toBeInTheDocument();
  for (const label of ["서열·정렬", "실험구조", "구조예측", "에피토프", "산출물"]) {
    expect(sidebar().getByText(label, { exact: true })).toBeVisible();
  }
  expect(sidebar().getByRole("tab", { name: /^분자동역학/ })).toHaveTextContent("분자동역학(MD)");
  await user.click(status);
  expect(screen.getByRole("region", { name: "현재 작업 현황" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "닫기" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(status).toHaveFocus();
  expect(screen.getByRole("tab", { name: /서열 · 정렬/ })).toHaveAttribute("aria-selected", "true");
});

it("주소의 모듈이 저장 탭보다 우선하며 상세에서 바꾼 필터는 탭 왕복 후에도 유지된다", async () => {
  localStorage.setItem("kavad.workspaceTab:7:3", "step2");
  window.history.replaceState(null, "", "/projects/3/runs/3/step4?filter=both");
  render(page());
  expect(await screen.findByText("상세 필터 both")).toBeInTheDocument();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "B 필터 변경" }));
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step4?filter=bcell"));
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step2"));
  await user.click(screen.getByRole("tab", { name: /에피토프 · 통합/ }));
  expect(screen.getByText("상세 필터 bcell")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step4?filter=bcell"));
});

it("좁은 화면의 작업 목록은 대화상자로 열고 선택한 작업을 주소에 실으며 닫으면 비운다", async () => {
  const user = userEvent.setup();
  render(page());
  expect(screen.queryByRole("complementary", { name: "작업 패널" })).not.toBeInTheDocument();
  await user.click(sidebar().getByRole("button", { name: /작업 목록 · 진행·대기/ }));
  const panel = screen.getByRole("complementary", { name: "작업 패널" });
  expect(panel).toHaveTextContent("대화상자 · 선택 없음");
  await user.click(within(panel).getByRole("button", { name: "다른 작업 선택" }));
  expect(panel).toHaveTextContent("선택 J-2");
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step1?job=J-2"));
  await user.click(within(panel).getByRole("button", { name: "패널 닫기" }));
  expect(screen.queryByRole("complementary", { name: "작업 패널" })).not.toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step1"));
  // 대화상자로 열었던 것은 고정 상태로 기억하지 않는다.
  expect(localStorage.getItem("kavad.jobPanel:7")).toBeNull();
});

it("작업을 가리키는 링크로 들어오면 그 작업을 연 채로 시작하고 패널에서 해당 모듈 화면으로 이동한다", async () => {
  window.history.replaceState(null, "", "/projects/3/runs/3?job=J-9");
  const user = userEvent.setup();
  render(page());
  const panel = screen.getByRole("complementary", { name: "작업 패널" });
  expect(panel).toHaveTextContent("선택 J-9");
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step1?job=J-9"));
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  // 모듈을 옮겨도 보고 있던 작업은 그대로 둔다.
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step2?job=J-9"));
  await user.click(within(panel).getByRole("button", { name: "정렬 화면으로 이동" }));
  expect(await screen.findByText("하위 화면 align")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/3/runs/3/step1/align?job=J-9"));
});

it("넓은 화면에서는 작업 패널을 본문 옆에 고정하고 열림 상태를 계정별로 기억한다", async () => {
  wide(true);
  const user = userEvent.setup();
  const view = render(page());
  const toggle = sidebar().getByRole("button", { name: /작업 목록 · 진행·대기/ });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(toggle).toHaveAttribute("aria-controls", "job-panel");
  expect(toggle).not.toHaveAttribute("aria-haspopup");
  await user.click(toggle);
  expect(screen.getByRole("complementary", { name: "작업 패널" })).toHaveTextContent("고정 · 선택 없음");
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(localStorage.getItem("kavad.jobPanel:7")).toBe("1");
  // 모듈을 옮겨도 패널은 열린 채로 남아 본문을 가리지 않고 진행 상황을 계속 보여 준다.
  await user.click(screen.getByRole("tab", { name: /실험 구조/ }));
  expect(screen.getByRole("complementary", { name: "작업 패널" })).toBeInTheDocument();
  view.unmount();
  window.history.replaceState(null, "", "/work");
  render(page());
  expect(screen.getByRole("complementary", { name: "작업 패널" })).toBeInTheDocument();
  // 같은 버튼으로 닫으면 본문이 전체 폭을 다시 쓰고, 그 선택도 기억한다.
  await user.click(sidebar().getByRole("button", { name: /작업 목록 · 진행·대기/ }));
  expect(screen.queryByRole("complementary", { name: "작업 패널" })).not.toBeInTheDocument();
  expect(localStorage.getItem("kavad.jobPanel:7")).toBe("0");
  // 다른 계정의 고정 상태는 가져오지 않는다.
  localStorage.setItem("kavad.jobPanel:7", "1");
  cleanup();
  window.history.replaceState(null, "", "/work");
  render(page(8));
  expect(screen.queryByRole("complementary", { name: "작업 패널" })).not.toBeInTheDocument();
});
