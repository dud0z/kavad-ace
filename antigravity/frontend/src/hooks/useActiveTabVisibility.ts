import { useEffect, useRef } from "react";

/** 좁은 화면·저장된 탭 복원에서도 현재 단계가 가로 탐색 영역 밖에 숨지 않게 한다. */
export function useActiveTabVisibility(activeKey: string) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const strip = ref.current;
    if (!strip) return;
    const reveal = () => {
      const selected = strip.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
      const item = selected?.closest<HTMLElement>('[role="presentation"]') ?? selected;
      if (!item || strip.scrollWidth <= strip.clientWidth) return;
      const bounds = strip.getBoundingClientRect();
      const active = item.getBoundingClientRect();
      // 가로 위치만 조정한다. 사용자가 보고 있던 본문의 세로 스크롤은 유지한다.
      if (active.left < bounds.left) strip.scrollLeft += active.left - bounds.left;
      else if (active.right > bounds.right) strip.scrollLeft += active.right - bounds.right;
    };
    reveal();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(reveal);
    observer?.observe(strip);
    window.addEventListener("resize", reveal);
    return () => { observer?.disconnect(); window.removeEventListener("resize", reveal); };
  }, [activeKey]);
  return ref;
}
