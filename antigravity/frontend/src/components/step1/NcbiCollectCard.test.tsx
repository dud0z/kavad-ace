import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { deferred, run, summary } from "../../test/fixtures";
import type { AnalysisRun, NcbiQueryPreview } from "../../types";
import { NcbiCollectCard } from "./NcbiCollectCard";

vi.mock("../../api");
function page(current: AnalysisRun = { ...run(1), profile_snapshot_json: { code: "DEMO", collection_rules: { organism: "Gallus gallus" } } }, updateParameters = vi.fn()) {
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: current, summary: summary(), jobs: [], dataVersion: "v1", refresh: async () => {}, updateParameters, error: null, loading: false,
  }}><NcbiCollectCard /></RunWorkspaceContext.Provider></ToastProvider>;
}
beforeEach(() => { vi.resetAllMocks(); vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("수집 조건 확인", () => {
  it("자유 설정의 빈 조건은 안내만 표시하고 미리보기 요청을 보내지 않는다", async () => {
    render(page({ ...run(1), profile_snapshot_json: { code: "CUSTOM", is_custom: true } }));
    expect(screen.getByText("수집할 생물종, 단백질/유전자명 또는 검색식을 입력하면 예상 건수를 미리 확인합니다.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "프로파일 기본 조건으로 초기화" })).not.toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(api.previewNcbiQuery).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeDisabled();
  });

  it("구조화 조건을 600ms 후 미리보고 동일 조건으로 수집하며 자리표시자를 구분한다", async () => {
    vi.mocked(api.previewNcbiQuery).mockResolvedValue({ query: "공개 테스트 검색식", mode: "mock", estimated_count: 3, is_placeholder: true });
    vi.mocked(api.triggerNcbiCollection).mockResolvedValue({ job_id: "J-UI", status: "QUEUED", run_id: 1, job_type: "NCBI_COLLECT" });
    const remember = vi.fn();
    render(page(run(1), remember));
    fireEvent.change(screen.getByLabelText("생물종 / 유기체 (Organism)"), { target: { value: "Gallus gallus" } });
    fireEvent.change(screen.getByLabelText("유전자명 (Gene)"), { target: { value: "SCAP" } });
    fireEvent.change(screen.getByLabelText("최소 길이 (aa)"), { target: { value: "250" } });
    fireEvent.change(screen.getByLabelText("최대 길이 (aa)"), { target: { value: "320" } });
    fireEvent.change(screen.getByLabelText("추가 키워드 (선택)"), { target: { value: "public, benchmark" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(599); });
    expect(api.previewNcbiQuery).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(api.previewNcbiQuery).toHaveBeenCalledExactlyOnceWith(1, expect.objectContaining({ organism: "Gallus gallus", gene: "SCAP", length_min: 250, length_max: 320, extra_terms: ["public", "benchmark"] }));
    expect(screen.getByText(/입력 조건과 무관한 공개 테스트 데이터/)).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })); });
    expect(api.triggerNcbiCollection).toHaveBeenCalledExactlyOnceWith(1, { ...vi.mocked(api.previewNcbiQuery).mock.calls[0][1], max_results: 50 });
    expect(remember).toHaveBeenCalledWith({ custom_collection_rules: expect.objectContaining({ organism: "Gallus gallus", gene: "SCAP" }) });
  });

  it("저장한 조건을 우선 사용하고 프로파일 초기화와 고급 검색식을 지원한다", async () => {
    vi.mocked(api.previewNcbiQuery).mockResolvedValue({ query: "직접 검색식", mode: "mock", estimated_count: 3 });
    const current = { ...run(1), profile_snapshot_json: { code: "DEMO", collection_rules: { organism: "Gallus gallus", length_range: [250, 320] } }, parameters_json: { custom_collection_rules: { query: "ubiquitin[Protein Name]" } } };
    render(page(current));
    expect(screen.getByLabelText("Entrez 검색식 직접 입력")).toHaveValue("ubiquitin[Protein Name]");
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(api.previewNcbiQuery).toHaveBeenLastCalledWith(1, expect.objectContaining({ query_override: "ubiquitin[Protein Name]" }));
    fireEvent.click(screen.getByRole("button", { name: "프로파일 기본 조건으로 초기화" }));
    expect(screen.queryByLabelText("Entrez 검색식 직접 입력")).not.toBeInTheDocument();
    expect(screen.getByLabelText("생물종 / 유기체 (Organism)")).toHaveValue("Gallus gallus");
    expect(screen.getByLabelText("최소 길이 (aa)")).toHaveValue(250);
    fireEvent.change(screen.getByLabelText("최소 길이 (aa)"), { target: { value: "400" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(api.previewNcbiQuery).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert")).toHaveTextContent("최소 길이가 최대 길이보다 큽니다.");
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeDisabled();
  });
  it("이전 조건의 0건 안내를 지우고 새 조건을 확인한 뒤 버튼을 활성화한다", async () => {
    const next = deferred<NcbiQueryPreview>();
    vi.mocked(api.previewNcbiQuery).mockResolvedValueOnce({ query: "UI QUERY", mode: "mock", estimated_count: 0 })
      .mockReturnValueOnce(next.promise);
    render(page());
    const start = screen.getByRole("button", { name: "NCBI 서열 수집 시작" });
    expect(start).toBeDisabled();
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(screen.getByText("검색 결과가 없습니다.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "최근 1년" }));
    expect(screen.queryByText("검색 결과가 없습니다.")).not.toBeInTheDocument();
    expect(screen.getByText("확인 중…")).toBeInTheDocument();
    expect(start).toBeDisabled();
    await act(async () => { await vi.advanceTimersByTimeAsync(600); next.resolve({ query: "UI NEW QUERY", mode: "mock", estimated_count: 2 }); });
    expect(screen.getByText("UI NEW QUERY")).toBeInTheDocument();
    expect(start).toBeEnabled();
    expect(api.triggerNcbiCollection).not.toHaveBeenCalled();
  });

  it("늦게 도착한 이전 조건의 응답이 현재 조회 결과를 덮어쓰지 않는다", async () => {
    const old = deferred<NcbiQueryPreview>();
    vi.mocked(api.previewNcbiQuery).mockReturnValueOnce(old.promise)
      .mockResolvedValueOnce({ query: "CURRENT UI QUERY", mode: "mock", estimated_count: 2 });
    render(page());
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    fireEvent.click(screen.getByRole("button", { name: "최근 1년" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    await act(async () => { old.resolve({ query: "OLD UI QUERY", mode: "mock", estimated_count: 0 }); });
    expect(screen.getByText("CURRENT UI QUERY")).toBeInTheDocument();
    expect(screen.queryByText("OLD UI QUERY")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeEnabled();
  });

  it("조회 실패의 상세 정보는 도움말에서 확인할 수 있다", async () => {
    vi.mocked(api.previewNcbiQuery).mockRejectedValue(new Error("UI_HTTP_503"));
    render(page());
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(screen.getByRole("alert")).toHaveTextContent("검색 조건을 확인할 수 없습니다.");
    expect(screen.queryByText("UI_HTTP_503")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "검색 조건 조회 오류 도움말" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("UI_HTTP_503");
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeDisabled();
  });

  it("조회 실패 후 조건을 바꾸지 않고 다시 확인하며 작업은 자동 실행하지 않는다", async () => {
    vi.mocked(api.previewNcbiQuery).mockRejectedValueOnce(new Error("UI_TEMPORARY_FAILURE"))
      .mockResolvedValueOnce({ query: "UI RETRY QUERY", mode: "mock", estimated_count: 2 });
    render(page());
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    fireEvent.click(screen.getByRole("button", { name: "검색 다시 확인" }));
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeDisabled();
    expect(screen.queryByText("검색 조건을 확인할 수 없습니다.")).not.toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(api.previewNcbiQuery).toHaveBeenCalledTimes(2);
    expect(vi.mocked(api.previewNcbiQuery).mock.calls[1]).toEqual(vi.mocked(api.previewNcbiQuery).mock.calls[0]);
    expect(screen.getByText("UI RETRY QUERY")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "NCBI 서열 수집 시작" })).toBeEnabled();
    expect(api.triggerNcbiCollection).not.toHaveBeenCalled();
  });
});
