import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import App from "./App";
import { AuthContext } from "./context/authContext";
import { ToastProvider } from "./context/Toast";
import { navigate } from "./lib/navigation";
import { health, profile, project, run } from "./test/fixtures";
import type { AnalysisRun } from "./types";

vi.mock("./api");
// 화면 내용 대신 실제 주소 연동(useWorkspaceView)만 가진 작업대로 프로젝트·회차·모듈 선택을 확인한다.
vi.mock("./components/Workspace", async () => {
  const { useWorkspaceView } = await vi.importActual<typeof import("./hooks/useWorkspaceView")>("./hooks/useWorkspaceView");
  return { Workspace: ({ run: current }: { run: AnalysisRun }) => {
    const view = useWorkspaceView(current);
    return <>
      <p>선택한 분석 {current.id} / 프로젝트 {current.project_id}</p>
      <output data-testid="view">{view.tab}:{view.filter}</output>
      <button onClick={() => view.selectTab("step2")}>실험 구조로 이동</button>
    </>;
  } };
});

function mount(userId: number) {
  return render(<ToastProvider><AuthContext.Provider value={{
    user: { id: userId, username: `user-${userId}`, role: "researcher", active: true }, signOut: async () => {},
  }}><App /></AuthContext.Provider></ToastProvider>);
}
const here = () => `${window.location.pathname}${window.location.search}${window.location.hash}`;
/** 로그아웃 뒤 다시 들어오는 것처럼 선택이 없는 작업대 주소에서 시작한다. */
const enter = (path = "/work", state: unknown = null) => window.history.replaceState(state, "", path);
const back = async () => { await act(async () => { window.history.back(); await new Promise(resolve => setTimeout(resolve, 0)); }); };

beforeEach(() => {
  vi.resetAllMocks();
  enter();
  vi.mocked(api.getHealth).mockResolvedValue(health);
  vi.mocked(api.getProfiles).mockResolvedValue([profile]);
  vi.mocked(api.getProjects).mockResolvedValue([project(1), project(2)]);
  vi.mocked(api.getProjectRuns).mockImplementation(async (id) => [run(id * 10 + 1, id), run(id * 10 + 2, id)]);
});

it("동일 계정은 저장된 프로젝트와 회차를 복원하고 새 선택도 그 계정에만 저장한다", async () => {
  localStorage.setItem("kavad.projectId:7", "2");
  localStorage.setItem("kavad.runId:7", "22");
  const user = userEvent.setup();
  const current = mount(7);
  await screen.findByText("선택한 분석 22 / 프로젝트 2");
  // 선택이 없는 주소로 들어와도 보고 있는 화면의 완전한 주소로 바로잡는다.
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step1"));
  await user.selectOptions(screen.getByLabelText("분석", { exact: true }), "21");
  expect(localStorage.getItem("kavad.runId:7")).toBe("21");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/21/step1"));
  current.unmount();
  enter();
  mount(7);
  expect(await screen.findByText("선택한 분석 21 / 프로젝트 2")).toBeInTheDocument();
});

it("계정을 전환해도 다른 계정의 프로젝트·회차 선택을 가져오거나 덮어쓰지 않는다", async () => {
  localStorage.setItem("kavad.projectId:7", "2");
  localStorage.setItem("kavad.runId:7", "22");
  localStorage.setItem("kavad.projectId:8", "1");
  localStorage.setItem("kavad.runId:8", "12");
  const first = mount(7);
  await screen.findByText("선택한 분석 22 / 프로젝트 2");
  first.unmount();
  enter();
  const second = mount(8);
  await screen.findByText("선택한 분석 12 / 프로젝트 1");
  await userEvent.setup().selectOptions(screen.getByLabelText("분석", { exact: true }), "11");
  second.unmount();
  enter();
  mount(7);
  expect(await screen.findByText("선택한 분석 22 / 프로젝트 2")).toBeInTheDocument();
  expect(localStorage.getItem("kavad.projectId:8")).toBe("1");
  expect(localStorage.getItem("kavad.runId:8")).toBe("11");
});

