import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import App from "./App";
import { ToastProvider } from "./context/Toast";
import { deferred, health, profile, project, run } from "./test/fixtures";
import type { AnalysisRun } from "./types";
import { reportApiConnection } from "./lib/apiConnection";

vi.mock("./api");
vi.mock("./components/Workspace", () => ({
  Workspace: ({ run: current }: { run: AnalysisRun }) => <p>선택한 분석 {current.id} / 프로젝트 {current.project_id}</p>,
}));

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getHealth).mockResolvedValue(health);
  vi.mocked(api.getProfiles).mockResolvedValue([profile]);
  vi.mocked(api.getProjects).mockResolvedValue([project(1), project(2)]);
});
function mount() { render(<ToastProvider><App /></ToastProvider>); return userEvent.setup(); }

describe("프로젝트와 분석 선택", () => {
  it("최초 연결 이후 발생한 요청 오류와 복구를 헤더에 반영한다", async () => {
    vi.mocked(api.getProjectRuns).mockResolvedValue([run(1)]);
    mount();
    await screen.findByText("선택한 분석 1 / 프로젝트 1");
    act(() => reportApiConnection({ state: "error", message: "일시 장애" }));
    expect(screen.getByRole("group", { name: "시스템 상태" })).toHaveTextContent("응답 오류");
    expect(screen.getByRole("button", { name: "새 분석" })).toBeDisabled();
    expect(screen.getByText("선택한 분석 1 / 프로젝트 1")).toBeInTheDocument();
    act(() => reportApiConnection({ state: "online" }));
    expect(screen.getByRole("group", { name: "시스템 상태" })).toHaveTextContent("연결됨");
    expect(screen.getByRole("button", { name: "새 분석" })).toBeEnabled();
  });
  it("다른 프로젝트의 응답이 늦게 도착해도 선택한 분석을 덮어쓰지 않는다", async () => {
    const first = deferred<AnalysisRun[]>();
    vi.mocked(api.getProjectRuns).mockImplementation((id) => id === 1 ? first.promise : Promise.resolve([run(2)]));
    const user = mount();
    await waitFor(() => expect(api.getProjectRuns).toHaveBeenCalledWith(1));
    await user.selectOptions(screen.getByLabelText("프로젝트", { exact: true }), "2");
    expect(await screen.findByText("선택한 분석 2 / 프로젝트 2")).toBeInTheDocument();
    await act(async () => { first.resolve([run(1)]); });
    expect(screen.getByText("선택한 분석 2 / 프로젝트 2")).toBeInTheDocument();
    expect(localStorage.getItem("kavad.runId:guest")).toBe("2");
  });

  it("프로젝트 전환 중에는 이전 분석 화면을 숨긴다", async () => {
    const second = deferred<AnalysisRun[]>();
    vi.mocked(api.getProjectRuns).mockImplementation((id) => id === 1 ? Promise.resolve([run(1)]) : second.promise);
    const user = mount();
    await screen.findByText("선택한 분석 1 / 프로젝트 1");
    await user.selectOptions(screen.getByLabelText("프로젝트", { exact: true }), "2");
    expect(screen.queryByText("선택한 분석 1 / 프로젝트 1")).not.toBeInTheDocument();
    expect(screen.getByText("분석 목록 불러오는 중…")).toBeInTheDocument();
    await act(async () => { second.resolve([run(2)]); });
    expect(screen.getByText("선택한 분석 2 / 프로젝트 2")).toBeInTheDocument();
  });

  it("분석 목록 조회 실패를 빈 회차로 표시하지 않고 재시도로 복구한다", async () => {
    vi.mocked(api.getProjectRuns).mockRejectedValueOnce(new Error("연결 실패")).mockResolvedValueOnce([run(1)]);
    const user = mount();
    await screen.findByText("분석 목록 조회에 실패했습니다.");
    expect(screen.queryByText("첫 분석을 만들어주세요")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(await screen.findByText("선택한 분석 1 / 프로젝트 1")).toBeInTheDocument();
  });
});
