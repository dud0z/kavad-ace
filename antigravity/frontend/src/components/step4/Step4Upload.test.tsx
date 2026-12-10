import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../../api";
import { RunWorkspaceContext } from "../../context/runWorkspaceContext";
import { ToastProvider } from "../../context/Toast";
import { run, summary } from "../../test/fixtures";
import type { DiscoTopeUploadReport } from "../../types";
import { Step4EpitopeView } from "./Step4EpitopeView";

vi.mock("../../api");
vi.mock("../step2/ProteinViewer3D", () => ({ ProteinViewer3D: () => null }));

const preview: DiscoTopeUploadReport = {
  upload_id: 4, filename: "output.csv", validation_status: "VALIDATED", sha256: "abc123",
  size_bytes: 10, existing_residues: 0, total_residues: 1, predicted_epitopes: 0, chains: ["A"], threshold: 0.25,
  preview_items: [{ chain: "A", residue_number: 3, residue_code_1: "-", score: 0 }],
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getIntegratedEpitopes).mockResolvedValue([]);
  vi.mocked(api.getPredictedStructure).mockResolvedValue(null);
  vi.mocked(api.getRepresentativeStructure).mockResolvedValue({ has_representative: false });
  vi.mocked(api.uploadDiscoTope).mockResolvedValue(preview);
  vi.mocked(api.commitDiscoTope).mockResolvedValue({ ...preview, validation_status: "COMMITTED" });
});

async function openAndPreview() {
  const user = userEvent.setup();
  render(<ToastProvider><RunWorkspaceContext.Provider value={{
    run: run(1), summary: summary(), jobs: [], dataVersion: "upload", refresh: async () => {}, error: null, loading: false,
  }}><Step4EpitopeView /></RunWorkspaceContext.Provider></ToastProvider>);
  await user.click(screen.getByRole("button", { name: "분석 설정·실행" }));
  await user.upload(screen.getByLabelText("출력 CSV 파일"), new File(["fixture"], "output.csv", { type: "text/csv" }));
  await user.click(screen.getByRole("button", { name: "검증·미리보기" }));
  await screen.findByText(/미리보기 · 아직 적재하지 않음/);
  return user;
}

it("파일 검증만으로 적재하지 않고 미리보기 후 확정을 별도로 보낸다", async () => {
  const user = await openAndPreview();
  expect(api.commitDiscoTope).not.toHaveBeenCalled();
  expect(screen.getByRole("region", { name: "업로드 미리보기 최대 20행" })).toHaveTextContent("A");
  expect(screen.getByText(/원본 SHA-256: abc123/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "결과 적재 확정" }));
  expect(api.commitDiscoTope).toHaveBeenCalledWith(1, 4, false);
  await screen.findByText(/적재 완료 · output.csv/);
  expect(screen.queryByRole("button", { name: "결과 적재 확정" })).not.toBeInTheDocument();
});

it("기존 결과 교체는 별도 체크 후에만 확정할 수 있고 실패하면 재시도할 수 있다", async () => {
  vi.mocked(api.uploadDiscoTope).mockResolvedValue({ ...preview, existing_residues: 5 });
  vi.mocked(api.commitDiscoTope).mockRejectedValue(new Error("확정 실패"));
  const user = await openAndPreview();
  const button = screen.getByRole("button", { name: "결과 적재 확정" });
  expect(button).toBeDisabled();
  await user.click(screen.getByRole("checkbox", { name: /기존 B-cell 결과 5개를 이 파일로 교체/ }));
  expect(button).toBeEnabled();
  await user.click(button);
  expect(api.commitDiscoTope).toHaveBeenCalledWith(1, 4, true);
  await screen.findByText("확정 실패");
  expect(button).toBeEnabled();
  expect(screen.getByText(/미리보기 · 아직 적재하지 않음/)).toBeInTheDocument();
});

it("B-cell 숫자·슬라이더를 동기화하고 임계값 변경 후 미리보기를 다시 검증한다", async () => {
  const user = await openAndPreview();
  const input = screen.getByLabelText("B-cell 임계값 직접 입력");
  fireEvent.change(input, { target: { value: "0.37" } });
  expect(screen.getByRole("slider")).toHaveValue("0.37");
  expect(screen.queryByRole("button", { name: "결과 적재 확정" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "검증·미리보기" }));
  expect(api.uploadDiscoTope).toHaveBeenLastCalledWith(1, expect.any(File), 0.37);
  fireEvent.change(screen.getByRole("slider"), { target: { value: "0.45" } });
  expect(input).toHaveValue(0.45);
  fireEvent.change(input, { target: { value: "" } });
  expect(screen.getByRole("button", { name: "검증·미리보기" })).toBeDisabled();
});
