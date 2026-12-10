import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { usePolling } from "./usePolling";
import { deferred } from "../test/fixtures";

function visible() {
  vi.useFakeTimers();
  return vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
}

describe("상태 폴링", () => {
  it("화면 표시 이벤트가 반복돼도 처리 중인 요청을 중복 실행하지 않는다", async () => {
    visible();
    const pending = deferred<void>();
    const read = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(undefined);
    renderHook(() => usePolling(read, 1000));
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(read).toHaveBeenCalledTimes(1);
    await act(async () => { pending.resolve(); });
    expect(vi.getTimerCount()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("숨긴 화면의 폴링을 멈추고 다시 보이면 조회한다", async () => {
    const visibility = visible();
    const read = vi.fn().mockResolvedValue(undefined);
    renderHook(() => usePolling(read, 1000));
    await act(async () => {});
    visibility.mockReturnValue("hidden");
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(read).toHaveBeenCalledTimes(1);
    visibility.mockReturnValue("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("주기 변경 중에도 이전 요청을 겹쳐 실행하지 않고 해제 후 멈춘다", async () => {
    visible();
    const pending = deferred<void>();
    const read = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(undefined);
    const { rerender, unmount } = renderHook(({ interval }) => usePolling(read, interval), { initialProps: { interval: 1000 } });
    rerender({ interval: 500 });
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(read).toHaveBeenCalledTimes(1);
    await act(async () => { pending.resolve(); });
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(read).toHaveBeenCalledTimes(2);
    unmount();
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(read).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("실패 후 다음 주기에 다시 조회하고 최초 호출을 미룰 수 있다", async () => {
    visible();
    const read = vi.fn().mockRejectedValueOnce(new Error("일시 오류")).mockResolvedValue(undefined);
    renderHook(() => usePolling(read, 1000, true, { immediate: false }));
    expect(read).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(read).toHaveBeenCalledTimes(2);
  });
});
