import { useMemo, useState, type ReactNode } from "react";
import { aminoAcidLabel, descriptiveStats, mdCoordinateKey, mdResidueId } from "../../lib/md";
import { downloadCsv } from "../../lib/csv";
import { residueLabel, residueRowKey, type ResidueId } from "../../lib/residue-selection";
import { useResidueTable } from "../../hooks/useResidueTable";
import { filterBarClass, inputClass, tbl } from "../../lib/styles";
import type { MdResidue, MdResultResponse } from "../../types";
import { Alert, Button, Card, EmptyState } from "../ui";
import { AnalysisWorkbench } from "../AnalysisWorkbench";
import { RmsfChart } from "./MdCharts";
import { ResidueSelectionBar } from "../ResidueSelectionBar";

type MdTableRow = MdResidue & { pos: number; chain_id: string };
type TableSelection = ReturnType<typeof useResidueTable<MdTableRow>>;
type MdSort = "position" | "rmsfAsc" | "rmsfDesc" | "plddtAsc" | "plddtDesc";

export type MdStructureRenderer = (result: MdResultResponse, selected: ResidueId | null,
  onSelect: (id: ResidueId | null) => void, highlights: ResidueId[], hovered?: ResidueId | null) => ReactNode;

interface Props {
  data: MdResultResponse;
  selected: ResidueId | null;
  onSelect: (id: ResidueId | null) => void;
  confidence: ReadonlyMap<string, number>;
  renderStructure?: MdStructureRenderer;
  rmsd: ReactNode;
}

