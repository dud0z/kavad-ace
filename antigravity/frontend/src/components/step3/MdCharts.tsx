import { useRef, useState } from "react";
import { residueLabel, residueMatches, type ResidueId } from "../../lib/residue-selection";
import type { MdResidue, MdResultResponse } from "../../types";
import { EmptyState } from "../ui";
import { mdResidueId } from "../../lib/md";
import { chartNumber } from "../../lib/chartViewport";
import { InteractiveChart } from "../InteractiveChart";

export function RmsdChart({ series }: { series: MdResultResponse["rmsd_series"] }) {
  const [frame, setFrame] = useState<number | null>(null);
  if (!series.length) return <EmptyState>RMSD 시계열이 없습니다.</EmptyState>;
  const maxTime = series.reduce((max, row) => Math.max(max, row.time_ps), 1);
  const maxValue = series.reduce((max, row) => Math.max(max, row.rmsd_angstrom), 0.1) * 1.1;
  const timeUnit = maxTime < 1000 ? "ps" : "ns", divisor = timeUnit === "ps" ? 1 : 1000;
  const selected = frame === null ? null : series[Math.min(frame, series.length - 1)];
  const pointAt = (time: number) => {
    let low = 0, high = series.length - 1;
    while (low < high) { const mid = Math.floor((low + high) / 2); if (series[mid].time_ps < time) low = mid + 1; else high = mid; }
    setFrame(low > 0 && time - series[low - 1].time_ps < series[low].time_ps - time ? low - 1 : low);
  };
  return <InteractiveChart title="시간별 RMSD 그래프" xLabel={`시간 (${timeUnit})`} yLabel="RMSD (Å)"
    xDomain={[0, maxTime]} yDomain={[0, maxValue]} formatX={value => chartNumber(value / divisor)}
    dataKey={String(series.length)} onInspect={pointAt}
    selectedPoint={selected && { x: selected.time_ps, y: selected.rmsd_angstrom }}
    footer={<><label className="flex shrink-0 items-center gap-2 text-label-xs">RMSD 프레임
      <input aria-label="RMSD 프레임" type="range" min={0} max={series.length - 1} step={1} value={frame ?? 0} className="min-w-0 flex-1"
        onFocus={() => setFrame(frame ?? 0)} onChange={event => setFrame(Number(event.target.value))} />
    </label><p role="status" className="my-2 shrink-0 text-body-xs font-mono">{selected ? `${selected.time_ps} ps / ${selected.time_ps / 1000} ns · Backbone RMSD ${selected.rmsd_angstrom} Å` : "그래프에 마우스를 올리거나 프레임 슬라이더로 값을 확인하세요."}</p></>}>
    {plot => <>
      <polyline points={series.map(row => `${plot.x(row.time_ps)},${plot.y(row.rmsd_angstrom)}`).join(" ")} fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinejoin="round" />
      {series.length === 1 && <circle cx={plot.x(series[0].time_ps)} cy={plot.y(series[0].rmsd_angstrom)} r={4} fill="currentColor" />}
      {selected && <><line x1={plot.x(selected.time_ps)} x2={plot.x(selected.time_ps)} y1={plot.top} y2={plot.bottom} stroke="currentColor" strokeDasharray="4 3" opacity={0.55} />
        <circle cx={plot.x(selected.time_ps)} cy={plot.y(selected.rmsd_angstrom)} r={5} fill="currentColor" /></>}
    </>}
  </InteractiveChart>;
}

