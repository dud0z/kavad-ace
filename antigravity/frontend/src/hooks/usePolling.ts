import { useEffect, useRef } from "react";

/**
 * 주기적으로 callback 실행. 탭이 숨겨져 있으면 쉬고, 다시 보이면 즉시 1회 실행한다.
 * callback 은 ref 로 보관하므로 매 렌더마다 interval 이 재설정되지 않는다.
 */
export function usePolling(callback: () => void | Promise<void>, intervalMs: number, enabled = true, { immediate = true } = {}) {
  const saved = useRef(callback);
  const inFlight = useRef(false);
  useEffect(() => {
    saved.current = callback;
  }, [callback]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timer: number | undefined;

    const schedule = () => {
      window.clearTimeout(timer);
      if (!cancelled && document.visibilityState === "visible") timer = window.setTimeout(tick, intervalMs);
    };

    const tick = async () => {
      if (cancelled) return;
      if (inFlight.current) {
        schedule();
        return;
      }
      if (document.visibilityState === "visible") {
        inFlight.current = true;
        try {
          await saved.current();
        } catch {
          /* 개별 호출 실패는 다음 주기에 재시도 */
        } finally {
          inFlight.current = false;
        }
      }
      schedule();
    };
    const onVisible = () => {
      window.clearTimeout(timer);
      if (document.visibilityState === "visible") void tick();
    };

    if (immediate) void Promise.resolve().then(tick);
    else schedule();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, enabled, immediate]);
}