export function MdResidueExplorer({ data, selected, onSelect, confidence, renderStructure, rmsd }: Props) {
  const [chain, setChain] = useState("all");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<MdSort>("position");
  const [highlight, setHighlight] = useState("selected");
  const [threshold, setThreshold] = useState("");
  const rows = useMemo(() => data.rmsf_per_residue.map(row => ({ ...row, pos: row.residue_number, chain_id: row.chain })), [data.rmsf_per_residue]);
  const chains = [...new Set(rows.map(row => row.chain))];
  const validRange = [start, end].every(value => value === "" || Number.isSafeInteger(Number(value)))
    && (!start || !end || Number(start) <= Number(end));
  const validThreshold = threshold.trim() !== "" && Number.isFinite(Number(threshold)) && Number(threshold) >= 0;
  const filtered = rows.filter(row => validRange && (chain === "all" || row.chain === chain.slice(6))
    && (start === "" || row.residue_number >= Number(start)) && (end === "" || row.residue_number <= Number(end))
    && (!query.trim() || `${row.chain}:${row.residue_number}${row.insertion_code} ${aminoAcidLabel(row.residue)}`.toLowerCase().includes(query.trim().toLowerCase())));
  const stats = descriptiveStats(filtered.map(row => row.rmsf_angstrom));
  const maximum = filtered.reduce<MdTableRow | undefined>((highest, row) =>
    !highest || row.rmsf_angstrom > highest.rmsf_angstrom ? row : highest, undefined);
  const sorted = [...filtered].sort((a, b) => {
    if (sort === "rmsfAsc") return a.rmsf_angstrom - b.rmsf_angstrom;
    if (sort === "rmsfDesc") return b.rmsf_angstrom - a.rmsf_angstrom;
    if (sort === "plddtDesc" || sort === "plddtAsc") {
      const x = confidence.get(mdCoordinateKey(a)), y = confidence.get(mdCoordinateKey(b));
      if (x == null || y == null) return x == null ? y == null ? 0 : 1 : -1;
      return sort === "plddtDesc" ? y - x : x - y;
    }
    return a.chain.localeCompare(b.chain) || a.residue_number - b.residue_number || a.insertion_code.localeCompare(b.insertion_code);
  });
  const shared = { id: selected, onChange: onSelect };
  const table = useResidueTable(rows, sorted, data.job_id, shared);
  const selectedRow = table.row;
  const selectedScore = selectedRow ? confidence.get(mdCoordinateKey(selectedRow)) : undefined;
  const highlights = highlight === "filtered" ? filtered.map(mdResidueId)
    : highlight === "flexible" ? filtered.filter(row => validThreshold && row.rmsf_angstrom >= Number(threshold)).map(mdResidueId)
      : selected ? [selected] : [];
  const reset = () => { setChain("all"); setStart(""); setEnd(""); setQuery(""); };
  const exportCsv = (exportRows: MdTableRow[]) => downloadCsv(`md_${data.job_id}_rmsf.csv`, [
    ["Job_ID", "Mode", "Is_Placeholder", "Chain", "Residue_Number", "Insertion_Code", "Residue", "RMSF_Angstrom", "pLDDT"],
    ...exportRows.map(row => [data.job_id, data.mode, data.is_placeholder ? "Y" : "N", row.chain, row.residue_number,
      row.insertion_code, row.residue, row.rmsf_angstrom, confidence.get(mdCoordinateKey(row)) ?? ""]),
  ]);
  return <AnalysisWorkbench leftInspector={<>
    <Card>
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="text-label-xs">3D 강조 대상 <select className={inputClass} value={highlight} onChange={event => setHighlight(event.target.value)}>
          <option value="selected">선택 잔기만 강조</option><option value="filtered">현재 필터 구간 전체 강조</option><option value="flexible">직접 지정한 RMSF 이상 강조</option>
        </select></label>
        {highlight === "flexible" && <label className="text-label-xs">RMSF 강조 임계값 (Å) <input className={`${inputClass} w-28`} type="number" min={0} step="any" value={threshold} onChange={event => setThreshold(event.target.value)} /></label>}
        <span className="text-body-xs">강조 {highlights.length}개 · 선택 잔기는 필터와 관계없이 유지</span>
      </div>
      {highlight === "flexible" && !validThreshold && <Alert tone={threshold === "" ? "info" : "danger"} live="polite" compact>강조 임계값을 직접 입력하세요. 0 이상의 유한한 숫자를 사용합니다.</Alert>}
      {renderStructure && <><h4 className="mb-3 text-heading-xs font-bold">MD 입력 구조 · 잔기 선택</h4>{renderStructure(data, selected, table.selectFromViewer, highlights, table.hoveredId)}</>}
    </Card>
    <div className="flex flex-wrap items-center gap-2 text-body-sm" aria-live="polite">
      {selected ? <><span>{residueLabel(selected)}{selectedRow ? ` · RMSF ${selectedRow.rmsf_angstrom.toFixed(2)} Å` : " · MD 값이 없는 잔기"}{selectedScore != null ? ` · pLDDT ${selectedScore.toFixed(1)}` : ""}</span>
        </> : <span>잔기를 선택하면 입력 구조에서 해당 위치를 강조합니다.</span>}
    </div>
    <ResidueSelectionBar id={selected} hasRow={Boolean(selectedRow)} hidden={Boolean(selectedRow && !table.isVisible)} notice={table.notice}
      onReveal={() => table.revealRow(reset)} onClear={table.clear} />
      <Card><h4 className="text-heading-xs font-bold">잔기별 RMSF</h4>
        <RmsfChart residues={filtered} selected={selected} onSelect={onSelect} />
        <label className="flex flex-wrap items-center gap-2 text-label-xs">MD 잔기 선택
          <select aria-label="MD 잔기 선택" className={`${inputClass} min-w-0 flex-1 text-body-xs`} value={selectedRow && filtered.includes(selectedRow) ? mdCoordinateKey(selectedRow) : ""}
            onChange={event => { const row = filtered.find(item => mdCoordinateKey(item) === event.target.value); onSelect(row ? mdResidueId(row) : null); }}>
            <option value="">잔기를 선택하세요</option>{filtered.map(row => <option key={mdCoordinateKey(row)} value={mdCoordinateKey(row)}>{residueLabel(mdResidueId(row))} · {aminoAcidLabel(row.residue)} · {row.rmsf_angstrom.toFixed(2)} Å</option>)}
          </select>
        </label>
        <p className="mt-2 text-body-xs text-fg-subtle">그래프 클릭 또는 ←→·Home·End로 선택합니다. 체인·원본 번호·삽입 코드를 함께 사용합니다.</p>
      </Card>
      {rmsd}
    </>} rightExplorer={<>
    <Card>
      <h4 className="mb-2 border-b border-line pb-2 text-heading-xs font-bold">관심 잔기 구간</h4>
      <div role="group" aria-label="관심 잔기 구간 필터" className={filterBarClass}>
        <label className="text-label-xs">MD 체인 <select className={inputClass} value={chain} onChange={event => setChain(event.target.value)}>
          <option value="all">전체</option>{chains.map(id => <option key={id} value={`chain:${id}`}>{id || "빈 체인"}</option>)}
        </select></label>
        <label className="text-label-xs">시작 번호 <input type="number" step={1} value={start} className={`${inputClass} w-28`} onChange={event => setStart(event.target.value)} /></label>
        <label className="text-label-xs">끝 번호 <input type="number" step={1} value={end} className={`${inputClass} w-28`} onChange={event => setEnd(event.target.value)} /></label>
        <label className="text-label-xs">MD 위치·잔기 검색 <input type="search" value={query} placeholder="A:42B, Met" className={`${inputClass} w-40`} onChange={event => setQuery(event.target.value)} /></label>
        <Button variant="text" size="sm" onClick={reset}>전체 초기화</Button>
      </div>
      {!validRange && <Alert tone="danger" live="polite" compact>시작·끝은 정수이며 시작 번호가 끝 번호 이하여야 합니다.</Alert>}
      <p className="mt-3 text-body-xs">PDB 원본 번호 기준 · 양 끝 포함 · 삽입 코드가 있는 잔기도 포함 · {filtered.length} / {rows.length}개 잔기</p>
      <p role="status" className="mt-2 text-body-sm">{stats && maximum
        ? `선택 구간 평균 RMSF ${stats.mean.toFixed(2)} ± ${stats.sd.toFixed(2)} Å (SD) · 전체 평균 ${data.mean_rmsf_angstrom.toFixed(2)} Å · 최대 ${residueLabel(mdResidueId(maximum))} ${maximum.rmsf_angstrom.toFixed(2)} Å`
        : "선택 구간에 해당하는 잔기가 없습니다."}</p>
      <p className="mt-1 text-body-xs text-fg-subtle">SD는 표시된 잔기 RMSF 값들의 표준편차(분모 n)입니다. 시간에 따른 오차나 안정성 판정 기준이 아닙니다.</p>
    </Card>
    <Card>
      {/* 제목과 내보내기는 머리에, 정렬은 표 위의 띠에 둔다. */}
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2">
        <h4 className="text-heading-xs font-bold">전체 잔기 RMSF·pLDDT</h4>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="tertiary" size="xs" disabled={!sorted.length} onClick={() => exportCsv(sorted)}>MD 잔기별 RMSF CSV 다운로드</Button>
          <Button variant="tertiary" size="xs" disabled={!rows.length} onClick={() => exportCsv(rows)}>MD 전체 잔기 CSV 다운로드</Button>
        </div>
      </div>
      <div role="group" aria-label="전체 잔기 정렬" className={`${filterBarClass} mb-2 items-center`}>
        <label className="flex items-center gap-2 text-label-xs font-medium text-fg-subtle">MD 잔기 정렬 <select className={`${inputClass} h-8 px-2 text-label-xs`} value={sort} onChange={event => setSort(event.target.value as MdSort)}>
          <option value="position">잔기 번호</option><option value="rmsfAsc">RMSF 오름차순</option><option value="rmsfDesc">RMSF 내림차순</option>
          <option value="plddtDesc">pLDDT 높은순</option><option value="plddtAsc">pLDDT 낮은순</option>
        </select></label>
        <span className="ml-auto text-body-xs text-fg-subtle">{sorted.length} / {rows.length}개 표시</span>
      </div>
      <p className="mb-2 text-body-xs text-fg-subtle">CSV에는 현재 필터·정렬과 실행 출처를 저장합니다. pLDDT는 동일 예측 구조의 좌표가 일치할 때만 표시합니다.</p>
      <ResidueTable title="전체 MD 잔기" rows={sorted} table={table} confidence={confidence} sort={sort} onSort={setSort} />
    </Card>
    </>} />;
}