it("계정별 기억값이 없으면 공용 legacy·다른 계정의 저장값을 이관하지 않는다", async () => {
  localStorage.setItem("kavad.projectId", "2");
  localStorage.setItem("kavad.runId", "22");
  localStorage.setItem("kavad.projectId:7", "2");
  localStorage.setItem("kavad.runId:7", "22");
  mount(8);
  expect(await screen.findByText("선택한 분석 11 / 프로젝트 1")).toBeInTheDocument();
  expect(localStorage.getItem("kavad.projectId:8")).toBe("1");
  expect(localStorage.getItem("kavad.runId:8")).toBe("11");
  expect(localStorage.getItem("kavad.projectId")).toBe("2");
  expect(localStorage.getItem("kavad.runId")).toBe("22");
});

it("저장소 조회·저장·삭제가 모두 차단되어도 기본 프로젝트와 화면 선택을 사용할 수 있다", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.mocked(api.getProjectRuns).mockImplementation(async (id) => id === 1 ? [run(11, 1), run(12, 1)] : []);
  const user = userEvent.setup();
  mount(7);
  expect(await screen.findByText("선택한 분석 11 / 프로젝트 1")).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("분석", { exact: true }), "12");
  expect(screen.getByText("선택한 분석 12 / 프로젝트 1")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "실험 구조로 이동" }));
  expect(screen.getByTestId("view")).toHaveTextContent("step2:all");
  await user.selectOptions(screen.getByLabelText("프로젝트", { exact: true }), "2");
  expect(await screen.findByText("첫 분석을 만들어주세요")).toBeInTheDocument();
  // 분석이 없는 프로젝트도 다시 열 수 있는 주소를 가진다.
  await waitFor(() => expect(here()).toBe("/projects/2"));
  expect(screen.queryByText("서버에 연결할 수 없습니다.")).not.toBeInTheDocument();
});

it("주소의 프로젝트·회차·모듈을 기억값보다 우선하고 주소와 history.state를 그대로 둔다", async () => {
  localStorage.setItem("kavad.projectId:7", "1");
  localStorage.setItem("kavad.runId:7", "11");
  localStorage.setItem("kavad.workspaceTab:7:22", "step2");
  enter("/projects/2/runs/22/step4?filter=both&keep=1#results", { marker: "preserved" });
  mount(7);
  await screen.findByText("선택한 분석 22 / 프로젝트 2");
  expect(screen.getByTestId("view")).toHaveTextContent("step4:both");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step4?filter=both&keep=1#results"));
  expect(window.history.state).toEqual({ marker: "preserved" });
  expect(localStorage.getItem("kavad.projectId:7")).toBe("2");
  expect(localStorage.getItem("kavad.runId:7")).toBe("22");
});

it("이전 형식의 링크는 같은 화면을 열고 새 주소로 바꾸며 다른 쿼리와 해시는 보존한다", async () => {
  enter("/work?project=2&run=22&tab=step4&filter=both&keep=1#results", { marker: "preserved" });
  mount(7);
  await screen.findByText("선택한 분석 22 / 프로젝트 2");
  expect(screen.getByTestId("view")).toHaveTextContent("step4:both");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step4?filter=both&keep=1#results"));
  expect(window.history.state).toEqual({ marker: "preserved" });
});

it("저장소가 차단되어도 주소에서 선택한 프로젝트와 회차로 바로 진입한다", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("저장소 차단"); });
  enter("/projects/2/runs/22");
  mount(7);
  expect(await screen.findByText("선택한 분석 22 / 프로젝트 2")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step1"));
});

