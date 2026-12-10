import { useCallback, useSyncExternalStore } from "react";

/** 화면 폭처럼 CSS만으로 정할 수 없는 배치 결정을 위해 미디어 쿼리 결과를 구독한다. 지원하지 않는 환경은 false다. */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback((callback: () => void) => {
    const list = typeof window.matchMedia === "function" ? window.matchMedia(query) : null;
    list?.addEventListener("change", callback);
    return () => list?.removeEventListener("change", callback);
  }, [query]);
  return useSyncExternalStore(subscribe,
    () => typeof window.matchMedia === "function" ? window.matchMedia(query).matches : false,
    () => false);
}
