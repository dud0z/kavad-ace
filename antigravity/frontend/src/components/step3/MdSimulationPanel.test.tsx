import { useState } from "react";
import { Step4EpitopeView } from "../step4/Step4EpitopeView";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext, type RunWorkspaceValue } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { deferred, run, summary } from "../../test/fixtures";
import { mdExport, mdInfo, mdResult } from "../../test/mdFixtures";
import { mdProtocolInfo } from "../../test/mdProtocolFixture";
import type { ResidueId } from "../../lib/residue-selection";
import { MdSimulationPanel } from "./MdSimulationPanel";
import { Step3PredictView } from "./Step3PredictView";
import { downloadCsv } from "../../lib/csv";
vi.mock("../../lib/csv", () => ({ downloadCsv: vi.fn() }));

vi.mock("../../api", async original => ({ ...await original<typeof import("../../api")>(),
  getMdResult: vi.fn(), getExternalMdInfo: vi.fn(), triggerMdSimulation: vi.fn(), exportExternalMdInput: vi.fn(),
  importExternalMdResult: vi.fn(), getPredictedStructure: vi.fn(), getIntegratedEpitopes: vi.fn(), getRepresentativeStructure: vi.fn(),
  cancelJob: vi.fn(), getJob: vi.fn(), getMdRuntime: vi.fn(), getMdProtocol: vi.fn(),
}));
vi.mock("../step2/ProteinViewer3D", () => ({ ProteinViewer3D: ({ structureId, selectedResidueId, onResidueSelect, highlightResidueIds }: {
  structureId: number; selectedResidueId: ResidueId | null; onResidueSelect: (id: ResidueId) => void;
  highlightResidueIds: ResidueId[];
}) => <div><output data-testid="md-viewer">{JSON.stringify({ structureId, selectedResidueId })}</output>
  <output data-testid="md-highlights">{JSON.stringify(highlightResidueIds)}</output>
  <button onClick={() => onResidueSelect({ chainId: "A", residueNumber: 42, insertionCode: "B", modelIndex: 0, labelChainId: "A" })}>MD 3D에서 잔기 선택</button></div> }));

const refresh = vi.fn(async () => {});
const onSelect = vi.fn();
function page(overrides: Partial<RunWorkspaceValue> = {}, step3 = false) {
  return <ModuleHarness overrides={overrides} initial={step3 ? "prediction" : "md"} />;
}
function ModuleHarness({ overrides, initial }: { overrides: Partial<RunWorkspaceValue>; initial: string }) {
  const [module, setModule] = useState(initial);
  const [selection, setSelection] = useState<{ id: ResidueId | null; structureId: number | null }>({ id: null, structureId: null });
  return <ToastProvider><RunWorkspaceContext.Provider value={{ run: run(1), summary: summary(), dataVersion: "v1", jobs: [],
    refresh, error: null, loading: false, sharedResidueId: selection.id, sharedStructureId: selection.structureId,
    setSharedResidueId: (id, structureId) => setSelection({ id, structureId: structureId ?? null }), ...overrides }}>
    <button onClick={() => setModule("prediction")}>구조 예측 모듈</button>
    <button onClick={() => setModule("md")}>MD 모듈</button>
    <button onClick={() => setModule("epitope")}>통합 모듈</button>
    {module === "prediction" ? <Step3PredictView /> : module === "md" ? <MdSimulationPanel onResidueSelect={onSelect} /> : <Step4EpitopeView />}
  </RunWorkspaceContext.Provider></ToastProvider>;
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getMdResult).mockResolvedValue(null);
  vi.mocked(api.getMdProtocol).mockResolvedValue(mdProtocolInfo);
  vi.mocked(api.getExternalMdInfo).mockResolvedValue(mdInfo);
  vi.mocked(api.getPredictedStructure).mockResolvedValue(null);
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([]);
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: false });
  vi.mocked(api.triggerMdSimulation).mockResolvedValue({ job_id: "MD-NEW", status: "QUEUED", run_id: 1, job_type: "MD_SIMULATION" });
  vi.mocked(api.exportExternalMdInput).mockResolvedValue(mdExport);
  vi.mocked(api.importExternalMdResult).mockResolvedValue({ job_id: "MD-IMPORT", already_imported: false, summary_artifact_id: 20, log_csv_artifact_id: 21 });
  vi.mocked(api.cancelJob).mockResolvedValue({ status: "CANCEL_REQUESTED" });
  vi.mocked(api.getMdRuntime).mockResolvedValue({ workers: [{ worker: "worker-test", adapter_mode: "mock", libraries: { openmm: null, pdbfixer: null, mdtraj: null },
    platforms: [], real_dependencies_installed: false, error: null, checked_at: "2026-11-06T12:00:00Z" }], checked_at: "2026-11-06T12:00:00Z", note: "플러그인 목록입니다.", error: null });
});
const ready = async () => waitFor(() => expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeEnabled());

