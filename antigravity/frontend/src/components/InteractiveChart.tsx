import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Maximize2, Minimize2, Minus, Plus, RotateCcw } from "lucide-react";
import { chartNumber, moveRange, revealRange, zoomRange, type ChartRange, type ChartView } from "../lib/chartViewport";
import { inputClass } from "../lib/styles";
import { Button, Modal } from "./ui";

export interface ChartPlot {
  x: (value: number) => number;
  y: (value: number) => number;
  view: ChartView;
  left: number; right: number; top: number; bottom: number;
  reveal: (x: number, y: number) => void;
  visible: (x: number, y: number) => boolean;
}

interface Props {
  title: string; xLabel: string; yLabel: string;
  xDomain: ChartRange; yDomain: ChartRange;
  dataKey?: string; role?: "img" | "group";
  formatX?: (value: number) => string; formatY?: (value: number) => string;
  xTicks?: number[]; yTicks?: number[];
  integerX?: boolean;
  height?: number; leftMargin?: number;
  onInspect?: (x: number, y: number) => void;
  onPick?: (x: number, y: number) => void;
  selectedPoint?: { x: number; y: number } | null;
  children: (plot: ChartPlot) => ReactNode;
  footer?: ReactNode;
}

/** 실제 좌표 범위를 변경한다. 축 글자 크기와 원본 데이터·선택 상태는 확대 중에도 유지한다. */
export function InteractiveChart({ title, xLabel, yLabel, xDomain, yDomain, dataKey = "", role = "img",
  formatX = chartNumber, formatY = chartNumber, xTicks, yTicks, integerX = false, height = 230, leftMargin = 58,
  onInspect, onPick, selectedPoint, children, footer }: Props) {
  const [expanded, setExpanded] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const wasExpanded = useRef(false);
  const svg = useRef<SVGSVGElement>(null);
  const clipId = useId();
  const [size, setSize] = useState({ width: 720, height });
  const [axis, setAxis] = useState<"xy" | "x" | "y">("xy");
  const [moveTouch, setMoveTouch] = useState(false);
  const [grid, setGrid] = useState(true);
  const full = { x: xDomain, y: yDomain };
  const identity = JSON.stringify([dataKey, xDomain, yDomain]);
  const [saved, setSaved] = useState({ identity, view: full });
  const view = saved.identity === identity ? saved.view : full;
  const update = (next: ChartView) => setSaved({ identity, view: next });
  const reset = () => update(full);
  const width = size.width, h = expanded ? size.height : height;
  const left = Math.min(leftMargin, width * 0.42), right = width - 24, top = 24, bottom = h - 48;
  const plotW = right - left, plotH = bottom - top;
  const x = (value: number) => left + (value - view.x[0]) / (view.x[1] - view.x[0]) * plotW;
  const y = (value: number) => bottom - (value - view.y[0]) / (view.y[1] - view.y[0]) * plotH;
  const visible = (px: number, py: number) => px >= view.x[0] && px <= view.x[1] && py >= view.y[0] && py <= view.y[1];
  const reveal = (px: number, py: number) => update({ x: revealRange(view.x, full.x, px), y: revealRange(view.y, full.y, py) });
  const zoom = (factor: number, px?: number, py?: number) => update({
    x: axis === "y" ? view.x : zoomRange(view.x, full.x, factor, px),
    y: axis === "x" ? view.y : zoomRange(view.y, full.y, factor, py),
  });
  const pan = (dx: number, dy: number) => update({
    x: moveRange(view.x, full.x, dx * (view.x[1] - view.x[0])),
    y: moveRange(view.y, full.y, dy * (view.y[1] - view.y[0])),
  });
  const location = (clientX: number, clientY: number) => {
    const box = svg.current?.getBoundingClientRect();
    if (!box?.width || !box.height) return null;
    const px = (clientX - box.left) / box.width * width, py = (clientY - box.top) / box.height * h;
    return { px, py, x: view.x[0] + (px - left) / plotW * (view.x[1] - view.x[0]),
      y: view.y[1] - (py - top) / plotH * (view.y[1] - view.y[0]), inside: px >= left && px <= right && py >= top && py <= bottom };
  };
  const drag = useRef<{ id: number; x: number; y: number; view: ChartView; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const wheel = useRef<(event: WheelEvent) => void>(() => {});
  useEffect(() => {
    if (wasExpanded.current && !expanded) buttonRef.current?.focus();
    wasExpanded.current = expanded;
  }, [expanded]);
  useEffect(() => {
    const element = svg.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(entries => {
      const measured = entries[0]?.contentRect;
      if (measured?.width > 0) setSize({ width: Math.max(200, Math.round(measured.width)), height: Math.max(230, Math.round(measured.height || height)) });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [height, expanded]);
  useEffect(() => {
    wheel.current = event => {
      if (!event.ctrlKey && !event.metaKey) return;
      const at = location(event.clientX, event.clientY);
      if (!at?.inside) return;
      event.preventDefault();
      zoom(event.deltaY < 0 ? 0.8 : 1.25, at.x, at.y);
    };
  });
  useEffect(() => {
    const element = svg.current;
    const handler = (event: WheelEvent) => wheel.current(event);
    element?.addEventListener("wheel", handler, { passive: false });
    return () => element?.removeEventListener("wheel", handler);
  }, [expanded]);
  const ticks = (range: ChartRange, count: number) => Array.from({ length: count + 1 }, (_, index) => range[0] + (range[1] - range[0]) * index / count);
  const tickCount = width < 480 ? 2 : 4;
  const integerStep = Math.max(1, Math.ceil((view.x[1] - view.x[0]) / tickCount));
  const integerTicks = Array.from({ length: tickCount + 1 }, (_, index) => Math.ceil(view.x[0] / integerStep) * integerStep + index * integerStep);
  const xt = (xTicks ?? (integerX ? integerTicks : ticks(view.x, tickCount))).filter(value => value >= view.x[0] && value <= view.x[1]);
  const yt = (yTicks ?? ticks(view.y, 4)).filter(value => value >= view.y[0] && value <= view.y[1]);
  const iconButton = (label: string, icon: ReactNode, action: () => void) => <Button size="xs" variant="tertiary" className="!min-w-8 px-2" aria-label={`${title} ${label}`} title={label} icon={icon} onClick={action} />;

  const content = <>
    <div role="group" aria-label={`${title} 차트 도구`} className="my-2 flex shrink-0 flex-wrap items-center gap-1.5 text-body-xs">
      <label className="flex items-center gap-1">조절 축<select aria-label={`${title} 조절 축`} className={`${inputClass} !h-8 !min-h-8 !px-2 text-body-xs`} value={axis} onChange={event => setAxis(event.target.value as typeof axis)}>
        <option value="xy">X·Y축</option><option value="x">X축</option><option value="y">Y축</option>
      </select></label>
      {iconButton("확대", <Plus />, () => zoom(0.5))}{iconButton("축소", <Minus />, () => zoom(2))}
      {iconButton("X축 작은 값으로 이동", <ArrowLeft />, () => pan(-0.25, 0))}{iconButton("X축 큰 값으로 이동", <ArrowRight />, () => pan(0.25, 0))}
      {iconButton("Y축 큰 값으로 이동", <ArrowUp />, () => pan(0, 0.25))}{iconButton("Y축 작은 값으로 이동", <ArrowDown />, () => pan(0, -0.25))}
      <Button size="xs" variant="tertiary" icon={<RotateCcw />} onClick={reset} aria-label={`${title} 전체 범위`}>전체 범위</Button>
      <Button ref={buttonRef} size="xs" variant="tertiary" icon={expanded ? <Minimize2 /> : <Maximize2 />} aria-expanded={expanded}
        aria-label={`${title} ${expanded ? "크게 보기 닫기" : "크게 보기"}`} onClick={() => setExpanded(!expanded)}>{expanded ? "닫기" : "크게 보기"}</Button>
    </div>
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 text-body-xs text-fg-subtle">
      <label><input type="checkbox" checked={grid} onChange={event => setGrid(event.target.checked)} /> 눈금선</label>
      <label><input type="checkbox" checked={moveTouch} onChange={event => setMoveTouch(event.target.checked)} /> 터치로 이동</label>
      <span>드래그 이동 · Ctrl/⌘+휠 확대 · 키보드 ± / 방향키 / 0</span>
      {selectedPoint && !visible(selectedPoint.x, selectedPoint.y) && <Button size="xs" variant="text" onClick={() => reveal(selectedPoint.x, selectedPoint.y)}>선택 값 보기</Button>}
    </div>
    <svg ref={svg} viewBox={`0 0 ${width} ${h}`} role={role} aria-label={title} tabIndex={0}
      className="block w-full shrink-0 select-none text-primary-60 focus-visible:outline-2 focus-visible:outline-focus"
      style={{ height: expanded ? "max(230px, calc(100dvh - 300px))" : height, touchAction: moveTouch ? "none" : "pan-y", cursor: moveTouch ? "grab" : "crosshair" }}
      onPointerDown={event => {
        suppressClick.current = false;
        if (event.button !== 0 || (event.pointerType === "touch" && !moveTouch) || !location(event.clientX, event.clientY)?.inside) return;
        drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, view, moved: false };
      }}
      onPointerMove={event => {
        const current = drag.current;
        if (current && current.id === event.pointerId) {
          const dx = event.clientX - current.x, dy = event.clientY - current.y;
          if (!current.moved && Math.hypot(dx, dy) < 4) return;
          current.moved = true; suppressClick.current = true;
          event.currentTarget.setPointerCapture?.(event.pointerId);
          const box = event.currentTarget.getBoundingClientRect();
          update({ x: axis === "y" ? current.view.x : moveRange(current.view.x, full.x, -dx / box.width * width / plotW * (current.view.x[1] - current.view.x[0])),
            y: axis === "x" ? current.view.y : moveRange(current.view.y, full.y, dy / box.height * h / plotH * (current.view.y[1] - current.view.y[0])) });
        } else {
          const at = location(event.clientX, event.clientY);
          if (at?.inside) onInspect?.(at.x, at.y);
        }
      }}
      onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; suppressClick.current = true; }}
      onLostPointerCapture={() => { drag.current = null; }}
      onClickCapture={event => { if (suppressClick.current) { event.preventDefault(); event.stopPropagation(); suppressClick.current = false; } }}
      onClick={event => { const at = location(event.clientX, event.clientY); if (at?.inside) { onInspect?.(at.x, at.y); onPick?.(at.x, at.y); } }}
      onKeyDown={event => {
        if (event.target !== event.currentTarget) return;
        const actions: Record<string, () => void> = { "+": () => zoom(0.5), "=": () => zoom(0.5), "-": () => zoom(2), "0": reset,
          ArrowLeft: () => pan(-0.25, 0), ArrowRight: () => pan(0.25, 0), ArrowUp: () => pan(0, 0.25), ArrowDown: () => pan(0, -0.25) };
        if (actions[event.key]) { event.preventDefault(); actions[event.key](); }
      }}>
      <title>{title} · {xLabel} · {yLabel}</title>
      <desc>축 조절 도구 또는 드래그로 표시 범위를 변경합니다. 전체 범위 버튼이나 0 키로 복원합니다.</desc>
      <defs><clipPath id={clipId}><rect x={left - 3} y={top - 3} width={plotW + 6} height={plotH + 6} /></clipPath></defs>
      <g fontSize={12} fill="currentColor" className="text-fg-subtle">
        {yt.map(value => <g key={value}>{grid && <line x1={left} x2={right} y1={y(value)} y2={y(value)} stroke="currentColor" opacity={0.15} />}
          <text x={left - 8} y={y(value) + 4} textAnchor="end"><title>{formatY(value)}</title>{formatY(value)}</text></g>)}
        {xt.map(value => <g key={value}>{grid && <line x1={x(value)} x2={x(value)} y1={top} y2={bottom} stroke="currentColor" opacity={0.1} />}
          <text x={x(value)} y={h - 28} textAnchor="middle">{formatX(value)}</text></g>)}
        <text x={left} y={13}>{yLabel}</text><text x={(left + right) / 2} y={h - 7} textAnchor="middle">{xLabel}</text>
      </g>
      <g clipPath={`url(#${clipId})`}>{children({ x, y, view, left, right, top, bottom, reveal, visible })}</g>
    </svg>
    <p className="my-1 shrink-0 text-body-xs text-fg-subtle" aria-label={`${title} 표시 범위`}>
      X {formatX(view.x[0])}–{formatX(view.x[1])} · Y {formatY(view.y[0])}–{formatY(view.y[1])}
    </p>
    {footer}
  </>;
  return expanded ? <Modal title={`${title} 크게 보기`} size="full" onClose={() => setExpanded(false)}>{content}</Modal> : <div className="min-w-0">{content}</div>;
}
