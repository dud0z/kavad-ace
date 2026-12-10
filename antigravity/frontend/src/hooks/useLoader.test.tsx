import { StrictMode } from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useLoader } from "./useLoader";
import { deferred } from "../test/fixtures";

describe("조회 상태", () => {
  it("실패를 표시하고 재시도 성공 시 오류를 지운다", async () => {
    const read = vi.fn().mockRejectedValueOnce(new Error("연결 실패")).mockResolvedValueOnce("복구 결과");
    const { result } = renderHook(() => useLoader(read, []));
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.error).toBe("연결 실패"));
    expect(result.current.data).toBeNull();
    await act(() => result.current.reload());
    expect(result.current).toMatchObject({ data: "복구 결과", error: null, loading: false });
  });

  it("늦게 도착한 이전 조건의 응답이 현재 결과를 덮어쓰지 않는다", async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    const read = vi.fn((id: number) => id === 1 ? first.promise : second.promise);
    const { result, rerender } = renderHook(({ id }) => useLoader(() => read(id), [id], { keepPreviousData: false }), { initialProps: { id: 1 } });
    await waitFor(() => expect(read).toHaveBeenCalledWith(1));
    rerender({ id: 2 });
    await waitFor(() => expect(read).toHaveBeenCalledWith(2));
    await act(async () => { second.resolve("두 번째 결과"); });
    await act(async () => { first.resolve("첫 번째 결과"); });
    expect(result.current.data).toBe("두 번째 결과");
  });

  it("필터를 바꾸는 즉시 이전 조건의 행을 숨긴다", async () => {
    const next = deferred<string>();
    const { result, rerender } = renderHook(({ id }) => useLoader(() => id === 1 ? Promise.resolve("이전 행") : next.promise, [id], { keepPreviousData: false }), { initialProps: { id: 1 } });
    await waitFor(() => expect(result.current.data).toBe("이전 행"));
    rerender({ id: 2 });
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(true);
    await act(async () => { next.resolve("현재 행"); });
    expect(result.current.data).toBe("현재 행");
  });

  it("같은 조건의 갱신 실패 시 마지막 성공 데이터와 오류를 함께 유지한다", async () => {
    const pending = deferred<string>();
    const read = vi.fn().mockResolvedValueOnce("저장된 정보").mockReturnValueOnce(pending.promise);
    const { result } = renderHook(() => useLoader(read, []));
    await waitFor(() => expect(result.current.data).toBe("저장된 정보"));
    act(() => { void result.current.reload(); });
    expect(result.current).toMatchObject({ data: "저장된 정보", loading: true });
    await act(async () => { pending.reject(new Error("서버 중단")); });
    expect(result.current).toMatchObject({ data: "저장된 정보", error: "서버 중단", loading: false });
  });

  it("StrictMode의 재마운트에서 초기 조회를 중복 실행하지 않는다", async () => {
    const read = vi.fn().mockResolvedValue("결과");
    const { result } = renderHook(() => useLoader(read, []), { wrapper: StrictMode });
    await waitFor(() => expect(result.current.data).toBe("결과"));
    expect(read).toHaveBeenCalledTimes(1);
  });
});
