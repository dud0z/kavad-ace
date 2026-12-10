import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { InteractiveChart } from "./InteractiveChart";
import { RmsdChart, RmsfChart } from "./step3/MdCharts";
import { HostDistributionChart } from "./step1/HostDistributionChart";
import { VariationChart } from "./step1/VariationChart";
import { ExpandableSection, ExpandControl } from "./ui";
import { fitRange, zoomRange } from "../lib/chartViewport";
import type { HostDistributionResponse } from "../types";

const chart = (key = "first", onPick = vi.fn()) => <InteractiveChart title="검증 그래프" xLabel="시간 (ps)" yLabel="값 (Å)" xDomain={[0, 100]} yDomain={[0, 10]} dataKey={key} onPick={onPick}>
  {plot => <circle cx={plot.x(50)} cy={plot.y(5)} r={4} />}
</InteractiveChart>;
const range = () => screen.getByLabelText("검증 그래프 표시 범위").textContent;
const box = { x: 0, y: 0, left: 0, top: 0, right: 720, bottom: 230, width: 720, height: 230, toJSON() {} };

describe("공통 차트 탐색", () => {
  it("X·Y축을 독립 확대·이동하고 전체 범위와 데이터 변경으로 복원한다", async () => {
    const user = userEvent.setup(), view = render(chart());
    await user.selectOptions(screen.getByLabelText("검증 그래프 조절 축"), "x");
    await user.click(screen.getByRole("button", { name: "검증 그래프 확대" }));
    expect(range()).toBe("X 25–75 · Y 0–10");
    await user.click(screen.getByRole("button", { name: "검증 그래프 X축 큰 값으로 이동" }));
    expect(range()).toBe("X 37.5–87.5 · Y 0–10");
    await user.selectOptions(screen.getByLabelText("검증 그래프 조절 축"), "y");
    await user.click(screen.getByRole("button", { name: "검증 그래프 확대" }));
    expect(range()).toBe("X 37.5–87.5 · Y 2.5–7.5");
    await user.click(screen.getByRole("button", { name: "검증 그래프 Y축 큰 값으로 이동" }));
    expect(range()).toBe("X 37.5–87.5 · Y 3.75–8.75");
    view.rerender(chart("changed"));
    expect(range()).toBe("X 0–100 · Y 0–10");
    await user.click(screen.getByRole("button", { name: "검증 그래프 확대" }));
    await user.click(screen.getByRole("button", { name: "검증 그래프 전체 범위" }));
    expect(range()).toBe("X 0–100 · Y 0–10");
  });

  it("크게 보기와 모달 취소에서 축 범위를 유지하고 포커스를 복원한다", async () => {
    const user = userEvent.setup(); render(chart());
    await user.click(screen.getByRole("button", { name: "검증 그래프 확대" }));
    await user.click(screen.getByRole("button", { name: "검증 그래프 크게 보기" }));
    const dialog = screen.getByRole("dialog", { name: "검증 그래프 크게 보기" });
    expect(dialog).toContainElement(screen.getByRole("img", { name: "검증 그래프" }));
    expect(range()).toBe("X 25–75 · Y 2.5–7.5");
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getAllByRole("img", { name: "검증 그래프" })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "검증 그래프 크게 보기" })).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
  });

  it("일반 휠은 스크롤을 유지하고 Ctrl+휠·키보드로 확대·이동한다", () => {
    render(chart());
    const svg = screen.getByRole("img", { name: "검증 그래프" });
    vi.spyOn(svg, "getBoundingClientRect").mockReturnValue(box);
    fireEvent.wheel(svg, { clientX: 377, clientY: 103, deltaY: -100 });
    expect(range()).toBe("X 0–100 · Y 0–10");
    fireEvent.wheel(svg, { clientX: 377, clientY: 103, deltaY: -100, ctrlKey: true });
    expect(range()).toBe("X 10–90 · Y 1–9");
    fireEvent.keyDown(svg, { key: "+" });
    expect(range()).toBe("X 30–70 · Y 3–7");
    fireEvent.keyDown(svg, { key: "ArrowRight" });
    expect(range()).toBe("X 40–80 · Y 3–7");
    fireEvent.keyDown(svg, { key: "0" });
    expect(range()).toBe("X 0–100 · Y 0–10");
  });

  it("확장한 정렬 영역 안의 차트만 Escape로 닫는다", async () => {
    const user = userEvent.setup();
    render(<ExpandableSection title="정렬 영역"><ExpandControl />{chart()}</ExpandableSection>);
    await user.click(screen.getByRole("button", { name: "정렬 영역 확장" }));
    await user.click(screen.getByRole("button", { name: "검증 그래프 크게 보기" }));
    const dialog = screen.getByRole("dialog", { name: "검증 그래프 크게 보기" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    expect(screen.getByRole("dialog", { name: "정렬 영역" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("드래그 이동이 데이터 클릭으로 처리되지 않는다", () => {
    class TestPointerEvent extends MouseEvent {
      pointerId: number; pointerType: string;
      constructor(type: string, options: PointerEventInit) { super(type, options); this.pointerId = options.pointerId ?? 1; this.pointerType = options.pointerType ?? "mouse"; }
    }
    vi.stubGlobal("PointerEvent", TestPointerEvent);
    const onPick = vi.fn(); render(chart("drag", onPick));
    const svg = screen.getByRole("img", { name: "검증 그래프" });
    vi.spyOn(svg, "getBoundingClientRect").mockReturnValue(box);
    fireEvent.keyDown(svg, { key: "+" });
    fireEvent.pointerDown(svg, { button: 0, clientX: 377, clientY: 103, pointerId: 1 });
    fireEvent.pointerMove(svg, { clientX: 440, clientY: 103, pointerId: 1 });
    fireEvent.pointerUp(svg, { pointerId: 1 });
    fireEvent.click(svg, { clientX: 440, clientY: 103 });
    expect(onPick).not.toHaveBeenCalled();
    expect(range()).not.toBe("X 25–75 · Y 2.5–7.5");
    fireEvent.pointerDown(svg, { button: 0, clientX: 377, clientY: 103, pointerId: 2 });
    fireEvent.pointerUp(svg, { pointerId: 2 });
    fireEvent.click(svg, { clientX: 377, clientY: 103 });
    expect(onPick).toHaveBeenCalledOnce();
  });

  it("반복 확대·이동에서도 범위가 유한하고 전체 경계를 벗어나지 않는다", () => {
    let range: readonly [number, number] = [0, 100];
    for (let index = 0; index < 1000; index++) range = zoomRange(range, [0, 100], 0.5, 100);
    expect(range[0]).toBeGreaterThanOrEqual(0);
    expect(range[1]).toBeLessThanOrEqual(100);
    expect(range[1]).toBeGreaterThan(range[0]);
    expect(fitRange([-20, 30], [0, 100])).toEqual([0, 50]);
    expect(zoomRange(range, [0, 100], 1e12)).toEqual([0, 100]);
  });
});

it("RMSF 확대 후 원본 체인·삽입 코드 선택과 화면 밖 선택 찾기를 유지한다", async () => {
  const user = userEvent.setup(), onSelect = vi.fn();
  const residues = [{ chain: "A", residue_number: 42, insertion_code: "", residue: "G", rmsf_angstrom: 0 },
    { chain: "A", residue_number: 42, insertion_code: "B", residue: "P", rmsf_angstrom: 2 },
    { chain: "B", residue_number: 42, insertion_code: "", residue: "M", rmsf_angstrom: 1 }];
  render(<RmsfChart residues={residues} selected={{ chainId: "B", residueNumber: 42, insertionCode: "" }} onSelect={onSelect} />);
  await user.selectOptions(screen.getByLabelText("잔기별 RMSF 그래프 조절 축"), "x");
  await user.click(screen.getByRole("button", { name: "잔기별 RMSF 그래프 확대" }));
  await user.click(screen.getByRole("button", { name: "체인 A · 잔기 42B RMSF 2.00 Å 선택" }));
  expect(onSelect).toHaveBeenLastCalledWith({ chainId: "A", residueNumber: 42, insertionCode: "B" });
  await user.click(screen.getByRole("button", { name: "선택 값 보기" }));
  expect(screen.getByRole("button", { name: "체인 B · 잔기 42 RMSF 1.00 Å 선택" })).toHaveAttribute("aria-pressed", "true");
});

it("단일·0값 RMSD도 유한한 좌표와 정확한 프레임 값을 유지한다", () => {
  render(<RmsdChart series={[{ time_ps: 0, rmsd_angstrom: 0 }]} />);
  const svg = screen.getByRole("img", { name: "시간별 RMSD 그래프" });
  fireEvent.keyDown(svg, { key: "+" });
  expect(svg.outerHTML).not.toMatch(/NaN|Infinity/);
  fireEvent.focus(screen.getByLabelText("RMSD 프레임"));
  expect(screen.getByText("0 ps / 0 ns · Backbone RMSD 0 Å")).toBeInTheDocument();
});

it("숙주 차트는 0건·새 카테고리를 포함하고 사용자가 정렬·표시를 바꿀 수 있다", async () => {
  const user = userEvent.setup();
  render(<HostDistributionChart data={{ categories: ["A", "B"], distribution: [{ category: "A", count: 3, percentage: 75 }, { category: "C", count: 1, percentage: 25 }] } as HostDistributionResponse} />);
  const svg = screen.getByRole("img", { name: "숙주 분포 그래프" });
  expect(within(svg).getByLabelText("B 0건 0%")).toBeInTheDocument();
  expect(within(svg).getByLabelText("C 1건 25%")).toBeInTheDocument();
  await user.click(screen.getByLabelText("0건 포함"));
  expect(within(svg).queryByLabelText("B 0건 0%")).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("분포 정렬"), "asc");
  expect(within(svg).getByLabelText("C 1건 25%")).toBeInTheDocument();
  await user.click(screen.getByText("분포 값 보기 (2개)"));
  expect(within(screen.getByRole("table", { name: "숙주 분포 값" })).getByRole("cell", { name: "25%" })).toBeInTheDocument();
});

it("정렬 차트 확대 상태에서 클릭한 실제 MSA 열을 전달한다", () => {
  const onPick = vi.fn(); render(<VariationChart variable={Array.from({ length: 101 }, (_, index) => index % 2 === 0)} start={0} end={80} onPick={onPick} />);
  const svg = screen.getByRole("img", { name: "정렬 변이 개요 그래프" });
  vi.spyOn(svg, "getBoundingClientRect").mockReturnValue(box);
  fireEvent.keyDown(svg, { key: "+" });
  fireEvent.keyDown(svg, { key: "ArrowRight" });
  fireEvent.click(svg, { clientX: 377, clientY: 103 });
  expect(onPick).toHaveBeenLastCalledWith(63);
});