it("고급 조건을 접어도 유지하며 같은 설정으로 패키지와 실행을 요청한다", async () => {
  const user = userEvent.setup(); render(page()); await ready();
  const toggle = screen.getByText("고급 프로토콜 설정 (접기/펼치기)");
  await user.click(toggle);
  expect(screen.getByLabelText("NVT 평형화 시간 (ps)")).toHaveValue(100);
  for (const [label, value] of [["수소 추가 pH", "6.5"], ["타임스텝 (fs)", "1"], ["리포트 간격 (steps)", "400"], ["NPT 평형화 시간 (ps)", "0"]]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  expect(screen.getByText(/본 계산: 1,000,000 steps/)).toBeVisible();
  expect(screen.getByText(/예상 2501 frames/)).toBeVisible();
  await user.click(toggle);
  expect(screen.getByLabelText("수소 추가 pH")).not.toBeVisible();
  await user.click(screen.getByRole("button", { name: "OpenMM 패키지 준비" }));
  const expected = { structure_source: "predicted", duration_ns: 1, temperature_k: 300,
    protocol: { ...mdProtocolInfo.defaults, ph: 6.5, timestep_fs: 1, report_interval: 400, npt_equilibration_ps: 0 } };
  expect(api.exportExternalMdInput).toHaveBeenCalledWith(1, expected);
  await ready();
  await user.click(screen.getByRole("button", { name: "분자동역학(MD) 실행" }));
  expect(api.triggerMdSimulation).toHaveBeenCalledWith(1, expected);
});

it("잘못된 고급 값과 과도한 프레임 요청은 실행·내보내기 전에 설명하고 기본값으로 복원한다", async () => {
  const user = userEvent.setup(); render(page()); await ready();
  await user.click(screen.getByText("고급 프로토콜 설정 (접기/펼치기)"));
  fireEvent.change(screen.getByLabelText("수소 추가 pH"), { target: { value: "" } });
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "OpenMM 패키지 준비" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "프로토콜 기본값 복원" }));
  fireEvent.change(screen.getByLabelText("리포트 간격 (steps)"), { target: { value: "1" } });
  expect(screen.getByText(/처리 한도 100,000개를 초과/)).toBeVisible();
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "프로토콜 기본값 복원" }));
  await ready();
  expect(screen.getByLabelText("수소 추가 pH")).toHaveValue(7);
});

it("저장된 프로토콜을 현재 폼과 구분하고 기본값 조회 실패 시 임의 설정으로 실행하지 않는다", async () => {
  vi.mocked(api.getMdProtocol).mockRejectedValue(new Error("프로토콜 조회 실패"));
  vi.mocked(api.getMdResult).mockResolvedValue({ ...mdResult, protocol: { ...mdProtocolInfo.defaults, ph: 6.2 } });
  const user = userEvent.setup(); render(page());
  await screen.findByText("결과에 기록된 프로토콜 · Mock 요청값");
  await user.click(screen.getByText("결과에 기록된 프로토콜 · Mock 요청값"));
  expect(screen.getByText("6.2")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 펼치기" }));
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  expect(api.triggerMdSimulation).not.toHaveBeenCalled();
});

it("3D 선택이 필터·강조 조건 밖이어도 유지되고 선택 행 찾기로 표와 키보드 탐색을 연결한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const user = userEvent.setup(); render(page());
  await screen.findByRole("table", { name: "전체 MD 잔기" });
  await user.selectOptions(screen.getByLabelText("MD 체인"), "chain:B");
  await user.selectOptions(screen.getByLabelText("3D 강조 대상"), "filtered");
  const trigger = screen.getByRole("button", { name: "MD 3D에서 잔기 선택" });
  await user.click(trigger);
  expect(trigger).toHaveFocus();
  expect(screen.getByText("현재 필터에 숨겨짐")).toBeVisible();
  expect(screen.getByTestId("md-viewer")).toHaveTextContent('"chainId":"A","residueNumber":42,"insertionCode":"B"');
  expect(JSON.parse(screen.getByTestId("md-highlights").textContent!)).toEqual([{ chainId: "B", residueNumber: 42, insertionCode: "" }]);
  await user.click(screen.getByRole("button", { name: "필터 해제하고 선택 행 보기" }));
  const button = screen.getByRole("button", { name: "전체 MD 잔기 · 체인 A · 잔기 42B 선택" });
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute("aria-pressed", "true");
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("button", { name: "전체 MD 잔기 · 체인 B · 잔기 42 선택" })).toHaveFocus();
  expect(screen.getByTestId("md-viewer")).toHaveTextContent('"chainId":"B"');
  const cell = button.closest("tr")!.querySelectorAll("td")[1];
  await user.click(cell);
  expect(button).toHaveAttribute("aria-pressed", "true");
});

