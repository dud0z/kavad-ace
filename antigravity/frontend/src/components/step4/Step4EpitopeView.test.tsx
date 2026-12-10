import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import type { IntegratedEpitopeRow } from "../../types";
import type { ResidueId } from "../../lib/residue-selection";
import { Step4EpitopeView } from "./Step4EpitopeView";
import type { EpitopeFilter } from "../../lib/workspaceRoute";
import { downloadCsv } from "../../lib/csv";
vi.mock("../../lib/csv", () => ({ downloadCsv: vi.fn() }));

vi.mock("../../api");
// WebGL 대신 공개 구조 뷰어의 입력·선택 이벤트 계약을 검증한다. 분석 도구는 실행하지 않는다.
vi.mock("../step2/ProteinViewer3D", () => ({
  ProteinViewer3D: ({ onResidueSelect, selectedResidueId, highlightResidueIds }: {
    onResidueSelect: (id: ResidueId | null) => void;
    selectedResidueId: ResidueId | null;
    highlightResidueIds: ResidueId[];
  }) => <div>
    <button onClick={() => onResidueSelect({ chainId: "B", residueNumber: 42, insertionCode: "C", modelIndex: 0, labelChainId: "Y" })}>3D에서 B:42C 선택</button>
    <button onClick={() => onResidueSelect({ chainId: "X", residueNumber: 42, insertionCode: "" })}>3D에서 미등록 잔기 선택</button>
    <output data-testid="viewer-selection">{JSON.stringify(selectedResidueId)}</output>
    <output data-testid="viewer-highlights">{JSON.stringify(highlightResidueIds)}</output>
  </div>,
}));

function page(initialFilter?: EpitopeFilter, cvv = false, extracted = false, onFilterChange?: (filter: EpitopeFilter) => void) {
  const currentRun = run(1), currentSummary = summary();
  if (cvv) currentRun.profile_snapshot_json.cvv_config = { sequence: "UI_REFERENCE_MARKER" };
  if (extracted) currentSummary.structures.representative = { structure_id: 1, pdb_id: "UI", chain_id: "A", extracted: true };
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: currentRun, summary: currentSummary, jobs: [], dataVersion: "v1", refresh: async () => {}, error: null, loading: false,
  }}><Step4EpitopeView initialFilter={initialFilter} onFilterChange={onFilterChange} /></RunWorkspaceContext.Provider></ToastProvider>;
}

beforeEach(() => {
  vi.resetAllMocks();
  // 잔기 이름·예측 점수 없이 UI 식별자와 필터 상태만 사용한다.
  const rows: IntegratedEpitopeRow[] = [
    { pos: 42, chain_id: "A", insertion_code: "", residue: "-", is_bcell_epitope: true, is_tcell_epitope: false },
    { pos: 42, chain_id: "B", insertion_code: "C", residue: "-", is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 77, residue: "-", is_bcell_epitope: false, is_tcell_epitope: false },
  ];
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue(rows);
  vi.mocked(api.getPredictedStructure).mockResolvedValue({
    structure_id: 1, mean_plddt: 0, ptm: 0, max_pae: 0, num_residues: 0, plddt_scores: [],
  });
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: false });
});

it("표시 열 그룹만 숨기고 고정 위치·잔기 및 전체 CSV를 유지한다", async () => {
  const user = userEvent.setup(); render(page());
  const table = await screen.findByRole("table");
  const group = screen.getByRole("group", { name: "표시 열 그룹" });
  expect(within(table).getAllByRole("columnheader")).toHaveLength(10);
  for (const label of ["T-cell 상세", "B-cell 지표", "구조·노출", "분자동역학(MD)"]) {
    await user.click(within(group).getByRole("button", { name: label }));
  }
  expect(within(table).getAllByRole("columnheader").map(th => th.textContent)).toEqual(["위치", "잔기"]);
  for (const row of within(table).getAllByRole("row").slice(1)) expect(within(row).getAllByRole("cell")).toHaveLength(2);
  await user.click(screen.getByRole("button", { name: "CSV 내보내기" }));
  expect(vi.mocked(downloadCsv).mock.calls[0][1][0]).toContain("TCell_Peptide");
  await user.click(within(group).getByRole("button", { name: "분자동역학(MD)" }));
  expect(within(table).getByRole("columnheader", { name: "RMSF (Å)" })).toBeInTheDocument();
});

