import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Crosshair, FileDown } from "lucide-react";
import { getHostCategories, getSequences, sequenceExportUrl, type SequenceFilter } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useLoader } from "../../hooks/useLoader";
import { FilterBar, Badge, Button, Card, EmptyState, ExpandControl, LinkButton, SectionHeader } from "../ui";
import { checkClass, inputClass, labelTextClass, tbl } from "../../lib/styles";
import { LoadFeedback } from "../LoadFeedback";
import { DataBadge } from "../DataBadge";

const PAGE = 25;

export function SequenceTable({ onUseAsReference }: { onUseAsReference: (id: number, label: string) => void }) {
  const { run, summary, dataVersion } = useRunWorkspace();
  const categories = useLoader(getHostCategories, []);
  const [filter, setFilter] = useState<SequenceFilter>({});
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);

  // 검색어 디바운스
  useEffect(() => {
    const t = window.setTimeout(() => {
      setFilter((f) => ({ ...f, q: search.trim() || undefined }));
      setOffset(0);
    }, 400);
    return () => window.clearTimeout(t);
  }, [search]);

  const page = useLoader(() => getSequences(run.id, filter, offset, PAGE), [run.id, dataVersion, filter, offset], { keepPreviousData: false });
  const total = page.data?.total ?? 0;
  const filtering = Boolean(search || filter.q || filter.source || filter.host || filter.unmapped_only);
  const showFilters = !page.data || total > 0 || filtering;
  const update = (patch: SequenceFilter) => {
    setFilter((f) => ({ ...f, ...patch }));
    setOffset(0);
  };
  const restricted = summary?.sequences.restricted ?? 0;

  return (
    <Card className="flex flex-col p-3 md:p-3 lg:h-full lg:min-h-[480px]" expandTitle="수집·정규화 서열 목록">
      <SectionHeader compact divided
        title={`수집·정규화 서열 목록 (${page.data ? total.toLocaleString() : "—"})`}
        subtitle={restricted ? `내보내기 제한(GISAID) 서열 ${restricted}건은 내보내기에서 제외됩니다 (SEC-05).` : "필터 조건이 내보내기에도 적용됩니다."}
        subtitleInline={restricted > 0}
        actions={
          <>
            <ExpandControl />
            <LinkButton href={sequenceExportUrl(run.id, "fasta", filter)} icon={<FileDown />}>FASTA</LinkButton>
            <LinkButton href={sequenceExportUrl(run.id, "csv", filter)} icon={<FileDown />}>메타데이터 CSV</LinkButton>
          </>
        }
      />

      {/* 서열이 하나도 없으면 걸러 낼 것이 없으므로 필터를 그리지 않는다. */}
      {showFilters && <FilterBar role="search" label="서열 필터" className="mb-3">
        <div className="w-full sm:w-64">
          <label htmlFor="seq-search" className={labelTextClass}>검색</label>
          <input id="seq-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Accession / 숙주 / 국가" className={`${inputClass} w-full`} />
        </div>
        <div>
          <label htmlFor="seq-source" className={labelTextClass}>출처</label>
          <select id="seq-source" value={filter.source ?? ""} onChange={(e) => update({ source: e.target.value || undefined })} className={inputClass}>
            <option value="">전체 출처</option><option value="NCBI">NCBI</option><option value="GISAID">GISAID</option>
          </select>
        </div>
        <div>
          <label htmlFor="seq-host" className={labelTextClass}>숙주 카테고리</label>
          <select id="seq-host" value={filter.host ?? ""} onChange={(e) => update({ host: e.target.value || undefined })} className={inputClass}>
            <option value="">전체 숙주</option>
            {(categories.data ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        <label className="flex items-center gap-2 h-10 text-label-sm text-fg cursor-pointer">
          <input type="checkbox" className={checkClass} checked={!!filter.unmapped_only} onChange={(e) => update({ unmapped_only: e.target.checked || undefined })} /> 미매핑 숙주만
        </label>
      </FilterBar>}

      <LoadFeedback resource={categories} label="숙주 카테고리" />
      <LoadFeedback resource={page} label="서열 목록" />
      <div className={`${tbl.wrap} lg:flex-1 lg:min-h-0`} tabIndex={0} role="region" aria-label="서열 목록 (스크롤)">
        <table className={tbl.table}>
          <caption className="sr-only">수집·정규화 서열 목록 {page.data ? (total ? `${offset + 1}–${Math.min(offset + PAGE, total)} / ${total}건` : "0건") : "조회 중"}</caption>
          <thead className={`${tbl.thead} sticky top-0 z-10`}>
            <tr>
              <th scope="col" className={tbl.th}>Accession / 주(strain)</th>
              <th scope="col" className={tbl.th}>출처</th>
              <th scope="col" className={tbl.th}>숙주 (원문 → 표준)</th>
              <th scope="col" className={`${tbl.th} text-right`}>길이</th>
              <th scope="col" className={tbl.th}>국가</th>
              <th scope="col" className={tbl.th}>채집일</th>
              <th scope="col" className={tbl.th}><span className="sr-only">정렬 참조 지정</span></th>
            </tr>
          </thead>
          <tbody>
            {page.data?.items.map((s) => {
              const acc = s.accession || `SEQ_${s.id}`;
              return (
                <tr key={s.id} className={`${tbl.tr} hover:bg-gray-5`}>
                  <td className={tbl.td}>
                    <span className="font-mono font-bold text-fg-primary">{acc}</span>
                    {s.strain && <span className="block text-body-xs text-fg-muted truncate max-w-[240px]" title={s.strain}>{s.strain}</span>}
                  </td>
                  <td className={tbl.td}>
                    <span className="flex flex-wrap gap-1">
                      <Badge tone={s.source === "NCBI" ? "info" : "warning"}>{s.source}</Badge>
                      {s.restricted && <DataBadge kind="restricted" size="icon" />}
                      {s.is_mock && <DataBadge kind="sample" size="short" />}
                    </span>
                  </td>
                  <td className={tbl.td}>
                    <span className="flex flex-wrap items-center gap-1">
                      <span>{s.host_raw || "—"}</span><span aria-hidden>→</span><span className="sr-only">표준 분류</span><span className="text-fg font-medium">{s.host_normalized}</span>
                      {(s.host_match === "unmapped" || s.host_match === "empty") && <Badge tone="danger">미매핑</Badge>}
                      {s.host_match === "manual" && <Badge tone="secondary">보정</Badge>}
                    </span>
                  </td>
                  <td className={`${tbl.td} text-right font-mono tabular-nums`}>{s.length}</td>
                  <td className={tbl.td}>{s.country || "—"}</td>
                  <td className={`${tbl.td} font-mono whitespace-nowrap`}>{s.collection_date || "—"}</td>
                  <td className={`${tbl.td} text-right`}>
                    <Button variant="text" size="xs" onClick={() => onUseAsReference(s.id, acc)} icon={<Crosshair />}
                      title="정렬 참조 서열로 지정" aria-label={`${acc} 정렬 참조로 지정`} className="text-fg-subtle hover:text-fg-primary">
                      참조로
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {page.data && page.data.items.length === 0 && <EmptyState>조건에 맞는 서열이 없습니다.</EmptyState>}
      </div>

      {total > PAGE && (
        <nav aria-label="서열 목록 페이지" className="shrink-0 flex items-center justify-end gap-2 mt-3 text-body-xs text-fg-subtle">
          <span aria-live="polite">{offset + 1}–{Math.min(offset + PAGE, total)} / {total}</span>
          <Button variant="tertiary" size="xs" className="w-8 px-0" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}
            aria-label="이전 페이지" icon={<ChevronLeft />} />
          <Button variant="tertiary" size="xs" className="w-8 px-0" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}
            aria-label="다음 페이지" icon={<ChevronRight />} />
        </nav>
      )}
    </Card>
  );
}