it("실제 좌표의 전체 순위를 제한 없이 표시하고 필터 밖 결과도 원래 정밀도로 내보낸다", async () => {
  const residues = Array.from({ length: 12 }, (_, index) => ({ chain: "Z", residue_number: 401 + index * 3,
    insertion_code: index === 11 ? "C" : "", residue: "G", rmsf_angstrom: index / 7 }));
  vi.mocked(api.getMdResult).mockResolvedValue({ ...mdResult, rmsf_per_residue: residues });
  const user = userEvent.setup(); render(page());
  await screen.findByRole("table", { name: "전체 MD 잔기" });
  expect(screen.getAllByRole("table")).toHaveLength(1);
  expect(within(screen.getByRole("table", { name: "전체 MD 잔기" })).getAllByRole("button", { name: /^전체 MD 잔기 ·/ })).toHaveLength(12);
  expect(screen.queryByRole("heading", { name: "RMSF 순위 비교" })).not.toBeInTheDocument();
  expect(screen.queryByText(/낮은순·높은순으로 모두 표시/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("MD 위치·잔기 검색"), { target: { value: "Z:434C" } });
  expect(within(screen.getByRole("table", { name: "전체 MD 잔기" })).getAllByRole("button", { name: /^전체 MD 잔기 ·/ })).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "MD 전체 잔기 CSV 다운로드" }));
  const csv = vi.mocked(downloadCsv).mock.calls[0][1];
  expect(csv).toHaveLength(13);
  expect(csv.at(-1)).toEqual([mdResult.job_id, "mock", "Y", "Z", 434, "C", "G", 11 / 7, ""]);
});

it("Real 모드에서 CPU 선택을 실행 요청에 전달하고 워커 플랫폼 정보를 표시한다", async () => {
  vi.mocked(api.getMdRuntime).mockResolvedValue({ workers: [{ worker: "md-worker", adapter_mode: "real", libraries: { openmm: "8.6.1", pdbfixer: "1.12.0", mdtraj: "1.11.2" },
    platforms: ["CPU", "OpenCL"], real_dependencies_installed: true, error: null, checked_at: "2026-11-06T12:00:00Z" }], checked_at: "2026-11-06T12:00:00Z", note: "실행 시 장치를 확인합니다.", error: null });
  const user = userEvent.setup(); render(page({ summary: { ...summary(), adapter_mode: "real" } })); await ready();
  expect(await screen.findByText(/감지된 플랫폼: CPU, OpenCL/)).toBeVisible();
  await user.selectOptions(screen.getByLabelText("계산 장치"), "CPU");
  await user.click(screen.getByRole("button", { name: "분자동역학(MD) 실행" }));
  expect(api.triggerMdSimulation).toHaveBeenCalledWith(1, { structure_source: "predicted", duration_ns: 1, temperature_k: 300, compute_platform: "CPU" });
});

it("샘플 데이터 모드에서는 물리 계산 장치 선택을 비활성화하고 미설치 상태를 보여준다", async () => {
  render(page()); await ready();
  expect(screen.getByLabelText("계산 장치")).toBeDisabled();
  expect(await screen.findByText(/openmm: 미설치/)).toBeVisible();
  expect(screen.getByText(/현재 샘플 데이터 모드: CPU·GPU로 물리 계산을 수행하지 않습니다/)).toBeVisible();
});

