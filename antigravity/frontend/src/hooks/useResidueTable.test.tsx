import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useResidueTable } from "./useResidueTable";
import { type ResidueId } from "../lib/residue-selection";

// 실제 레이아웃 측정값을 대신해 표 내부 스크롤·포커스 계약을 검증한다.
it("다른 모듈·차트에서 전달된 선택을 표 안으로 스크롤하며 포커스를 빼앗지 않는다", () => {
  const rows = [{ pos: 42, chain_id: "A", insertion_code: "" }, { pos: 42, chain_id: "B", insertion_code: "C" }];
  function Harness() {
    const [id, onChange] = useState<ResidueId | null>(null);
    const table = useResidueTable(rows, rows, "구조-1", { id, onChange });
    const { tableRef, selectedButtonRef } = table;
    return <><button onClick={() => onChange({ chainId: "B", residueNumber: 42, insertionCode: "C" })}>외부 선택</button>
      <div ref={tableRef} data-testid="scroll"><table><thead><tr><th>좌표</th></tr></thead><tbody>
        {rows.map(row => <tr key={row.chain_id}><td><button ref={table.row === row ? selectedButtonRef : undefined}
          aria-pressed={table.row === row}>{row.chain_id}</button></td></tr>)}
      </tbody></table></div></>;
  }
  render(<Harness />);
  const container = screen.getByTestId("scroll");
  const target = screen.getByRole("button", { name: "B" });
  vi.spyOn(container, "getBoundingClientRect").mockReturnValue({ top: 100, bottom: 300 } as DOMRect);
  vi.spyOn(container.querySelector("thead")!, "getBoundingClientRect").mockReturnValue({ height: 30 } as DOMRect);
  vi.spyOn(target, "getBoundingClientRect").mockReturnValue({ top: 580, bottom: 610 } as DOMRect);
  const external = screen.getByRole("button", { name: "외부 선택" });
  external.focus(); fireEvent.click(external);
  expect(target).toHaveAttribute("aria-pressed", "true");
  expect(container.scrollTop).toBe(380);
  expect(external).toHaveFocus();
  expect(screen.getByRole("button", { name: "A" })).toHaveAttribute("aria-pressed", "false");
});
