import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { deferred, project, run, summary } from "../test/fixtures";
import type { AnalysisRun } from "../types";
import { PortalWorkList } from "./PortalWorkList";

vi.mock("../api");
const onOpen = vi.fn();
const onCreate = vi.fn();
function page() { return <PortalWorkList onOpen={onOpen} onCreate={onCreate} />; }
const row = (id: number) => screen.getByRole("row", { name: `프로젝트 ${id} 작업` });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getProjects).mockResolvedValue([project(1)]);
  vi.mocked(api.getProjectRuns).mockImplementation(async (id) => [run(id * 10 + 1, id), run(id * 10 + 2, id)]);
  vi.mocked(api.getRunSummary).mockImplementation(async (id) => summary(id));
});

it("공동 프로젝트의 소유자·최신 회차·실제 건수를 표시하고 작업대로 바로 연다", async () => {
  vi.mocked(api.getProjects).mockResolvedValue([{ ...project(1), owner_name: "다른 연구자" }]);
  vi.mocked(api.getRunSummary).mockResolvedValue({ ...summary(12), status: "STEP2_COMPLETED", jobs: { RUNNING: 2, CANCEL_REQUESTED: 1, QUEUED: 1, FAILED: 4 } });
  render(page());
  await screen.findByLabelText("진행 3 / 대기 1 / 실패 4");
  const current = within(row(1));
  expect(current.getByText("다른 연구자")).toBeInTheDocument();
  expect(current.getByText("화면 확인")).toBeInTheDocument();
  expect(current.getByText("#12")).toBeInTheDocument();
  expect(current.getByText("실험 구조 준비됨")).toBeInTheDocument();
  expect(api.getRunSummary).toHaveBeenCalledExactlyOnceWith(12);
  await userEvent.setup().click(current.getByRole("button", { name: "프로젝트 1 작업 열기" }));
  expect(onOpen).toHaveBeenCalledWith(1, 12);
});

it("현재 페이지 최대 6개만 세부 조회하고 검색하면 페이지를 처음으로 돌린다", async () => {
  vi.mocked(api.getProjects).mockResolvedValue(Array.from({ length: 13 }, (_, index) => project(index + 1)));
  const user = userEvent.setup();
  render(page());
  await waitFor(() => expect(api.getRunSummary).toHaveBeenCalledTimes(6));
  expect(api.getProjectRuns).toHaveBeenCalledTimes(6);
  expect(api.getProjectRuns).not.toHaveBeenCalledWith(7);
  expect(screen.getByText("13개 · 1 / 3페이지")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "다음" }));
  await waitFor(() => expect(api.getRunSummary).toHaveBeenCalledTimes(12));
  expect(api.getProjectRuns).toHaveBeenCalledTimes(12);
  expect(api.getProjectRuns).not.toHaveBeenCalledWith(13);
  expect(screen.getByText("13개 · 2 / 3페이지")).toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox", { name: "작업 목록 검색" }), { target: { value: "프로젝트 13" } });
  await waitFor(() => expect(api.getRunSummary).toHaveBeenCalledWith(132));
  expect(api.getProjectRuns).toHaveBeenCalledTimes(13);
  expect(screen.getByText("1개 · 1 / 1페이지")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "다음" })).toBeDisabled();
  expect(screen.getAllByRole("row")).toHaveLength(2);
});

it("행별 회차 로딩·실패는 0건으로 표시하지 않고 재시도 후 빈 회차를 연다", async () => {
  const pending = deferred<AnalysisRun[]>();
  vi.mocked(api.getProjectRuns).mockReturnValueOnce(pending.promise).mockResolvedValueOnce([]);
  const user = userEvent.setup();
  render(page());
  await screen.findByRole("row", { name: "프로젝트 1 작업" });
  expect(within(row(1)).getByLabelText("작업 건수 미확인")).toHaveTextContent("— / — / —");
  expect(within(row(1)).getByRole("button", { name: "프로젝트 1 작업 열기" })).toBeDisabled();
  await waitFor(() => expect(api.getProjectRuns).toHaveBeenCalledWith(1));
  await act(async () => pending.reject(new Error("회차 연결 실패")));
  expect(within(row(1)).getByText("회차 조회 실패")).toBeInTheDocument();
  expect(within(row(1)).getByLabelText("작업 건수 미확인")).toBeInTheDocument();
  await user.click(within(row(1)).getByRole("button", { name: "프로젝트 1 회차 다시 시도" }));
  await screen.findByText("회차 없음");
  await user.click(within(row(1)).getByRole("button", { name: "프로젝트 1 작업 열기" }));
  expect(onOpen).toHaveBeenCalledWith(1, null);
  expect(api.getRunSummary).not.toHaveBeenCalled();
});

it("요약 조회 실패는 미확인으로 표시하고 해당 회차 열기와 개별 재시도를 제공한다", async () => {
  vi.mocked(api.getRunSummary).mockRejectedValueOnce(new Error("요약 실패")).mockResolvedValueOnce(summary(12));
  const user = userEvent.setup();
  render(page());
  await screen.findByText("상태 조회 실패");
  expect(within(row(1)).getByLabelText("작업 건수 미확인")).toHaveTextContent("— / — / —");
  expect(within(row(1)).getByRole("button", { name: "프로젝트 1 작업 열기" })).toBeEnabled();
  await user.click(within(row(1)).getByRole("button", { name: "프로젝트 1 상태 다시 시도" }));
  await screen.findByLabelText("진행 0 / 대기 0 / 실패 0");
});

it("프로젝트 목록 실패를 빈 결과로 표시하지 않고 공통 재시도로 복구한다", async () => {
  vi.mocked(api.getProjects).mockRejectedValueOnce(new Error("목록 실패")).mockResolvedValueOnce([project(1)]);
  render(page());
  await screen.findByText("작업 목록 조회에 실패했습니다.");
  expect(screen.queryByText("등록된 프로젝트가 없습니다.")).not.toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: "다시 시도" }));
  expect(await screen.findByRole("row", { name: "프로젝트 1 작업" })).toBeInTheDocument();
});

it("성공한 빈 목록에서는 생성 CTA를 제공하고 검색 결과 없음과 구분한다", async () => {
  vi.mocked(api.getProjects).mockResolvedValue([]);
  const empty = render(page());
  await screen.findByText("등록된 프로젝트가 없습니다.");
  await userEvent.setup().click(screen.getByRole("button", { name: "첫 프로젝트 만들기" }));
  expect(onCreate).toHaveBeenCalledOnce();
  expect(api.getProjectRuns).not.toHaveBeenCalled();
  empty.unmount();
  vi.mocked(api.getProjects).mockResolvedValue([project(1)]);
  render(page());
  await screen.findByRole("row", { name: "프로젝트 1 작업" });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "검색 없는 값" } });
  expect(screen.getByText("검색 결과가 없습니다.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "첫 프로젝트 만들기" })).not.toBeInTheDocument();
});
