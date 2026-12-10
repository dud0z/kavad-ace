import { useSyncExternalStore } from "react";

const NAVIGATED = "kavad:navigated";
function assertInternal(path: string) {
  if (!path.startsWith("/") || path.startsWith("//")) throw new Error("앱 내부 경로만 이동할 수 있습니다.");
}
export function navigate(path: string) {
  assertInternal(path);
  window.history.pushState(null, "", path);
  window.dispatchEvent(new Event(NAVIGATED));
}
/** 이력을 늘리지 않고 현재 주소를 바로잡는다. 기존 history.state는 유지한다. */
export function replaceLocation(path: string) {
  assertInternal(path);
  window.history.replaceState(window.history.state, "", path);
  window.dispatchEvent(new Event(NAVIGATED));
}
const subscribe = (callback: () => void) => {
  window.addEventListener("popstate", callback);
  window.addEventListener(NAVIGATED, callback);
  return () => { window.removeEventListener("popstate", callback); window.removeEventListener(NAVIGATED, callback); };
};
export function useAppPath() { return useSyncExternalStore(subscribe, () => window.location.pathname); }

export function useAppSearch() { return useSyncExternalStore(subscribe, () => window.location.search); }

/** 경로와 쿼리를 함께 구독한다. 뒤로·앞으로 이동도 같은 값으로 전달된다. */
export function useAppLocation() { return useSyncExternalStore(subscribe, () => `${window.location.pathname}${window.location.search}`); }
