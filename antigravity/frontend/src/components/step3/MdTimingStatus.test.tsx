import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MdTimingStatus } from "./MdTimingStatus";

afterEach(() => vi.useRealTimers());
const updatedAt = "2026-11-06T12:00:00Z";
const estimate = { status: "estimated", estimated_finish_at: "2026-11-06T12:05:00Z", steps_per_second: 1000 };

it("실측 종료 시각과 잔여 시간을 표시하고 오래된 보고는 추정값을 숨긴다", async () => {
  vi.useFakeTimers(); vi.setSystemTime(new Date(updatedAt));
  render(<MdTimingStatus estimate={estimate} updatedAt={updatedAt} mock={false} />);
  expect(screen.getByText(/약 5분 남음/)).toBeVisible();
  expect(screen.getByText("실측 속도: 1,000 steps/s")).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(31_000));
  expect(screen.getByText("예상 종료 시각: 진행 정보 갱신 후 다시 계산합니다.")).toBeVisible();
  expect(screen.queryByText(/남음/)).not.toBeInTheDocument();
});

it("Mock·측정 전·후처리에 임의의 종료 시각을 표시하지 않는다", () => {
  vi.useFakeTimers(); vi.setSystemTime(new Date(updatedAt));
  const view = render(<MdTimingStatus estimate={estimate} updatedAt={updatedAt} mock />);
  expect(screen.getByText(/샘플 데이터는 추정하지 않습니다/)).toBeVisible();
  view.rerender(<MdTimingStatus estimate={{ status: "measuring" }} updatedAt={updatedAt} mock={false} />);
  expect(screen.getByText(/실제 처리 속도를 측정하는 중/)).toBeVisible();
  view.rerender(<MdTimingStatus estimate={{ status: "postprocessing" }} updatedAt={updatedAt} mock={false} />);
  expect(screen.getByText(/궤적 분석·결과 저장 중/)).toBeVisible();
});
