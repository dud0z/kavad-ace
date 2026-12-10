import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ProteinViewer3D } from "./ProteinViewer3D";

// WebGL·구조 파싱 없이 현재 Mol* 연결 계약과 화면 상태만 검증한다.
const { viewer, createViewer } = vi.hoisted(() => ({
  viewer: {
    load: vi.fn(async (_text: string, _format: string, _style: object) => {}),
    setStyle: vi.fn(async (_style: object) => {}),
    focusResidue: vi.fn(),
    resize: vi.fn(), reset: vi.fn(), dispose: vi.fn(),
  },
  createViewer: vi.fn(),
}));
vi.mock("../../lib/molstar-viewer", () => ({ createMolstarViewer: createViewer }));

beforeEach(() => {
  vi.clearAllMocks();
  createViewer.mockResolvedValue(viewer);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, text: async () => "뷰어 계약 검증용 문자열" }));
});

it("체인·삽입 코드를 포함한 식별자로만 Mol*에 강조·선택을 전달한다", async () => {
  const residue = { chainId: "B", residueNumber: 7, insertionCode: "A", modelIndex: 0, labelChainId: "X" };
  const select = vi.fn();
  const { unmount } = render(<ProteinViewer3D structureId={7} pdbId="표시 검증" format="cif"
    highlightResidueIds={[residue]} selectedResidueId={residue} onResidueSelect={select} />);

  await waitFor(() => expect(viewer.load).toHaveBeenCalledOnce());
  expect(viewer.load).toHaveBeenCalledWith("뷰어 계약 검증용 문자열", "cif", expect.objectContaining({
    highlightResidueIds: [residue], selectedResidueId: residue,
  }));
  expect(viewer.load.mock.calls[0][2]).not.toHaveProperty("highlightResidues");
  createViewer.mock.calls[0][2](residue);
  expect(select).toHaveBeenCalledWith(residue);

  fireEvent.click(screen.getByRole("button", { name: "막대" }));
  await waitFor(() => expect(viewer.setStyle).toHaveBeenLastCalledWith(expect.objectContaining({
    mode: "stick", highlightResidueIds: [residue], selectedResidueId: residue,
  })));
  expect(viewer.focusResidue).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "선택 부위 보기" }));
  expect(viewer.focusResidue).toHaveBeenCalledWith(residue);
  fireEvent.click(screen.getByRole("button", { name: "시점 초기화" }));
  expect(viewer.reset).toHaveBeenCalledOnce();
  unmount();
  expect(viewer.dispose).toHaveBeenCalledOnce();
});

it("새 식별자와 강조 해제는 구조 파일을 다시 불러오지 않고 전달한다", async () => {
  const first = { chainId: "A", residueNumber: 7, insertionCode: "" };
  const second = { chainId: "B", residueNumber: 7, insertionCode: "" };
  const { rerender } = render(<ProteinViewer3D structureId={7} pdbId="표시 검증" highlightResidueIds={[first]} />);
  await waitFor(() => expect(viewer.load).toHaveBeenCalledOnce());
  rerender(<ProteinViewer3D structureId={7} pdbId="표시 검증" highlightResidueIds={[second]} />);
  await waitFor(() => expect(viewer.setStyle).toHaveBeenLastCalledWith(expect.objectContaining({ highlightResidueIds: [second] })));
  rerender(<ProteinViewer3D structureId={7} pdbId="표시 검증" highlightResidueIds={[]} selectedResidueId={null} />);
  await waitFor(() => expect(viewer.setStyle).toHaveBeenLastCalledWith(expect.objectContaining({ highlightResidueIds: [], selectedResidueId: null })));
  expect(viewer.load).toHaveBeenCalledOnce();
});

it("선택 좌표가 구조에서 유일하지 않으면 시점 이동 실패를 설명한다", async () => {
  viewer.focusResidue.mockReturnValue(false);
  const first = { chainId: "A", residueNumber: 42, insertionCode: "C" };
  const { rerender } = render(<ProteinViewer3D structureId={7} pdbId="표시 검증" selectedResidueId={first} />);
  await waitFor(() => expect(screen.getByRole("button", { name: "선택 부위 보기" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "선택 부위 보기" }));
  expect(screen.getByRole("status")).toHaveTextContent("좌표가 유일하게 일치하는 잔기가 없어");
  rerender(<ProteinViewer3D structureId={7} pdbId="표시 검증" selectedResidueId={{ ...first, chainId: "B" }} />);
  expect(screen.queryByText(/시점을 이동하지 않았습니다/)).not.toBeInTheDocument();
});
