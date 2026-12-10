import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import type { DashboardResult, ResultsDashboard as DashboardData } from "../types";
import { profile } from "../test/fixtures";
import { ResultsDashboard } from "./ResultsDashboard";

vi.mock("../api");
const base: DashboardResult = {
  project_id: 4, project_name: "공개 데이터 검토", owner_name: "연구자", profile_id: profile.id,
  profile_name: profile.name, profile_code: profile.code, profile_version: "0.1", target_protein: "표시 대상",
  run_id: 12, latest_run_id: 13, run_label: "등록 결과", updated_at: "2026-10-30T00:00:00+00:00",
  state: "both", structure: { id: 3, tab: "step3" }, bcell_registered: true, tcell_registered: true,
  bcell_count: 2, tcell_count: 1, both_count: 1, placeholder_count: 0, sources: ["sample"],
  active_runs: [{ run_id: 13, jobs: 1 }],
};
function response(items = [base], extra: Partial<DashboardData> = {}): DashboardData {
  return { items, total: items.length, offset: 0, limit: 10,
    counts: { with_results: items.length, both_registered: 1, without_results: 0 }, ...extra };
}
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.getResultsDashboard).mockResolvedValue(response()); });
const mount = () => render(<ResultsDashboard profiles={[profile]} onCreate={vi.fn()} />);

it("한 번의 목록 조회로 출처·결과 회차를 표시하고 결과·구조·동시 잔기에 각각 직행한다", async () => {
  mount();
  await screen.findByRole("rowheader", { name: /공개 데이터 검토/ });
  expect(api.getResultsDashboard).toHaveBeenCalledOnce();
  expect(api.getProjectRuns).not.toHaveBeenCalled();
  expect(api.getRunSummary).not.toHaveBeenCalled();
  expect(screen.getByText("샘플")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "공개 데이터 검토 결과 보기" })).toHaveAttribute("href", "/projects/4/runs/12/step4");
  expect(screen.getByRole("link", { name: "공개 데이터 검토 구조 보기" })).toHaveAttribute("href", "/projects/4/runs/12/step3");
  const both = screen.getByRole("link", { name: "공개 데이터 검토 B·T 동시 해당 잔기 1개 보기" });
  expect(both).toHaveAttribute("href", "/projects/4/runs/12/step4?filter=both");
  expect(screen.getByRole("link", { name: "분석 #13 · 진행·대기 1건" })).toHaveAttribute("href", "/projects/4/runs/13/step1");
  await userEvent.setup().click(both);
  expect(window.location.pathname + window.location.search).toBe("/projects/4/runs/12/step4?filter=both");
});

it("실제 0개와 미등록·자리표시자를 구분하며 미등록 동시 결과에는 링크를 만들지 않는다", async () => {
  vi.mocked(api.getResultsDashboard).mockResolvedValue(response([
    { ...base, state: "partial", bcell_count: 0, tcell_registered: false, tcell_count: null, both_count: null, sources: ["external"] },
    { ...base, project_id: 5, project_name: "자리표시자", tcell_count: null, both_count: null, placeholder_count: 1, sources: ["placeholder"] },
  ]));
  mount();
  const row = (await screen.findByRole("rowheader", { name: /공개 데이터 검토/ })).closest("tr")!;
  expect(within(row).getByRole("cell", { name: "0" })).toBeInTheDocument();
  expect(within(row).getAllByRole("cell", { name: "미등록" })).toHaveLength(2);
  expect(within(row).queryByRole("link", { name: /동시 해당/ })).not.toBeInTheDocument();
  expect(screen.getByText("자리표시자 포함")).toBeInTheDocument();
  expect(screen.getAllByRole("cell", { name: "확인 필요" })).toHaveLength(2);
});