it.each([
  "/work?project=2&run=999&keep=1", "/work?project=999&run=21&keep=1", "/work?project=-1&run=21&keep=1",
  "/work?project=2.0&run=21&keep=1", "/work?project=2&run=2e1&keep=1", "/work?project=2&project=1&run=21&keep=1",
  "/projects/2/runs/999/step1?keep=1", "/projects/999/runs/21/step1?keep=1", "/projects/2.0/runs/21?keep=1", "/projects/2/runs/2e1?keep=1",
])("잘못되거나 존재하지 않는 선택은 기억값으로 복구하고 주소를 바로잡는다: %s", async (path) => {
  localStorage.setItem("kavad.projectId:7", "2");
  localStorage.setItem("kavad.runId:7", "22");
  enter(path);
  mount(7);
  expect(await screen.findByText("선택한 분석 22 / 프로젝트 2")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step1?keep=1"));
});

it("주소의 회차가 다른 프로젝트 소속이면 그 프로젝트의 회차로 열고 요청한 모듈·필터는 적용하지 않는다", async () => {
  localStorage.setItem("kavad.projectId:7", "1");
  localStorage.setItem("kavad.runId:7", "12");
  enter("/projects/2/runs/11/step4?filter=both");
  mount(7);
  expect(await screen.findByText("선택한 분석 21 / 프로젝트 2")).toBeInTheDocument();
  expect(screen.getByTestId("view")).toHaveTextContent("step1:all");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/21/step1"));
});

it("직행 회차 조회가 실패해도 재시도 시 요청한 회차와 모듈을 유지한다", async () => {
  localStorage.setItem("kavad.projectId:7", "1");
  localStorage.setItem("kavad.runId:7", "11");
  enter("/projects/2/runs/22/md");
  vi.mocked(api.getProjectRuns).mockRejectedValueOnce(new Error("회차 실패")).mockResolvedValueOnce([run(21, 2), run(22, 2)]);
  mount(7);
  await screen.findByText("분석 목록 조회에 실패했습니다.");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/md"));
  await userEvent.setup().click(screen.getByRole("button", { name: "다시 시도" }));
  expect(await screen.findByText("선택한 분석 22 / 프로젝트 2")).toBeInTheDocument();
  expect(screen.getByTestId("view")).toHaveTextContent("md:all");
});

it("프로젝트·회차·모듈 이동은 이력에 남아 뒤로 가기로 이전 화면을 다시 연다", async () => {
  localStorage.setItem("kavad.projectId:7", "2");
  localStorage.setItem("kavad.runId:7", "22");
  const user = userEvent.setup();
  mount(7);
  await screen.findByText("선택한 분석 22 / 프로젝트 2");
  await user.click(screen.getByRole("button", { name: "실험 구조로 이동" }));
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step2"));
  await user.selectOptions(screen.getByLabelText("분석", { exact: true }), "21");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/21/step1"));
  await user.selectOptions(screen.getByLabelText("프로젝트", { exact: true }), "1");
  expect(await screen.findByText("선택한 분석 11 / 프로젝트 1")).toBeInTheDocument();
  await waitFor(() => expect(here()).toBe("/projects/1/runs/11/step1"));

  await back();
  expect(await screen.findByText("선택한 분석 21 / 프로젝트 2")).toBeInTheDocument();
  await back();
  expect(await screen.findByText("선택한 분석 22 / 프로젝트 2")).toBeInTheDocument();
  expect(screen.getByTestId("view")).toHaveTextContent("step2:all");
  await back();
  expect(screen.getByTestId("view")).toHaveTextContent("step1:all");
  await waitFor(() => expect(here()).toBe("/projects/2/runs/22/step1"));
});

it("작업대를 떠나는 이동은 주소를 작업대로 되돌리지 않는다", async () => {
  mount(7);
  await screen.findByText("선택한 분석 11 / 프로젝트 1");
  await waitFor(() => expect(here()).toBe("/projects/1/runs/11/step1"));
  act(() => navigate("/admin"));
  await waitFor(() => expect(here()).toBe("/admin"));
});
