import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import { HostPanel } from "./HostPanel";

vi.mock("../../api", async original => ({ ...await original<typeof import("../../api")>(),
  getHostDistribution: vi.fn(), getHostReport: vi.fn(), getHostCategories: vi.fn(), setHostOverride: vi.fn(), deleteHostOverride: vi.fn(),
}));
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getHostDistribution).mockResolvedValue({ total_count: 25, unique_count: 25, unmapped_count: 3,
    categories: ["Human", "Other/Unknown"], distribution: [{ category: "Human", count: 22, percentage: 88 }, { category: "Other/Unknown", count: 3, percentage: 12 }] });
  vi.mocked(api.getHostReport).mockResolvedValue([{ host_key: "public-host", examples: ["public-host"], count: 3, category: "Other/Unknown", rule: "unmapped", sources: ["NCBI"] }]);
  vi.mocked(api.getHostCategories).mockResolvedValue(["Human", "Other/Unknown"]);
});
function page() {
  return <ToastProvider><RunWorkspaceContext.Provider value={{ run: run(1), summary: summary(), jobs: [], dataVersion: "host-search", refresh: async () => {}, error: null, loading: false }}><HostPanel /></RunWorkspaceContext.Provider></ToastProvider>;
}

it("응답 예산 오류에서도 서버 검색과 초기화를 유지하며 제출할 때만 적용한다", async () => {
  const user = userEvent.setup();
  vi.mocked(api.getHostReport).mockRejectedValueOnce(new Error("숙주 보고서의 표시 예산을 초과했습니다. 검색어를 입력하세요."));
  render(page());
  expect(await screen.findByRole("alert")).toHaveTextContent("검색어");
  const input = screen.getByLabelText("숙주 원문 검색");
  expect(input).toHaveAttribute("maxlength", "255");
  await user.type(input, "literal%");
  expect(api.getHostReport).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "숙주 검색" }));
  await waitFor(() => expect(api.getHostReport).toHaveBeenLastCalledWith(1, "literal%"));
  expect(await screen.findByText("public-host")).toBeInTheDocument();
  expect(screen.getByText(/왼쪽 분포는 전체 분석 회차 기준/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "검색 초기화" }));
  await waitFor(() => expect(api.getHostReport).toHaveBeenLastCalledWith(1));
  expect(input).toHaveValue("");
});

it("검색 결과가 없어도 전체 분포와 검색 입력을 유지한다", async () => {
  vi.mocked(api.getHostReport).mockResolvedValue([]);
  render(page());
  expect(await screen.findByText("검색에 맞는 숙주 원문이 없습니다.")).toBeInTheDocument();
  expect(screen.getByText("전체 서열").closest("div")).toHaveTextContent("25");
  expect(screen.getByRole("button", { name: "숙주 검색" })).toBeEnabled();
});
