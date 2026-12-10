import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useActiveTabVisibility } from "./useActiveTabVisibility";

function Tabs({ active }: { active: string }) {
  const ref = useActiveTabVisibility(active);
  return <div ref={ref} role="tablist" aria-label="가로 단계">
    {["a", "b"].map(key => <button key={key} role="tab" aria-selected={active === key}>{key}</button>)}
  </div>;
}

it("선택·크기 변경 시 가려진 탭의 가로 위치만 조정하고 본문의 세로 위치는 유지한다", () => {
  const view = render(<Tabs active="a" />);
  const strip = screen.getByRole("tablist");
  const target = screen.getByRole("tab", { name: "b" });
  Object.defineProperties(strip, { clientWidth: { value: 200 }, scrollWidth: { value: 500 } });
  strip.scrollTop = 55;
  const bounds = (left: number, right: number) => ({ left, right, width: right - left, top: 0, bottom: 40, height: 40, x: left, y: 0, toJSON: () => ({}) });
  vi.spyOn(strip, "getBoundingClientRect").mockReturnValue(bounds(0, 200));
  const targetBounds = vi.spyOn(target, "getBoundingClientRect").mockReturnValue(bounds(260, 400));
  view.rerender(<Tabs active="b" />);
  expect(strip.scrollLeft).toBe(200);
  expect(strip.scrollTop).toBe(55);
  targetBounds.mockReturnValue(bounds(-40, 100));
  fireEvent(window, new Event("resize"));
  expect(strip.scrollLeft).toBe(160);
  expect(strip.scrollTop).toBe(55);
});
