import { useRef, type KeyboardEvent } from "react";

/**
 * KRDS·WAI-ARIA 탭 키보드 패턴: 좌우(상하) 화살표·Home·End로 탭 이동과 동시에 선택.
 * 선택된 탭만 Tab 순서에 두고(roving tabindex) 나머지는 tabIndex=-1로 둔다.
 */
export function useRovingTabs<K>(keys: K[], onSelect: (key: K) => void) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKeyDown = (e: KeyboardEvent, idx: number) => {
    const last = keys.length - 1;
    const next = e.key === "ArrowRight" || e.key === "ArrowDown" ? (idx === last ? 0 : idx + 1)
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (idx === 0 ? last : idx - 1)
        : e.key === "Home" ? 0 : e.key === "End" ? last : null;
    if (next === null) return;
    e.preventDefault();
    refs.current[next]?.focus();
    onSelect(keys[next]);
  };
  const setRef = (idx: number) => (el: HTMLButtonElement | null) => { refs.current[idx] = el; };
  return { onKeyDown, setRef };
}