function ResidueTable({ title, rows, table, confidence, sort, onSort }: {
  title: string; rows: MdTableRow[]; table: TableSelection; confidence: ReadonlyMap<string, number>;
  sort: MdSort; onSort: (sort: MdSort) => void;
}) {
  const { tableRef, selectedButtonRef } = table;
  if (!rows.length) return <EmptyState>표시할 잔기가 없습니다.</EmptyState>;
  return <div ref={tableRef} className={`${tbl.wrap} max-h-96`} tabIndex={0} role="region" aria-label={`${title} 표 (스크롤)`}><table className={tbl.table}>
    <caption className="p-2 text-left text-label-sm font-bold">{title}</caption>
    <thead className={`${tbl.thead} sticky top-0`}><tr><th scope="col" className={tbl.th} aria-sort={sort === "position" ? "ascending" : "none"}>위치 · 잔기</th>
      <SortHeader label="RMSF (Å)" metric="rmsf" sort={sort} onSort={onSort} />
      <SortHeader label="pLDDT" metric="plddt" sort={sort} onSort={onSort} />
    </tr></thead>
    <tbody>{rows.map(row => {
      const id = mdResidueId(row), active = table.key === residueRowKey(row), score = confidence.get(mdCoordinateKey(row));
      return <tr key={mdCoordinateKey(row)} className={`cursor-pointer ${active ? "bg-primary-5" : tbl.tr}`}
        onMouseEnter={() => table.setHovered(id)} onMouseLeave={() => table.setHovered(null)}
        onClick={event => { if (!(event.target as HTMLElement).closest("button")) table.selectRow(row, false); }}><td className={tbl.td}>
        <button type="button" className="inline-flex min-h-8 items-center rounded-sm font-mono text-link underline focus-inset" aria-label={`${title} · ${residueLabel(id)} 선택`} aria-pressed={active}
          ref={active ? selectedButtonRef : undefined} tabIndex={table.tabIndex(row)} onKeyDown={event => table.onKeyDown(event, row)}
          onClick={() => table.selectRow(row)}>{row.chain || "∅"}:{row.residue_number}{row.insertion_code} · {aminoAcidLabel(row.residue)}</button>
      </td><td title={String(row.rmsf_angstrom)} className={`${tbl.td} font-mono`}>{row.rmsf_angstrom.toFixed(2)}</td><td title={score == null ? undefined : String(score)} className={`${tbl.td} font-mono`}>{score != null ? score.toFixed(1) : "—"}</td></tr>;
    })}</tbody>
  </table></div>;
}

function SortHeader({ label, metric, sort, onSort }: {
  label: string; metric: "rmsf" | "plddt"; sort: MdSort; onSort: (sort: MdSort) => void;
}) {
  const ascending = sort === `${metric}Asc`, descending = sort === `${metric}Desc`;
  const next: MdSort = ascending ? `${metric}Desc` : descending ? `${metric}Asc` : metric === "plddt" ? "plddtDesc" : "rmsfAsc";
  return <th scope="col" className={tbl.th} aria-sort={ascending ? "ascending" : descending ? "descending" : "none"}>
    <button type="button" className="inline-flex min-h-8 items-center gap-1 whitespace-nowrap rounded-sm text-link underline focus-inset"
      aria-label={`${label} ${next.endsWith("Asc") ? "낮은순" : "높은순"} 정렬`} onClick={() => onSort(next)}>
      {label}<span aria-hidden>{ascending ? "↑" : descending ? "↓" : "↕"}</span>
    </button>
  </th>;
}
