import { useState } from "react";
import { InteractiveChart } from "../InteractiveChart";

export function VariationChart({ variable, start, end, onPick }: {
  variable: boolean[]; start: number; end: number; onPick: (column: number) => void;
}) {
  const [hover, setHover] = useState<number | null>(null);
  if (!variable.length) return null;
  const inspect = (value: number) => Math.max(0, Math.min(variable.length - 1, Math.round(value) - 1));
  return <InteractiveChart title="정렬 변이 개요 그래프" xLabel="MSA 열 번호" yLabel="참조 대비 변이 여부"
    xDomain={[1, Math.max(2, variable.length)]} yDomain={[0, 1.1]} yTicks={[0, 1]} integerX xTicks={variable.length === 1 ? [1] : undefined}
    formatY={value => value === 0 ? "동일" : value === 1 ? "변이" : value.toFixed(2)} dataKey={String(variable.length)}
    onInspect={value => setHover(inspect(value))} onPick={value => onPick(inspect(value))}
    selectedPoint={{ x: start + 1, y: variable[start] ? 1 : 0 }}
    footer={<p className="my-2 text-body-xs">{hover === null ? "열을 클릭하면 해당 정렬 구간으로 이동합니다." : `MSA 열 ${hover + 1} · ${variable[hover] ? "참조와 다른 잔기 있음" : "참조와 다른 잔기 없음"}`} · 표 구간 {start + 1}–{end}</p>}>
    {plot => <>
      <rect x={plot.x(start + 1)} y={plot.top} width={Math.max(1, plot.x(end) - plot.x(start + 1))} height={plot.bottom - plot.top} fill="currentColor" opacity={0.1} stroke="currentColor" />
      <path d={variable.map((value, index) => `${index ? "L" : "M"}${plot.x(index + 1)},${plot.y(value ? 1 : 0)}`).join(" ")} fill="none" stroke="currentColor" strokeWidth={1.5} />
    </>}
  </InteractiveChart>;
}