it("검색은 제출 시 적용하고 프로파일·등록 상태·페이지를 서버에 전달한다", async () => {
  vi.mocked(api.getResultsDashboard).mockImplementation(async params => response([base], { total: 11, offset: params?.offset ?? 0 }));
  const user = userEvent.setup();
  mount();
  await screen.findByText("1 / 2페이지");
  await user.click(screen.getByRole("button", { name: "다음" }));
  await screen.findByText("2 / 2페이지");
  await user.type(screen.getByLabelText("프로젝트 검색"), "  검토  ");
  expect(api.getResultsDashboard).toHaveBeenCalledTimes(2);
  await user.click(screen.getByRole("button", { name: "검색" }));
  await waitFor(() => expect(api.getResultsDashboard).toHaveBeenLastCalledWith(expect.objectContaining({ q: "검토", offset: 0 })));
  await user.selectOptions(screen.getByLabelText("프로파일", { exact: true }), String(profile.id));
  await user.selectOptions(screen.getByLabelText("결과 등록 상태"), "both");
  await waitFor(() => expect(api.getResultsDashboard).toHaveBeenLastCalledWith(expect.objectContaining({ q: "검토", profile_id: profile.id, state: "both", offset: 0 })));
  await user.click(screen.getByRole("button", { name: "초기화" }));
  await waitFor(() => expect(api.getResultsDashboard).toHaveBeenLastCalledWith(expect.objectContaining({ q: "", profile_id: undefined, state: "all", offset: 0 })));
});

it("조회 실패를 빈 결과로 오인하지 않고 재시도하며 갱신 실패에는 마지막 값을 표시한다", async () => {
  vi.mocked(api.getResultsDashboard).mockRejectedValueOnce(new Error("연결 실패"));
  const user = userEvent.setup();
  mount();
  await screen.findByText("분석 결과 조회에 실패했습니다.");
  expect(screen.queryByText(/등록된 프로젝트가 없습니다/)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "다시 시도" }));
  await screen.findByRole("rowheader", { name: /공개 데이터 검토/ });
  vi.mocked(api.getResultsDashboard).mockRejectedValueOnce(new Error("갱신 실패"));
  await user.click(screen.getByRole("button", { name: "결과 새로고침" }));
  await screen.findByText("표시된 정보는 마지막으로 불러온 내용입니다.");
  expect(screen.getByRole("rowheader", { name: /공개 데이터 검토/ })).toBeInTheDocument();
});

it("결과가 없는 프로젝트는 작업 시작으로 연결하고 빈 목록에는 안내를 표시한다", async () => {
  vi.mocked(api.getResultsDashboard).mockResolvedValueOnce(response([{ ...base, run_id: null, latest_run_id: null,
    state: "none", structure: null, bcell_registered: false, tcell_registered: false, bcell_count: null, tcell_count: null,
    both_count: null, sources: [], active_runs: [], updated_at: null }]));
  const view = mount();
  expect(await screen.findByRole("link", { name: "공개 데이터 검토 작업 시작" })).toHaveAttribute("href", "/projects/4");
  expect(screen.queryByRole("link", { name: /결과 보기/ })).not.toBeInTheDocument();
  view.unmount();
  vi.mocked(api.getResultsDashboard).mockResolvedValue(response([]));
  mount();
  expect(await screen.findByText(/등록된 프로젝트가 없습니다/)).toBeInTheDocument();
});

it("목록 응답의 MD 요약·합성 출처를 표시하고 해당 회차의 MD 탭에 연결한다", async () => {
  vi.mocked(api.getResultsDashboard).mockResolvedValue(response([{ ...base, md: {
    job_id: "MD-UI", status: "SUCCEEDED", mean_rmsd_angstrom: 0, mean_rmsf_angstrom: 0.5, duration_ns: 1,
    is_mock: true, is_placeholder: true,
  } }]));
  mount();
  const link = await screen.findByRole("link", { name: "공개 데이터 검토 MD 결과 보기" });
  expect(link).toHaveTextContent("MD RMSD 0.00 Å · 자리표시자");
  expect(link).toHaveAttribute("href", "/projects/4/runs/12/md");
  expect(screen.getByText("1 ns · 평균 RMSF 0.50 Å")).toBeInTheDocument();
  expect(api.getRunSummary).not.toHaveBeenCalled();
  await userEvent.setup().click(link);
  expect(window.location.pathname + window.location.search).toBe("/projects/4/runs/12/md");
});