export function RmsfChart({ residues, selected, onSelect }: {
  residues: MdResidue[]; selected: ResidueId | null; onSelect: (id: ResidueId) => void;
}) {
  const elements = useRef<(SVGGElement | null)[]>([]);
  const [hover, setHover] = useState<number | null>(null);
  if (!residues.length) return <EmptyState>잔기별 RMSF가 없습니다.</EmptyState>;
  const max = residues.reduce((value, row) => Math.max(value, row.rmsf_angstrom), 0.1) * 1.1;
  const last = Math.max(1, residues.length - 1);
  const selectedIndex = residues.findIndex(row => selected && residueMatches(selected, mdResidueId(row)));
  const rowAt = (index: number) => residues[Math.max(0, Math.min(residues.length - 1, Math.round(index)))];
  const labelAt = (index: number) => {
    const row = rowAt(index);
    return `${row.chain || "∅"}:${row.residue_number}${row.insertion_code}`;
  };
  const hovered = hover === null ? null : rowAt(hover);
  return <InteractiveChart title="잔기별 RMSF 그래프" role="group" xLabel="잔기 (PDB 순서 · 체인:번호)" yLabel="RMSF (Å)"
    xDomain={[0, last]} yDomain={[0, max]} formatX={labelAt} integerX xTicks={residues.length === 1 ? [0] : undefined} dataKey={residues.map(row => JSON.stringify(mdResidueId(row))).join("|")}
    onInspect={index => setHover(Math.round(index))} selectedPoint={selectedIndex < 0 ? null : { x: selectedIndex, y: residues[selectedIndex].rmsf_angstrom }}
    footer={<p className="my-2 text-body-xs font-mono">{hovered ? `${residueLabel(mdResidueId(hovered))} · ${hovered.residue} · RMSF ${hovered.rmsf_angstrom} Å` : "점을 가리키면 원본 잔기 좌표와 RMSF 값을 확인할 수 있습니다."}</p>}>
    {plot => <>
      {/* 체인 경계에서는 선을 끊고 원본 번호·삽입 코드와 모든 데이터를 보존한다. */}
      <path d={residues.map((row, index) => `${index === 0 || residues[index - 1].chain !== row.chain ? "M" : "L"}${plot.x(index)},${plot.y(row.rmsf_angstrom)}`).join(" ")} fill="none" stroke="currentColor" strokeWidth={2} />
      {residues.map((row, index) => {
        const id = mdResidueId(row), active = index === selectedIndex;
        const inView = plot.visible(index, row.rmsf_angstrom);
        const hitWidth = (plot.right - plot.left) / (plot.view.x[1] - plot.view.x[0]);
        return <g key={JSON.stringify(id)} ref={element => { elements.current[index] = element; }} role="button"
          tabIndex={inView && index === (selectedIndex < 0 ? 0 : selectedIndex) ? 0 : -1} aria-hidden={!inView || undefined}
          aria-label={`${residueLabel(id)} RMSF ${row.rmsf_angstrom.toFixed(2)} Å 선택`} aria-pressed={active}
          className="group cursor-pointer focus:outline-none focus:shadow-none"
          onClick={() => onSelect(id)} onKeyDown={event => {
            if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(id); return; }
            const next = event.key === "ArrowRight" ? Math.min(index + 1, residues.length - 1)
              : event.key === "ArrowLeft" ? Math.max(index - 1, 0)
                : event.key === "Home" ? 0 : event.key === "End" ? residues.length - 1 : null;
            if (next !== null) { event.preventDefault(); plot.reveal(next, residues[next].rmsf_angstrom); onSelect(mdResidueId(residues[next])); elements.current[next]?.focus(); }
          }}>
          <title>{residueLabel(id)} · {row.residue} · {row.rmsf_angstrom} Å</title>
          <rect x={plot.x(index) - hitWidth / 2} y={plot.top} width={hitWidth} height={plot.bottom - plot.top} fill="transparent" />
          <circle cx={plot.x(index)} cy={plot.y(row.rmsf_angstrom)} r={8} pointerEvents="none" fill="none" stroke="var(--color-focus)" strokeWidth={2} className="opacity-0 group-focus-visible:opacity-100" />
          <circle cx={plot.x(index)} cy={plot.y(row.rmsf_angstrom)} r={active ? 5 : 2} pointerEvents="none" fill="currentColor" stroke={active ? "var(--color-fg-bolder)" : "none"} />
        </g>;
      })}
    </>}
  </InteractiveChart>;
}