it("2열 워크벤치·시간/온도 빠른 선택과 직접 구간 입력과 설정 접기를 제공한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const user = userEvent.setup(); render(page());
  const left = await screen.findByRole("region", { name: "시각 인스펙터" });
  const right = screen.getByRole("region", { name: "데이터 탐색기" });
  expect(left).toContainElement(screen.getByTestId("md-viewer"));
  expect(left).toContainElement(screen.getByRole("img", { name: "시간별 RMSD 그래프" }));
  expect(right).toContainElement(screen.getByRole("table", { name: "전체 MD 잔기" }));
  expect(left.parentElement).toBe(right.parentElement);
  expect(screen.queryByRole("form", { name: "MD 실행 설정" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 펼치기" }));
  await ready();
  await user.click(screen.getByRole("button", { name: "0.1 ns 빠른 확인" }));
  await user.click(screen.getByRole("button", { name: "310 K" }));
  expect(screen.getByLabelText("시뮬레이션 시간 (ns)")).toHaveValue(0.1);
  expect(screen.getByLabelText("온도 (K)")).toHaveValue(310);
  fireEvent.change(screen.getByLabelText("시작 번호"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("끝 번호"), { target: { value: "50" } });
  expect(screen.getByLabelText("시작 번호")).toHaveValue(1);
  expect(screen.getByLabelText("끝 번호")).toHaveValue(50);
  await user.click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 접기" }));
  expect(screen.queryByRole("form", { name: "MD 실행 설정" })).not.toBeInTheDocument();
  expect(left).toBeVisible();
  await user.click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 펼치기" }));
  expect(screen.getByLabelText("온도 (K)")).toHaveValue(310);
});

it("MD에서 통합 표로 선택·해제를 공유하며 다른 구조에는 전파하지 않는다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  vi.mocked(api.getPredictedStructure).mockResolvedValue(confidencePrediction());
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue(mdResult.rmsf_per_residue.map(row => ({ pos: row.residue_number,
    chain_id: row.chain, insertion_code: row.insertion_code, residue: "-", rmsf: row.rmsf_angstrom, is_bcell_epitope: false, is_tcell_epitope: false })));
  const user = userEvent.setup(); render(page({ summary: currentMdSummary() }));
  await user.click(await screen.findByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" }));
  await user.click(screen.getByRole("button", { name: "통합 모듈" }));
  expect(await screen.findByRole("button", { name: "체인 A · 잔기 42B 선택 해제" })).toHaveAttribute("aria-pressed", "true");
  await user.click(screen.getByRole("button", { name: "체인 A · 잔기 42B 선택 해제" }));
  await user.click(screen.getByRole("button", { name: "MD 모듈" }));
  expect(await screen.findByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" })).toHaveAttribute("aria-pressed", "false");
  await user.click(screen.getByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" }));
  vi.mocked(api.getPredictedStructure).mockResolvedValue({ ...confidencePrediction(), structure_id: 99 });
  await user.click(screen.getByRole("button", { name: "통합 모듈" }));
  expect(await screen.findByRole("button", { name: "체인 A · 잔기 42B 선택" })).toHaveAttribute("aria-pressed", "false");
});

it("준비된 구조와 유한한 파라미터로 실행하고 중복 제출을 막는다", async () => {
  const user = userEvent.setup();
  render(page()); await ready();
  expect(api.triggerMdSimulation).not.toHaveBeenCalled();
  await user.selectOptions(screen.getByLabelText("대상 구조"), "representative");
  fireEvent.change(screen.getByLabelText("시뮬레이션 시간 (ns)"), { target: { value: "2.5" } });
  fireEvent.change(screen.getByLabelText("온도 (K)"), { target: { value: "305" } });
  await user.click(screen.getByRole("button", { name: "분자동역학(MD) 실행" }));
  await waitFor(() => expect(refresh).toHaveBeenCalled());
  expect(api.triggerMdSimulation).toHaveBeenCalledExactlyOnceWith(1, { structure_source: "representative", duration_ns: 2.5, temperature_k: 305 });
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  expect(screen.getByText("MD 작업 등록 완료 · 상태 확인 중")).toBeInTheDocument();
});

it("범위를 벗어난 시간·온도와 준비되지 않은 구조는 실행·내보내기를 막는다", async () => {
  render(page()); await ready();
  for (const value of ["", "0", "100.1", "-1"]) {
    fireEvent.change(screen.getByLabelText("시뮬레이션 시간 (ns)"), { target: { value } });
    expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "OpenMM 패키지 준비" })).toBeDisabled();
  }
  fireEvent.change(screen.getByLabelText("시뮬레이션 시간 (ns)"), { target: { value: "0.01" } });
  fireEvent.change(screen.getByLabelText("온도 (K)"), { target: { value: "0" } });
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  expect(api.triggerMdSimulation).not.toHaveBeenCalled();
});

it("작업 완료 시 차트를 갱신하고 구조 변경으로 null이 오면 이전 결과를 제거한다", async () => {
  const job = { id: "MD-UI", run_id: 1, job_type: "MD_SIMULATION", status: "RUNNING" as const, progress: 40, queued_at: "2026-11-05" };
  const view = render(page({ jobs: [job] }));
  expect(await screen.findByText("MD 실행 중 · 40%")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  view.rerender(page({ dataVersion: "v2", jobs: [{ ...job, status: "SUCCEEDED" }] }));
  expect(await screen.findByRole("img", { name: "시간별 RMSD 그래프" })).toBeInTheDocument();
  vi.mocked(api.getMdResult).mockResolvedValue(null);
  view.rerender(page({ dataVersion: "v3" }));
  expect(await screen.findByText(/현재 구조에 연결된 MD 결과가 없습니다/)).toBeInTheDocument();
  expect(screen.queryByRole("img", { name: "시간별 RMSD 그래프" })).not.toBeInTheDocument();
});

it("설정이 접혀 있어도 실행 단계·스텝·진행률과 취소 버튼을 표시하고 갱신한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const job = { id: "MD-ACTIVE", run_id: 1, job_type: "MD_SIMULATION", status: "RUNNING" as const, progress: 45,
    queued_at: "2026-11-06", result_json: { md_progress: { stage: "분자동역학(MD) 계산", completed_steps: 2000, total_steps: 5000, simulated_ns: 0.004, duration_ns: 0.01 } } };
  const user = userEvent.setup();
  const view = render(page({ jobs: [job] }));
  await screen.findByRole("heading", { name: "MD 결과 요약" });
  expect(screen.queryByRole("form", { name: "MD 실행 설정" })).not.toBeInTheDocument();
  const progress = screen.getByRole("region", { name: "MD 작업 진행상황" });
  expect(within(progress).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "45");
  expect(within(progress).getByText("분자동역학(MD) 계산")).toBeVisible();
  expect(within(progress).getByText(/2,000 \/ 5,000 steps · 0.004 \/ 0.01 ns/)).toBeVisible();
  await user.click(within(progress).getByRole("button", { name: "MD 작업 취소" }));
  expect(api.cancelJob).toHaveBeenCalledExactlyOnceWith("MD-ACTIVE");
  expect(screen.getByRole("button", { name: "취소 요청됨" })).toBeDisabled();
  expect(screen.getByText(/현재 계산 구간이 끝나면 중단합니다/)).toBeVisible();
  view.rerender(page({ jobs: [{ ...job, status: "CANCELLED" }] }));
  expect(screen.getByText("최근 MD 작업이 취소되었습니다.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "취소 요청됨" })).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "MD 결과 요약" })).toBeVisible();
});

it("작업 목록 도착 전에도 접수된 ID로 취소하고 실패하면 다시 요청할 수 있다", async () => {
  const user = userEvent.setup(); render(page()); await ready();
  await user.click(screen.getByRole("button", { name: "분자동역학(MD) 실행" }));
  vi.mocked(api.cancelJob).mockRejectedValueOnce(new Error("일시적인 연결 오류"));
  await user.click(await screen.findByRole("button", { name: "MD 작업 취소" }));
  expect(await screen.findByText("취소 요청 실패: 일시적인 연결 오류")).toBeVisible();
  expect(screen.getByRole("button", { name: "MD 작업 취소" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "MD 작업 취소" }));
  expect(api.cancelJob).toHaveBeenNthCalledWith(2, "MD-NEW");
  expect(screen.getByRole("button", { name: "취소 요청됨" })).toBeDisabled();
});

it("재진입한 취소 요청 상태를 복원하고 실행 로그를 조회한다", async () => {
  const job = { id: "MD-REOPEN", run_id: 1, job_type: "MD_SIMULATION", status: "CANCEL_REQUESTED" as const, progress: 32, queued_at: "2026-11-06" };
  vi.mocked(api.getJob).mockResolvedValue({ ...job, logs: "에너지 최소화\n취소 요청\n" });
  const user = userEvent.setup(); render(page({ jobs: [job] }));
  expect(screen.getByRole("button", { name: "취소 요청됨" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "실행 로그 보기" }));
  expect(await screen.findByRole("log", { name: "MD 실행 로그" })).toHaveTextContent("취소 요청");
  expect(api.getJob).toHaveBeenCalledWith("MD-REOPEN");
  expect(api.cancelJob).not.toHaveBeenCalled();
});

it("패키지 준비·다운로드와 JSON·CSV 가져오기 후 결과를 갱신한다", async () => {
  const user = userEvent.setup(); render(page()); await ready();
  await user.click(screen.getByRole("button", { name: "OpenMM 패키지 준비" }));
  expect(await screen.findByRole("link", { name: "MD 패키지 다운로드" })).toHaveAttribute("href", "/api/artifacts/30/download");
  expect(api.exportExternalMdInput).toHaveBeenCalledWith(1, { structure_source: "predicted", duration_ns: 1, temperature_k: 300 });
  expect(screen.getByLabelText("MD 내보내기 ID")).toHaveValue(mdExport.exchange_id);
  const json = new File(["{}"], "md_summary.json"), csv = new File(["test"], "md_state_log.csv");
  await user.upload(screen.getByLabelText("MD 요약 JSON"), json);
  await user.upload(screen.getByLabelText("MD 상태 로그 CSV"), csv);
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  await user.click(screen.getByRole("button", { name: "MD 결과 검증·가져오기" }));
  expect(api.importExternalMdResult).toHaveBeenCalledExactlyOnceWith(1, mdExport.exchange_id, json, csv);
  expect(await screen.findByRole("heading", { name: "MD 결과 요약" })).toBeInTheDocument();
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("현재 구조가 없어도 이전 패키지 ID로 선택적 로그 없이 가져오며 중복 안내를 표시한다", async () => {
  const older = { ...mdExport, exchange_id: "MD-OLDER", artifact_id: 31 };
  vi.mocked(api.getExternalMdInfo).mockResolvedValue({ available: false, default_source: null,
    sources: [{ id: "predicted", label: "예측", available: false, reason: "예측 구조 없음" }], exports: [mdExport, older], latest_export: mdExport });
  vi.mocked(api.importExternalMdResult).mockResolvedValue({ job_id: "MD-IMPORT", already_imported: true, summary_artifact_id: 20, log_csv_artifact_id: null });
  const user = userEvent.setup(); render(page());
  await screen.findByText("예측 구조 없음");
  expect(screen.getByRole("button", { name: "분자동역학(MD) 실행" })).toBeDisabled();
  await user.selectOptions(screen.getByLabelText("MD 내보내기 이력"), older.exchange_id);
  const file = new File(["{}"], "md_summary.json");
  await user.upload(screen.getByLabelText("MD 요약 JSON"), file);
  await user.click(screen.getByRole("button", { name: "MD 결과 검증·가져오기" }));
  expect(api.importExternalMdResult).toHaveBeenCalledWith(1, older.exchange_id, file, null);
  expect(await screen.findByText("이미 가져온 MD 파일입니다. 현재 결과와 이력을 유지했습니다.")).toBeInTheDocument();
});

it("가져오기 오류를 표시하고 이미 표시된 결과를 보존한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  vi.mocked(api.importExternalMdResult).mockRejectedValue(new Error("입력 해시가 일치하지 않습니다."));
  const user = userEvent.setup(); render(page());
  await screen.findByRole("heading", { name: "MD 결과 요약" });
  await user.click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 펼치기" }));
  await user.type(screen.getByLabelText("MD 내보내기 ID"), "MD-OLD");
  await user.upload(screen.getByLabelText("MD 요약 JSON"), new File(["{}"], "md_summary.json"));
  await user.click(screen.getByRole("button", { name: "MD 결과 검증·가져오기" }));
  expect(await screen.findByText("입력 해시가 일치하지 않습니다.")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "MD 결과 요약" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "실행 · 파일 교환 설정 접기" })).toHaveAttribute("aria-expanded", "true");
});

it("요약·단위·합성 배지·차트를 표시하고 체인과 삽입 코드를 클릭·키보드로 전달한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const user = userEvent.setup(); render(page());
  const region = await screen.findByRole("region", { name: "MD 결과" });
  expect(within(region).getByText("최종 RMSD").nextElementSibling).toHaveTextContent("2.00 Å");
  expect(within(region).getByText("시뮬레이션 시간").nextElementSibling).toHaveTextContent("0.1 ns");
  expect(screen.getByText("자리표시자 · 합성 데이터")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "MD 요약 JSON" })).toHaveAttribute("href", "/api/artifacts/20/download");
  const chart = screen.getByRole("group", { name: "잔기별 RMSF 그래프" });
  await user.click(within(chart).getByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" }));
  expect(onSelect).toHaveBeenLastCalledWith({ chainId: "A", residueNumber: 42, insertionCode: "B" }, mdResult);
  fireEvent.keyDown(within(chart).getByRole("button", { name: /42B RMSF/ }), { key: "ArrowRight" });
  expect(onSelect).toHaveBeenLastCalledWith({ chainId: "B", residueNumber: 42, insertionCode: "" }, mdResult);
  await user.click(screen.getByRole("button", { name: "전체 MD 잔기 · 체인 A · 잔기 42 선택" }));
  expect(onSelect).toHaveBeenLastCalledWith({ chainId: "A", residueNumber: 42, insertionCode: "" }, mdResult);
  expect(screen.getByText("체인 A · 잔기 42 · RMSF 0.00 Å")).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("MD 체인"), "chain:B");
  expect(within(chart).getAllByRole("button")).toHaveLength(1);
});

