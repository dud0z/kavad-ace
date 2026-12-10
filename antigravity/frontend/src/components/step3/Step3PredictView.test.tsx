import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import { Step3PredictView } from "./Step3PredictView";

vi.mock("../../api");
// 서열 내용 대신 준비 상태와 UI 식별자만 확인하며 실행 API는 호출하지 않는다.
function page(extracted = false, reference = false) {
  const currentRun = run(1);
  if (reference) currentRun.profile_snapshot_json.cvv_config = { sequence: "UI_REFERENCE_MARKER" };
  const currentSummary = summary();
  if (extracted) currentSummary.structures.representative = { structure_id: 1, pdb_id: "UI", chain_id: "UI", extracted: true };
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: currentRun, summary: currentSummary, jobs: [], dataVersion: "v1", refresh: async () => {}, error: null, loading: false,
  }}><Step3PredictView /></RunWorkspaceContext.Provider></ToastProvider>;
}
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.getPredictedStructure).mockResolvedValue(null); });

describe("저장된 입력의 준비 상태", () => {
  it("공개 예측의 방법과 출처를 표시하고 제공되지 않은 pTM은 미확인으로 남긴다", async () => {
    vi.mocked(api.getPredictedStructure).mockResolvedValue({
      is_mock: true, mean_plddt: 82, ptm: null, max_pae: null, num_residues: 0, plddt_scores: [],
      prediction_method: "AlphaFold2", source_url: "https://example.org/public-result",
    });
    render(page());
    expect(await screen.findByRole("heading", { name: "AlphaFold2 구조 예측" })).toBeInTheDocument();
    expect(screen.getByText("미확인")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /공개 결과 출처/ })).toHaveAttribute("href", "https://example.org/public-result");
    expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  });
  it("설정·뷰어와 요약·표를 각각 독립된 열에 쌓아 빈 공통 행을 만들지 않는다", async () => {
    vi.mocked(api.getPredictedStructure).mockResolvedValue({
      is_mock: true, mean_plddt: 0, ptm: 0, max_pae: 0, num_residues: 0, plddt_scores: [],
    });
    render(page());
    const summary = await screen.findByRole("heading", { name: "신뢰도 지표 요약" });
    const metrics = summary.closest("section")!;
    const controls = screen.getByRole("region", { name: "ColabFold 구조 예측" });
    const left = controls.parentElement!;
    const right = metrics.parentElement!;
    expect(left.parentElement).toBe(right.parentElement);
    expect(left).toContainElement(screen.getByText("구조 파일을 불러오는 중입니다…"));
    expect(right).toContainElement(screen.getByRole("heading", { name: "잔기별 pLDDT" }));
    expect(screen.getAllByRole("heading", { name: "신뢰도 지표 요약" })).toHaveLength(1);
  });

  it("결과가 없을 때 설정과 빈 결과 안내를 하나의 전체 폭 카드로 제공한다", async () => {
    render(page());
    const empty = await screen.findByRole("heading", { name: "아직 예측된 3D 구조가 없습니다" });
    const controls = screen.getByRole("region", { name: "ColabFold 구조 예측" });
    expect(controls.parentElement).toContainElement(empty);
    expect(screen.queryByRole("heading", { name: "신뢰도 지표 요약" })).not.toBeInTheDocument();
    expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  });

  it("사용할 입력이 없으면 이유를 표시하고 실행을 막는다", async () => {
    const user = userEvent.setup();
    render(page());
    await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
    expect(screen.getByRole("button", { name: "직접 입력", pressed: true })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "ColabFold 예측 실행" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "대표 체인" }));
    expect(screen.getByText("대표 체인 또는 기준(CVV)이 필요합니다.")).toHaveAttribute("role", "status");
    expect(screen.getByRole("button", { name: "ColabFold 예측 실행" })).toBeDisabled();
    await screen.findByText("아직 예측된 3D 구조가 없습니다");
    expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  });

  it("기준 입력으로 대체되는 경우 이를 실행 전에 알린다", async () => {
    const user = userEvent.setup();
    render(page(false, true));
    await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
    expect(screen.getByText("대표 체인이 없어 기준(CVV)이 사용됩니다.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "ColabFold 예측 실행" })).toBeEnabled();
    await screen.findByText("아직 예측된 3D 구조가 없습니다");
  });

  it("대표 입력이 준비되면 불필요한 대체 안내를 표시하지 않는다", async () => {
    const user = userEvent.setup();
    render(page(true));
    await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
    expect(screen.queryByText("대표 체인이 없어 기준(CVV)이 사용됩니다.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "ColabFold 예측 실행" })).toBeEnabled();
    await screen.findByText("아직 예측된 3D 구조가 없습니다");
  });

  it("결과 화면에는 설정을 쌓지 않고 다시 열어도 입력값을 유지한다", async () => {
    const user = userEvent.setup();
    render(page(true));
    expect(screen.queryByRole("spinbutton", { name: /모델 수/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
    const models = screen.getByRole("spinbutton", { name: /모델 수/ });
    fireEvent.change(models, { target: { value: "2" } });
    await user.click(screen.getByRole("button", { name: "닫기" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
    expect(screen.getByRole("spinbutton", { name: /모델 수/ })).toHaveValue(2);
    expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  });

  it("Step 3 잔기별 pLDDT 표에서 명시적 구조 좌표를 선택하고 필터 유지 상태에서 선택 행을 찾아간다", async () => {
    const user = userEvent.setup();
    vi.mocked(api.getPredictedStructure).mockResolvedValue({
      structure_id: 1,
      is_mock: false,
      mean_plddt: 81.5,
      ptm: 0.84,
      max_pae: 9.2,
      num_residues: 2,
      plddt_scores: [92.4, 65.0],
      plddt_coordinates: [
        { chain: "A", residue_number: 43, insertion_code: "", plddt: 92.4 },
        { chain: "A", residue_number: 44, insertion_code: "B", plddt: 65.0 },
      ],
    });
    render(page(true));
    const lowBtn = await screen.findByRole("button", { name: "체인 A · 잔기 44B 선택" });
    await user.click(lowBtn);
    expect(screen.getByRole("button", { name: "체인 A · 잔기 44B 선택 해제" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/선택 부위 보기를 누르면 시점을 이동합니다/)).toBeInTheDocument();

    // 등급 필터를 바꿔 선택 행이 숨겨져도 선택 상태는 유지되고 요청 시 필터를 해제해 이동할 수 있다.
    await user.selectOptions(screen.getByLabelText("신뢰도 등급"), "veryHigh");
    expect(screen.queryByRole("button", { name: "체인 A · 잔기 44B 선택 해제" })).not.toBeInTheDocument();
    expect(screen.getByText("현재 필터에 숨겨짐")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "필터 해제하고 선택 행 보기" }));
    expect(await screen.findByRole("button", { name: "체인 A · 잔기 44B 선택 해제" })).toHaveFocus();
  });
});

it("결과가 없으면 주 행동 버튼 하나만 강조해 두고, 결과가 있으면 보조 버튼으로 물린다", async () => {
  const user = userEvent.setup();
  const empty = render(page());
  await screen.findByRole("heading", { name: "아직 예측된 3D 구조가 없습니다" });
  expect(screen.getByRole("button", { name: "예측 설정·실행" })).toHaveClass("bg-primary-50");
  expect(screen.queryByRole("button", { name: "구조 예측 시작" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "예측 설정·실행" }));
  expect(screen.getByRole("dialog", { name: "구조 예측 설정·실행" })).toBeInTheDocument();
  expect(api.triggerStructurePrediction).not.toHaveBeenCalled();
  empty.unmount();
  vi.mocked(api.getPredictedStructure).mockResolvedValue({ is_mock: true, mean_plddt: 82, ptm: null, max_pae: null, num_residues: 0, plddt_scores: [] });
  render(page());
  await screen.findByRole("heading", { name: "신뢰도 지표 요약" });
  expect(screen.getByRole("button", { name: "예측 설정·실행" })).not.toHaveClass("bg-primary-50");
});
