import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { findResidueRow, residueLabel, residueRowKey, rowResidueId, type ResidueId, type ResidueRow } from "../lib/residue-selection";

/** 선택과 필터를 분리하고, 자동 동기화는 표 내부만 스크롤한다. */
export function useResidueTable<T extends ResidueRow>(rows: T[], visible: T[], scope: string,
  shared?: { id: ResidueId | null; onChange: (id: ResidueId | null) => void }) {
  const [selection, setSelection] = useState<{ scope: string; key: string | null; id: ResidueId | null; source: "table" | "viewer" }>({ scope, key: null, id: null, source: "table" });
  const [hover, setHover] = useState<{ scope: string; id: ResidueId | null }>({ scope, id: null });
  const [notice, setNotice] = useState({ scope, text: "" });
  const [reveal, setReveal] = useState(0);
  const pending = useRef<"reveal" | "keyboard" | null>(null);
  const tableRef = useRef<HTMLDivElement>(null);
  const selectedButtonRef = useRef<HTMLButtonElement>(null);
  const id = shared ? shared.id : selection.scope === scope ? selection.id : null;
  const row = shared?.id ? findResidueRow(rows, shared.id)
    : selection.scope === scope && (!shared || selection.id === null) ? rows.find(item => residueRowKey(item) === selection.key) ?? null : null;
  const key = row ? residueRowKey(row) : null;
  const isVisible = key !== null && visible.some(item => residueRowKey(item) === key);

  const clear = () => {
    shared?.onChange(null);
    setSelection({ scope, key: null, id: null, source: "table" });
    setNotice({ scope, text: "선택을 해제했습니다. 필터와 시점은 유지합니다." });
  };
  const selectRow = (item: T, toggle = true) => {
    const nextKey = residueRowKey(item);
    if (toggle && key === nextKey) { clear(); return; }
    const next = rowResidueId(item);
    shared?.onChange(next);
    setSelection({ scope, key: nextKey, id: next, source: "table" });
    setNotice({ scope, text: next ? `${residueLabel(next)} 선택. 선택 부위 보기를 누르면 시점을 이동합니다.` : `잔기 ${item.pos}: 체인 정보가 없어 3D에 연결할 수 없습니다.` });
  };
  const selectFromViewer = (picked: ResidueId | null, toggle = true) => {
    if (!picked) { clear(); return; }
    const match = findResidueRow(rows, picked);
    const nextKey = match ? residueRowKey(match) : null;
    if (toggle && nextKey && nextKey === key) { clear(); return; }
    shared?.onChange(picked);
    setSelection({ scope, key: nextKey, id: picked, source: "viewer" });
    setNotice({ scope, text: match ? `${residueLabel(picked)} 선택. 필터와 시점을 유지했습니다.` : `${residueLabel(picked)}: 체인·원본 번호·삽입 코드가 유일하게 일치하는 표 행이 없습니다.` });
  };
  const revealRow = (resetFilters: () => void) => {
    if (!row) return;
    pending.current = "reveal";
    if (!isVisible) resetFilters();
    setReveal(value => value + 1);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, item: T) => {
    const current = visible.findIndex(value => residueRowKey(value) === residueRowKey(item));
    const index = event.key === "Home" ? 0 : event.key === "End" ? visible.length - 1
      : event.key === "ArrowDown" ? Math.min(current + 1, visible.length - 1)
        : event.key === "ArrowUp" ? Math.max(current - 1, 0) : null;
    if (index === null || !visible[index]) return;
    event.preventDefault();
    pending.current = "keyboard";
    selectRow(visible[index], false);
    setReveal(value => value + 1);
  };
  // 표가 정렬되거나 숨은 선택이 다시 보일 때에도 현재 행을 찾는다.
  const order = visible.map(residueRowKey).join("|");
  useEffect(() => {
    const button = selectedButtonRef.current;
    const container = tableRef.current;
    if (!isVisible || !button || !container) return;
    if (pending.current === "reveal") {
      button.scrollIntoView?.({ block: "center", inline: "nearest" });
      button.focus({ preventScroll: true });
    } else {
      // 차트·다른 모듈에서 전달된 선택도 표 안에서 보이게 한다. 페이지와 포커스는 유지한다.
      const bounds = container.getBoundingClientRect();
      const target = button.getBoundingClientRect();
      const header = container.querySelector("thead")?.getBoundingClientRect().height ?? 0;
      const top = Math.max(bounds.top + header, 0);
      const bottom = Math.min(bounds.bottom, window.innerHeight);
      // 표 일부가 화면 아래로 잘려 있어도 실제 보이는 영역의 가운데로 가져온다.
      if (target.top < top || target.bottom > bottom) {
        const center = bottom > top ? (top + bottom) / 2 : (bounds.top + header + bounds.bottom) / 2;
        container.scrollTop += (target.top + target.bottom) / 2 - center;
      }
      if (pending.current === "keyboard") button.focus({ preventScroll: true });
    }
    pending.current = null;
  }, [key, isVisible, order, reveal, selection.source]);

  return { row, id, key, isVisible, clear, selectRow, selectFromViewer, revealRow, onKeyDown, tableRef, selectedButtonRef,
    hoveredId: hover.scope === scope ? hover.id : null,
    setHovered: (value: ResidueId | null) => setHover({ scope, id: value }),
    notice: notice.scope === scope ? notice.text : "",
    tabIndex: (item: T) => (isVisible ? key === residueRowKey(item) : item === visible[0]) ? 0 : -1,
  };
}