it.each(["predicted", "representative"] as const)("독립 MD 뷰어는 %s MD 입력 구조를 선택하고 3D 클릭을 차트에 반영한다", async source => {
  const result = { ...mdResult, structure_source: source, structure_id: source === "predicted" ? 11 : 22 };
  vi.mocked(api.getMdResult).mockResolvedValue(result);
  const user = userEvent.setup(); render(page({}, true));
  await user.click(screen.getByRole("button", { name: "MD 모듈" }));
  expect(await screen.findByTestId("md-viewer")).toHaveTextContent(`"structureId":${result.structure_id}`);
  await user.click(screen.getByRole("button", { name: "전체 MD 잔기 · 체인 B · 잔기 42 선택" }));
  expect(screen.getByTestId("md-viewer")).toHaveTextContent('"chainId":"B","residueNumber":42,"insertionCode":""');
  await user.click(screen.getByRole("button", { name: "MD 3D에서 잔기 선택" }));
  expect(screen.getByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" })).toHaveAttribute("aria-pressed", "true");
});

it("늦게 도착한 이전 구조 결과를 다시 표시하지 않으며 조회 실패를 빈 결과와 구분한다", async () => {
  const old = deferred<typeof mdResult>();
  vi.mocked(api.getMdResult).mockReturnValueOnce(old.promise);
  const view = render(page());
  await waitFor(() => expect(api.getMdResult).toHaveBeenCalledTimes(1));
  vi.mocked(api.getMdResult).mockRejectedValueOnce(new Error("조회 실패"));
  view.rerender(page({ dataVersion: "v2" }));
  expect(await screen.findByText("MD 결과 조회에 실패했습니다.")).toBeInTheDocument();
  await act(async () => { old.resolve(mdResult); });
  expect(screen.queryByRole("heading", { name: "MD 결과 요약" })).not.toBeInTheDocument();
  expect(screen.queryByText(/현재 구조에 연결된 MD 결과가 없습니다/)).not.toBeInTheDocument();
});

it("같은 MD의 갱신 중에는 차트를 유지하고 포인터 해제 시 응답 전에도 숨긴다", async () => {
  const current = { ...summary(), md: { job_id: mdResult.job_id, result_job_id: mdResult.job_id, status: "SUCCEEDED" as const } };
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const view = render(page({ summary: current }));
  await screen.findByRole("heading", { name: "MD 결과 요약" });
  const pending = deferred<typeof mdResult>();
  vi.mocked(api.getMdResult).mockReturnValue(pending.promise);
  view.rerender(page({ dataVersion: "progress", summary: current }));
  expect(screen.getByRole("heading", { name: "MD 결과 요약" })).toBeInTheDocument();
  view.rerender(page({ dataVersion: "replaced", summary: { ...summary(), md: null } }));
  expect(screen.queryByRole("heading", { name: "MD 결과 요약" })).not.toBeInTheDocument();
  await act(async () => { pending.resolve(mdResult); });
  expect(screen.queryByRole("heading", { name: "MD 결과 요약" })).not.toBeInTheDocument();
});

it("모바일 너비와 0인 RMSF에서도 축과 선택 좌표를 유한한 값으로 표시한다", async () => {
  const callbacks: ResizeObserverCallback[] = [];
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: ResizeObserverCallback) { callbacks.push(callback); }
    observe() {}
    disconnect() {}
  });
  vi.mocked(api.getMdResult).mockResolvedValue({ ...mdResult, rmsf_per_residue: mdResult.rmsf_per_residue.map(row => ({ ...row, rmsf_angstrom: 0 })) });
  render(page());
  const rmsd = await screen.findByRole("img", { name: "시간별 RMSD 그래프" });
  const rmsf = screen.getByRole("group", { name: "잔기별 RMSF 그래프" });
  // 차트 DOM 표시와 크기 관찰 effect 설치는 다른 시점에 완료될 수 있다.
  await waitFor(() => expect(callbacks).toHaveLength(2));
  act(() => { callbacks.forEach(callback => callback([{ contentRect: { width: 320 } }] as ResizeObserverEntry[], {} as ResizeObserver)); });
  expect(rmsd).toHaveAttribute("viewBox", "0 0 320 230");
  expect(rmsf).toHaveAttribute("viewBox", "0 0 320 230");
  expect(rmsf.outerHTML).not.toMatch(/NaN|Infinity/);
  expect(within(rmsf).getAllByRole("button")).toHaveLength(3);
});