it("RMSF의 0·미확인을 구분하며 양방향 정렬에서 미확인 잔기를 끝에 둔다", async () => {
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([
    { pos: 1, chain_id: "A", residue: "-", rmsf: null, is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 2, chain_id: "A", residue: "-", rmsf: 2, is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 3, chain_id: "A", residue: "-", rmsf: 0, is_bcell_epitope: false, is_tcell_epitope: false },
  ]);
  const user = userEvent.setup(); render(page());
  const table = await screen.findByRole("table");
  expect(within(table).getByRole("columnheader", { name: "RMSF (Å)" })).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("정렬"), "rmsfAsc");
  const positions = () => within(table).getAllByRole("button").map(button => button.textContent);
  expect(positions()).toEqual(["A:3", "A:2", "A:1"]);
  expect(within(table).getByRole("cell", { name: "0.00" })).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("정렬"), "rmsfDesc");
  expect(positions()).toEqual(["A:2", "A:3", "A:1"]);
});

it("펩타이드·0인 %Rank·추정 체인을 표와 CSV에 구분해 표시한다", async () => {
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([{ pos: 42, chain_id: "A", residue: "G",
    is_bcell_epitope: true, is_tcell_epitope: true, tcell_best_affinity: 25, tcell_best_allele: "HLA-A*02:01",
    tcell_peptide: "UI_ONLY", tcell_percentile_rank: 0, tcell_chain_inferred: true }]);
  const user = userEvent.setup(); render(page());
  const table = await screen.findByRole("table");
  expect(within(table).getByText("UI_ONLY")).toBeInTheDocument();
  expect(within(table).getByText("0.00%")).toBeInTheDocument();
  expect(within(table).getByText("체인 추정")).toBeInTheDocument();
  expect(screen.getByText(/서열 정렬로 검증된 대응은 아닙니다/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "CSV 내보내기" }));
  const rows = vi.mocked(downloadCsv).mock.calls[0][1];
  expect(rows[1][rows[0].indexOf("TCell_Peptide")]).toBe("UI_ONLY");
  expect(rows[1][rows[0].indexOf("TCell_Percentile_Rank")]).toBe(0);
  expect(rows[1][rows[0].indexOf("TCell_Chain_Inferred")]).toBe("Y");
});

