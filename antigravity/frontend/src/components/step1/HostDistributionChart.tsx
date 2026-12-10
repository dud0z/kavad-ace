import { useState } from "react";
import type { HostDistributionResponse } from "../../types";
import { inputClass, tbl } from "../../lib/styles";
import { InteractiveChart } from "../InteractiveChart";

export function HostDistributionChart({ data }: { data: HostDistributionResponse }) {
  const [sort, setSort] = useState("desc");
  const [includeEmpty, setIncludeEmpty] = useState(true);
  const [hover, setHover] = useState<string | null>(null);
  const counts = new Map(data.distribution.map(row => [row.category, row]));
  const categories = [...new Set([...data.categories, ...counts.keys()])];
  const rows = categories.map(category => ({ category, count: counts.get(category)?.count ?? 0, percentage: counts.get(category)?.percentage ?? 0 }))
    .filter(row => includeEmpty || row.count > 0)
    .sort((a, b) => sort === "name" ? a.category.localeCompare(b.category) : (sort === "asc" ? a.count - b.count : b.count - a.count) || a.category.localeCompare(b.category));
  const max = Math.max(1, ...rows.map(row => row.count));
  const rowAt = (value: number) => rows[Math.max(0, Math.min(rows.length - 1, rows.length - 1 - Math.round(value)))];
  const inspected = rows.find(row => row.category === hover);
  return <div>
    <div className="mb-2 flex flex-wrap items-center gap-3 text-body-xs">
      <h3 className="font-bold">카테고리별 서열 수</h3>
      <label>분포 정렬 <select value={sort} className={`${inputClass} !h-8 !min-h-8 text-body-xs`} onChange={event => setSort(event.target.value)}>
        <option value="desc">건수 높은순</option><option value="asc">건수 낮은순</option><option value="name">이름순</option>
      </select></label>
      <label><input type="checkbox" checked={includeEmpty} onChange={event => setIncludeEmpty(event.target.checked)} /> 0건 포함</label>
    </div>
    <InteractiveChart title="숙주 분포 그래프" xLabel="서열 수 (건)" yLabel="숙주 카테고리" xDomain={[0, max * 1.15]}
      yDomain={[-0.5, Math.max(0.5, rows.length - 0.5)]} height={Math.max(230, rows.length * 25 + 72)} leftMargin={130}
      dataKey={rows.map(row => row.category).join("|")} yTicks={rows.map((_, index) => index)} formatY={value => rowAt(value)?.category ?? ""}
      onInspect={(_, value) => setHover(rowAt(value)?.category ?? null)}
      footer={<><p className="my-2 text-body-xs">{inspected ? `${inspected.category} · ${inspected.count.toLocaleString()}건 · ${inspected.percentage}%` : `표시 ${rows.length}개 카테고리 · 막대를 가리키면 건수와 비율을 확인합니다.`}</p>
        <details className="text-body-xs"><summary className="cursor-pointer rounded-md p-2 text-primary-60 focus-inset">분포 값 보기 ({rows.length}개)</summary>
          <div className={tbl.wrap}><table className={tbl.table}><caption className="sr-only">숙주 분포 값</caption>
            <thead className={tbl.thead}><tr><th scope="col" className={tbl.th}>숙주</th><th scope="col" className={tbl.th}>서열 수</th><th scope="col" className={tbl.th}>비율</th></tr></thead>
            <tbody>{rows.map(row => <tr key={row.category} className={tbl.tr}><th scope="row" className={tbl.td}>{row.category}</th><td className={tbl.td}>{row.count.toLocaleString()}건</td><td className={tbl.td}>{row.percentage}%</td></tr>)}</tbody>
          </table></div>
        </details></>}>
      {plot => rows.map((row, index) => {
        const at = rows.length - 1 - index;
        return <g key={row.category} aria-label={`${row.category} ${row.count}건 ${row.percentage}%`}>
          <title>{row.category} · {row.count}건 · {row.percentage}%</title>
          <rect x={plot.x(0)} y={plot.y(at + 0.32)} width={Math.max(0, plot.x(row.count) - plot.x(0))} height={plot.y(at - 0.32) - plot.y(at + 0.32)} rx={2} fill="currentColor" opacity={hover === row.category ? 1 : 0.75} />
          <text x={plot.x(row.count) + 5} y={plot.y(at) + 4} fontSize={12} fill="var(--color-fg)">{row.count.toLocaleString()}</text>
        </g>;
      })}
    </InteractiveChart>
  </div>;
}