const currentMdSummary = () => ({ ...summary(), md: { job_id: mdResult.job_id, result_job_id: mdResult.job_id, status: "SUCCEEDED" as const } });
const confidencePrediction = () => ({ structure_id: 11, mean_plddt: 70, ptm: null, max_pae: null,
  num_residues: 3, plddt_scores: [90, 80, 40], plddt_coordinates: mdResult.rmsf_per_residue.map((row, index) => ({
    chain: row.chain, residue_number: row.residue_number, insertion_code: row.insertion_code, residue: ["G", "P", "M"][index], plddt: [90, 80, 40][index],
  })),
});

it("한 표에서 RMSF·pLDDT 열 정렬을 전환하며 결측값은 뒤로 보내고 선택과 CSV 순서를 유지한다", async () => {
  const prediction = confidencePrediction();
  vi.mocked(api.getPredictedStructure).mockResolvedValue({ ...prediction, num_residues: 2, plddt_scores: [0, 80],
    plddt_coordinates: prediction.plddt_coordinates.slice(0, 2).map((row, index) => ({ ...row, plddt: index ? 80 : 0 })) });
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const user = userEvent.setup(); render(page({ summary: currentMdSummary() }));
  await screen.findByText("80.0");
  const table = screen.getByRole("table", { name: "전체 MD 잔기" });
  const positions = () => within(table).getAllByRole("button", { name: /^전체 MD 잔기 ·/ }).map(button => button.textContent?.split(" ·")[0]);
  const chosen = screen.getByRole("button", { name: "전체 MD 잔기 · 체인 B · 잔기 42 선택" });
  await user.click(chosen);
  await user.click(screen.getByRole("button", { name: "pLDDT 높은순 정렬" }));
  expect(positions()).toEqual(["A:42B", "A:42", "B:42"]);
  expect(screen.getByLabelText("MD 잔기 정렬")).toHaveValue("plddtDesc");
  expect(screen.getByRole("button", { name: "pLDDT 낮은순 정렬" }).closest("th")).toHaveAttribute("aria-sort", "descending");
  await user.click(screen.getByRole("button", { name: "pLDDT 낮은순 정렬" }));
  expect(positions()).toEqual(["A:42", "A:42B", "B:42"]);
  expect(chosen).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("md-viewer")).toHaveTextContent('"chainId":"B"');
  await user.click(screen.getByRole("button", { name: "RMSF (Å) 낮은순 정렬" }));
  expect(positions()).toEqual(["A:42", "B:42", "A:42B"]);
  await user.click(screen.getByRole("button", { name: "RMSF (Å) 높은순 정렬" }));
  expect(positions()).toEqual(["A:42B", "B:42", "A:42"]);
  await user.selectOptions(screen.getByLabelText("MD 잔기 정렬"), "plddtDesc");
  await user.click(screen.getByRole("button", { name: "MD 잔기별 RMSF CSV 다운로드" }));
  expect(vi.mocked(downloadCsv).mock.calls[0][1].slice(1).map(row => row.at(-1))).toEqual([80, 0, ""]);
});

