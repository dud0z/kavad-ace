import { residueLabel, type ResidueId } from "../lib/residue-selection";
import { Badge, Button, HelpTooltip } from "./ui";

export function ResidueSelectionBar({ id, hasRow, hidden, notice, onReveal, onClear }: {
  id: ResidueId | null; hasRow: boolean; hidden: boolean; notice: string; onReveal: () => void; onClear: () => void;
}) {
  return <div className="flex min-h-12 min-w-0 shrink-0 flex-wrap items-center gap-2 rounded-lg border border-line bg-surface-subtle p-2 text-body-xs">
    {!id && !hasRow && <span>표의 행 또는 3D 잔기를 클릭해 연결하세요.</span>}
    {(id || hasRow) && <>
      <span className="font-medium text-fg">{id ? residueLabel(id) : "구조 좌표 미확인 · 표 행 선택됨"}</span>
      {hidden && <Badge tone="warning">현재 필터에 숨겨짐</Badge>}
      {id && !hasRow && <span className="text-fg-warning">좌표가 유일하게 일치하는 결과 행이 없습니다.</span>}
      <Button size="xs" variant="tertiary" disabled={!hasRow} onClick={onReveal}>{hidden ? "필터 해제하고 선택 행 보기" : "선택 행 보기"}</Button>
      <Button size="xs" variant="text" onClick={onClear}>선택 해제</Button>
    </>}
    <HelpTooltip compact label="표와 3D 선택" content={<>
      <p>위치 버튼·3D 잔기를 선택하세요. 표에서는 ↑↓·Home·End로 이동할 수 있습니다. 선택 부위 보기로 시점을 이동합니다.</p>
      {notice && <p className="mt-2">{notice}</p>}
    </>} />
    <span role="status" className="sr-only">{notice}</span>
  </div>;
}
