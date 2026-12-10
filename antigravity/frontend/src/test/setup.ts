import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom은 네이티브 모달 표시를 구현하지 않으므로 테스트에서 열림 상태만 제공한다.
Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
  configurable: true,
  value() { this.setAttribute("open", ""); },
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
});