it("동일 구조의 pLDDT·RMSF·잔기를 교차 표시하고 독립 모듈에서 선택을 공유한다", async () => {
  vi.mocked(api.getPredictedStructure).mockResolvedValue(confidencePrediction());
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  const user = userEvent.setup(); render(page({ summary: currentMdSummary() }, true));
  const row = (await screen.findByRole("button", { name: "체인 A · 잔기 42B 선택" })).closest("tr")!;
  await waitFor(() => expect(within(row).getByText("2.00")).toBeInTheDocument());
  expect(within(row).getByText("P (Pro)")).toBeInTheDocument();
  await user.click(within(row).getByRole("button"));
  await user.click(screen.getByRole("button", { name: "MD 모듈" }));
  expect(await screen.findByText("체인 A · 잔기 42B · RMSF 2.00 Å · pLDDT 80.0")).toBeInTheDocument();
  const fullTable = screen.getByRole("table", { name: "전체 MD 잔기" });
  expect(within(fullTable).getByText("80.0")).toBeInTheDocument();
  await user.click(within(fullTable).getByRole("button", { name: "전체 MD 잔기 · 체인 B · 잔기 42 선택" }));
  await user.click(screen.getByRole("button", { name: "구조 예측 모듈" }));
  expect(await screen.findByRole("button", { name: "체인 B · 잔기 42 선택 해제" })).toHaveAttribute("aria-pressed", "true");
  expect(api.getMdResult).toHaveBeenCalledTimes(3);
});

