import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { ExternalStructureIO } from "./ExternalStructureIO";
import { ToastProvider } from "../../context/Toast";

function page(onImported = vi.fn(async () => {})) {
  return <ToastProvider><ExternalStructureIO runId={4} onImported={onImported} onClose={vi.fn()} /></ToastProvider>;
}

vi.mock("../../api", async importOriginal => ({ ...await importOriginal<typeof import("../../api")>(), getExternalExchange: vi.fn(), exportExternalInput: vi.fn(), importExternalResult: vi.fn() }));
const exported = { exchange_id: "EXT-EXPORT-example", artifact_id: 10, num_residues: 286, accession: "PDB:7LKH:A", sequence_sha256: "public-hash" };
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getExternalExchange).mockResolvedValue({ available: true, label: "닭 SCAP 공개 체인", num_residues: 286, latest_export: null });
  vi.mocked(api.exportExternalInput).mockResolvedValue(exported);
  vi.mocked(api.importExternalResult).mockResolvedValue({ job_id: "EXT-IMPORT-example", already_imported: false });
});

it("입력 준비·다운로드와 파일 쌍 가져오기를 제공하고 저장 후 화면을 갱신한다", async () => {
  const user = userEvent.setup(); const onImported = vi.fn(async () => {});
  render(page(onImported));
  await user.click(await screen.findByRole("button", { name: "입력 ZIP 준비" }));
  expect(await screen.findByRole("link", { name: "입력 ZIP 다운로드" })).toHaveAttribute("href", "/api/artifacts/10/download");
  expect(screen.getByLabelText("내보내기 ID")).toHaveValue(exported.exchange_id);
  const pdb = new File(["public PDB"], "model.pdb"); const scores = new File(["{}"], "scores.json");
  const submit = screen.getByRole("button", { name: "검증 후 결과 가져오기" });
  expect(submit).toBeDisabled();
  await user.upload(screen.getByLabelText("구조 PDB"), pdb);
  await user.upload(screen.getByLabelText("점수 JSON"), scores);
  await user.click(submit);
  await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
  expect(api.importExternalResult).toHaveBeenCalledExactlyOnceWith(4, exported.exchange_id, pdb, scores);
  expect(await within(screen.getByRole("dialog")).findByText("외부 결과를 검증하고 저장했습니다.")).toBeInTheDocument();
  expect(screen.getByRole("form", { name: "Colab 결과 가져오기" })).not.toContainElement(screen.getByText("외부 결과를 검증하고 저장했습니다."));
});

it("입력 소스를 선택해 내보내고 여러 내보내기 이력 중 매칭해 가져올 수 있다", async () => {
  const user = userEvent.setup();
  const onImported = vi.fn(async () => {});
  vi.mocked(api.getExternalExchange).mockResolvedValue({
    available: true,
    default_source: "profile_cvv",
    sources: [
      { id: "profile_cvv", title: "기준 서열 (CVV)", available: true, label: "프로파일 기준 서열", num_residues: 568 },
      { id: "representative_chain", title: "실험 대표 체인", available: false, reason: "실험 구조 모듈에서 승인된 대표 구조가 없습니다." },
      { id: "consensus", title: "MSA 합의 서열", available: true, label: "MSA 합의 서열", num_residues: 568 },
      { id: "custom", title: "직접 입력", available: true, label: "사용자 직접 입력 서열" },
    ],
    latest_export: exported,
    exports: [
      exported,
      { exchange_id: "EXT-EXPORT-older", artifact_id: 9, num_residues: 568, accession: "CVV", sequence_sha256: "older-hash", label: "이전 내보내기" },
    ],
  });
  render(page(onImported));
  await user.click(await screen.findByRole("button", { name: "MSA 합의 서열 (568 aa)" }));
  await user.click(screen.getByRole("button", { name: "입력 ZIP 준비" }));
  expect(api.exportExternalInput).toHaveBeenCalledWith(4, {
    sequence_source: "consensus",
    custom_sequence: undefined,
    custom_label: undefined,
  });
  expect(screen.getByLabelText("내보내기 이력에서 선택")).toBeInTheDocument();
});

it("지원하지 않는 입력에는 가져오기·내보내기를 제공하지 않는다", async () => {
  vi.mocked(api.getExternalExchange).mockResolvedValue({ available: false, latest_export: null, message: "지원하는 공개 벤치마크가 아닙니다." });
  render(page());
  expect(await screen.findByText("지원하는 공개 벤치마크가 아닙니다.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "입력 ZIP 준비" })).not.toBeInTheDocument();
});