it("RMSF 상하한과 RSA 필터를 교차 적용하고 미확인 값을 0으로 간주하지 않는다", async () => {
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([
    { pos: 1, chain_id: "A", residue: "-", rmsf: 0, rsa: 0, is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 2, chain_id: "A", residue: "-", rmsf: 0.8, rsa: 0.4, is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 3, chain_id: "A", residue: "-", rmsf: 1.5, rsa: null, is_bcell_epitope: false, is_tcell_epitope: false },
    { pos: 4, chain_id: "A", residue: "-", rmsf: null, rsa: 0.9, is_bcell_epitope: false, is_tcell_epitope: false },
  ]);
  const user = userEvent.setup(); render(page()); await screen.findByRole("table");
  const positions = () => within(screen.getByRole("table")).getAllByRole("button").map(button => button.textContent);
  fireEvent.change(screen.getByLabelText("RMSF 상한 (Å)"), { target: { value: "1" } });
  expect(positions()).toEqual(["A:1", "A:2"]);
  fireEvent.change(screen.getByLabelText("RMSF 하한 (Å)"), { target: { value: "0.5" } });
  expect(positions()).toEqual(["A:2"]);
  fireEvent.change(screen.getByLabelText("RMSF 상한 (Å)"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("RMSF 하한 (Å)"), { target: { value: "1.5" } });
  expect(positions()).toEqual(["A:3"]);
  await user.click(screen.getByRole("button", { name: "RMSF 전체" }));
  fireEvent.change(screen.getByLabelText("RSA 최소값"), { target: { value: "0" } });
  await user.click(screen.getByRole("button", { name: "표면 노출 RSA ≥ 0" }));
  expect(positions()).toEqual(["A:1", "A:2", "A:4"]);
  fireEvent.change(screen.getByLabelText("RSA 최소값"), { target: { value: "0.5" } });
  expect(positions()).toEqual(["A:4"]);
  fireEvent.change(screen.getByLabelText("RSA 최소값"), { target: { value: "1.1" } });
  expect(screen.getByText("RSA 최소값은 0~1 사이여야 합니다.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("사용자 HLA 추가·제거와 IC50 직접 입력·빠른 선택을 실행 요청에 반영한다", async () => {
  vi.mocked(api.triggerTCellPrediction).mockResolvedValue({ job_id: "T-UI", run_id: 1, job_type: "TCELL_PREDICT", status: "QUEUED" });
  const user = userEvent.setup(); render(page(undefined, true));
  await user.click(screen.getByRole("button", { name: "분석 설정·실행" }));
  await user.type(screen.getByLabelText("사용자 정의 HLA"), "잘못된 입력");
  await user.click(screen.getByRole("button", { name: "HLA 추가" }));
  expect(screen.getByRole("alert")).toHaveTextContent("HLA-A*11:01 형식");
  fireEvent.change(screen.getByLabelText("사용자 정의 HLA"), { target: { value: "hla-a*11:01, HLA-A*33:03, HLA-A*11:01" } });
  await user.click(screen.getByRole("button", { name: "HLA 추가" }));
  await user.click(screen.getByRole("button", { name: "HLA-A*33:03 제거" }));
  await user.click(screen.getByRole("button", { name: "50 nM" }));
  expect(screen.getByLabelText("결합 양성 판정 기준")).toHaveValue(50);
  fireEvent.change(screen.getByLabelText("결합 양성 판정 기준"), { target: { value: "375.5" } });
  await user.click(screen.getByRole("button", { name: "T-cell 예측 실행" }));
  expect(api.triggerTCellPrediction).toHaveBeenCalledWith(1, expect.objectContaining({ threshold_nm: 375.5,
    alleles: ["HLA-A*02:01", "HLA-A*24:02", "HLA-B*40:01", "HLA-A*11:01"] }));
  fireEvent.change(screen.getByLabelText("결합 양성 판정 기준"), { target: { value: "" } });
  expect(screen.getByRole("button", { name: "T-cell 예측 실행" })).toBeDisabled();
});

it.each([false, true])("CVV가 없으면 대표 체인 추출 상태(%s)에 맞춰 대상을 선택한다", async extracted => {
  const user = userEvent.setup(); render(page(undefined, false, extracted));
  await user.click(screen.getByRole("button", { name: "분석 설정·실행" }));
  expect(screen.getByLabelText("대상 서열")).toHaveValue(extracted ? "representative_chain" : "custom");
  expect(screen.getByRole("option", { name: "기준 서열 (CVV) · 미등록" })).toBeDisabled();
  if (!extracted) expect(screen.getByRole("button", { name: "T-cell 예측 실행" })).toBeDisabled();
});

it("내장 DiscoTope-3.0 예측 실행 시 선택한 3D 구조와 임계값을 전달하고 예비 CSV 업로드도 유지한다", async () => {
  vi.mocked(api.triggerBCellPrediction).mockResolvedValue({ job_id: "B-UI", run_id: 1, job_type: "BCELL_PREDICT", status: "QUEUED" });
  const user = userEvent.setup();
  render(page(undefined, true, true));
  await user.click(screen.getByRole("button", { name: "분석 설정·실행" }));
  expect(screen.getByLabelText("대상 3D 구조")).toHaveValue("predicted");
  await user.selectOptions(screen.getByLabelText("대상 3D 구조"), "representative");
  fireEvent.change(screen.getByLabelText("B-cell 임계값 직접 입력"), { target: { value: "0.85" } });
  await user.click(screen.getByRole("button", { name: "B-cell 예측 실행" }));
  expect(api.triggerBCellPrediction).toHaveBeenCalledWith(1, { structure_source: "representative", threshold: 0.85 });
  expect(screen.getByLabelText("출력 CSV 파일")).toBeInTheDocument();
});

describe("표와 공개 구조의 양방향 선택", () => {
  it("결과가 없는 구조에서도 클릭 좌표와 연결되지 않은 이유를 표시한다", async () => {
    vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([]);
    render(page());
    await userEvent.setup().click(await screen.findByRole("button", { name: "3D에서 미등록 잔기 선택" }));
    expect(screen.getByText("좌표가 유일하게 일치하는 결과 행이 없습니다.")).toBeVisible();
    expect(screen.getByRole("button", { name: "선택 행 보기" })).toBeDisabled();
  });
  it("동시 해당 링크로 진입하면 해당 좌표만 표시하고 필터 변경을 작업대에 알려 주소에 반영하게 한다", async () => {
    const onFilterChange = vi.fn();
    vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([
      { pos: 42, chain_id: "A", insertion_code: "", residue: "-", is_bcell_epitope: true, is_tcell_epitope: false },
      { pos: 42, chain_id: "B", insertion_code: "C", residue: "-", is_bcell_epitope: true, is_tcell_epitope: true },
    ]);
    render(page("both", false, false, onFilterChange));
    await screen.findByRole("button", { name: "체인 B · 잔기 42C 선택" });
    expect(screen.queryByRole("button", { name: "체인 A · 잔기 42 선택" })).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "B-cell 2" }));
    expect(screen.getByRole("button", { name: "체인 A · 잔기 42 선택" })).toBeInTheDocument();
    expect(onFilterChange).toHaveBeenCalledExactlyOnceWith("bcell");
  });
  it("3D 선택 시 현재 필터와 포커스를 유지하고 요청할 때만 필터를 해제해 선택 행으로 이동한다", async () => {
    const user = userEvent.setup();
    render(page());
    await screen.findByRole("button", { name: "체인 B · 잔기 42C 선택" });
    await user.click(screen.getByRole("button", { name: "B-cell 1" }));
    expect(screen.queryByRole("button", { name: "체인 B · 잔기 42C 선택" })).not.toBeInTheDocument();

    const trigger3d = screen.getByRole("button", { name: "3D에서 B:42C 선택" });
    await user.click(trigger3d);

    // 3D 클릭 직후에는 필터와 포커스를 그대로 유지하고 숨김 안내를 표시한다.
    expect(trigger3d).toHaveFocus();
    expect(screen.queryByRole("button", { name: "체인 B · 잔기 42C 선택 해제" })).not.toBeInTheDocument();
    expect(screen.getByText("현재 필터에 숨겨짐")).toBeInTheDocument();
    expect(screen.getByText(/필터와 시점을 유지했습니다/)).toBeInTheDocument();
    expect(screen.getByTestId("viewer-selection")).toHaveTextContent('"labelChainId":"Y"');

    // 연구자가 명시적으로 선택 행 보기를 누르면 필터를 해제하고 해당 행으로 포커스를 옮긴다.
    await user.click(screen.getByRole("button", { name: "필터 해제하고 선택 행 보기" }));
    const selected = await screen.findByRole("button", { name: "체인 B · 잔기 42C 선택 해제" });
    await waitFor(() => expect(selected).toHaveFocus());
    expect(selected).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "체인 A · 잔기 42 선택" })).toHaveAttribute("aria-pressed", "false");
  });

  it("키보드로 표 행을 선택하면 원본 식별자를 뷰어에 전달하고 다시 선택하면 해제한다", async () => {
    const user = userEvent.setup();
    render(page());
    const button = await screen.findByRole("button", { name: "체인 B · 잔기 42C 선택" });
    button.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("viewer-selection")).toHaveTextContent('"chainId":"B","residueNumber":42,"insertionCode":"C"');
    expect(button).toHaveAttribute("aria-pressed", "true");
    await user.keyboard(" ");
    expect(button).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("viewer-selection")).toHaveTextContent("null");
  });

  it("체인 미상 행과 미등록 3D 클릭을 번호만으로 연결하지 않는다", async () => {
    const user = userEvent.setup();
    render(page());
    await user.click(await screen.findByRole("button", { name: "체인 미상 · 잔기 77 선택" }));
    expect(screen.getByTestId("viewer-highlights")).toHaveTextContent("[]");
    expect(screen.getByText(/잔기 77: 체인 정보가 없어/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "3D에서 미등록 잔기 선택" }));
    expect(screen.getByText(/체인 X · 잔기 42: 체인·원본 번호·삽입 코드가 유일하게/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "체인 A · 잔기 42 선택" })).toHaveAttribute("aria-pressed", "false");
  });
});