it.each(["old", "representative"])("%s 입력 구조의 MD를 현재 예측 pLDDT와 결합하지 않는다", async kind => {
  vi.mocked(api.getPredictedStructure).mockResolvedValue(confidencePrediction());
  vi.mocked(api.getMdResult).mockResolvedValue({ ...mdResult, structure_id: 22, structure_source: kind === "old" ? "predicted" : "representative" });
  const user = userEvent.setup(); render(page({ summary: currentMdSummary() }, true));
  await screen.findByRole("button", { name: "체인 A · 잔기 42 선택" });
  expect(screen.queryByRole("columnheader", { name: "RMSF (Å)" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "MD 모듈" }));
  const fullTable = await screen.findByRole("table", { name: "전체 MD 잔기" });
  expect(within(fullTable).queryByText("90.0")).not.toBeInTheDocument();
  expect(within(fullTable).getAllByText("—")).toHaveLength(3);
});

it("구간·체인·삽입 코드 필터와 SD, 다중 강조, 전체 표 정렬·CSV를 연결한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  vi.mocked(api.getPredictedStructure).mockResolvedValue(confidencePrediction());
  const user = userEvent.setup(); render(page({ summary: currentMdSummary() }, true));
  await user.click(screen.getByRole("button", { name: "MD 모듈" }));
  await screen.findByRole("heading", { name: "MD 결과 요약" });
  await user.selectOptions(screen.getByLabelText("MD 체인"), "chain:A");
  fireEvent.change(screen.getByLabelText("시작 번호"), { target: { value: "42" } });
  fireEvent.change(screen.getByLabelText("끝 번호"), { target: { value: "42" } });
  expect(screen.getByText(/선택 구간 평균 RMSF 1.00 ± 1.00 Å/)).toBeInTheDocument();
  const chart = screen.getByRole("group", { name: "잔기별 RMSF 그래프" });
  expect(within(chart).getAllByRole("button")).toHaveLength(2);
  await user.selectOptions(screen.getByLabelText("3D 강조 대상"), "filtered");
  expect(JSON.parse(screen.getByTestId("md-highlights").textContent!)).toHaveLength(2);
  await user.selectOptions(screen.getByLabelText("3D 강조 대상"), "flexible");
  expect(JSON.parse(screen.getByTestId("md-highlights").textContent!)).toEqual([]);
  fireEvent.change(screen.getByLabelText("RMSF 강조 임계값 (Å)"), { target: { value: "1.5" } });
  expect(JSON.parse(screen.getByTestId("md-highlights").textContent!)).toEqual([{ chainId: "A", residueNumber: 42, insertionCode: "B" }]);
  await user.selectOptions(screen.getByLabelText("MD 잔기 정렬"), "rmsfDesc");
  await user.click(screen.getByRole("button", { name: "MD 잔기별 RMSF CSV 다운로드" }));
  const csv = vi.mocked(downloadCsv).mock.calls[0][1];
  expect(csv).toHaveLength(3);
  expect(csv[0]).toContain("pLDDT");
  expect(csv[1]).toEqual(["MD-UI", "mock", "Y", "A", 42, "B", "-", 2, 80]);
  fireEvent.change(screen.getByLabelText("시작 번호"), { target: { value: "43" } });
  expect(screen.getByText(/시작·끝은 정수/)).toBeInTheDocument();
  expect(screen.getByText("선택 구간에 해당하는 잔기가 없습니다.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "MD 잔기별 RMSF CSV 다운로드" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "전체 초기화" }));
  expect(within(screen.getByRole("group", { name: "잔기별 RMSF 그래프" })).getAllByRole("button")).toHaveLength(3);
  fireEvent.change(screen.getByLabelText("MD 위치·잔기 검색"), { target: { value: "A:42B" } });
  expect(within(screen.getByRole("table", { name: "전체 MD 잔기" })).getAllByRole("button", { name: /^전체 MD 잔기 ·/ })).toHaveLength(1);
});

it("짧은 궤적의 ps 축·정확한 프레임 값과 초기·마지막 프레임 수를 표시한다", async () => {
  vi.mocked(api.getMdResult).mockResolvedValue(mdResult);
  render(page()); await screen.findByRole("heading", { name: "MD 결과 요약" });
  expect(screen.getByText("시간 (ps)")).toBeInTheDocument();
  expect(screen.getByText(/후반부 50% 프레임 RMSD 1.50 ± 0.50 Å/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("RMSD 프레임"), { target: { value: "1" } });
  expect(screen.getByText("50 ps / 0.05 ns · Backbone RMSD 1 Å")).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: "실행 · 파일 교환 설정 펼치기" }));
  fireEvent.change(screen.getByLabelText("시뮬레이션 시간 (ns)"), { target: { value: "0.01" } });
  expect(screen.getByText(/예상 6 frames/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("시뮬레이션 시간 (ns)"), { target: { value: "0.010002" } });
  expect(screen.getByText(/예상 7 frames/)).toBeInTheDocument();
});
