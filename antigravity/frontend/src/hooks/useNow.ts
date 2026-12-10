import { useState } from "react";
import { usePolling } from "./usePolling";

/** 경과 시간 표시에 쓰는 현재 시각. 필요한 동안에만 주기적으로 갱신한다. */
export function useNow(intervalMs: number, enabled = true): number {
  const [now, setNow] = useState(Date.now);
  usePolling(() => setNow(Date.now()), intervalMs, enabled);
  return now;
}
