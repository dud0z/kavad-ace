import { useState, type FormEvent } from "react";
import { AlertTriangle, Check, CheckCircle2, Undo2 } from "lucide-react";
import { deleteHostOverride, getHostCategories, getHostDistribution, getHostReport, setHostOverride } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { errorText, type Tone } from "../../lib/format";
import { checkClass, inputClass, tbl } from "../../lib/styles";
import { useLoader } from "../../hooks/useLoader";
import type { HostDistributionResponse, HostReportItem } from "../../types";
import { Alert, Badge, Button, Card, EmptyState, ExpandableSection, ExpandControl, SectionHeader } from "../ui";
import { HostDistributionChart } from "./HostDistributionChart";
import { LoadFeedback } from "../LoadFeedback";

const RULE_LABEL: Record<string, { label: string; tone: Tone }> = {
  unmapped: { label: "미매핑", tone: "danger" },
  empty: { label: "숙주 정보 없음", tone: "danger" },
  manual: { label: "수동 보정", tone: "secondary" },
  profile: { label: "프로파일 규칙", tone: "info" },
  default: { label: "기본 규칙", tone: "gray" },
  standard: { label: "표준명", tone: "gray" },
};

export function HostPanel() {
  const { run, dataVersion } = useRunWorkspace();
  const [search, setSearch] = useState({ runId: run.id, draft: "", query: "" });
  const currentSearch = search.runId === run.id ? search : { runId: run.id, draft: "", query: "" };
  const dist = useLoader(() => getHostDistribution(run.id), [run.id, dataVersion]);
  const report = useLoader(() => currentSearch.query ? getHostReport(run.id, currentSearch.query) : getHostReport(run.id), [run.id, dataVersion, currentSearch.query], { keepPreviousData: false });
  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    const query = currentSearch.draft.trim();
    if (query === currentSearch.query) void report.reload();
    else setSearch({ ...currentSearch, query });
  };

  return (
    <Card className="flex flex-col p-3 md:p-3 lg:h-full">
      <SectionHeader compact
        title="숙주(Host) 정규화 — 17개 표준 카테고리"
        subtitle="단어 경계 기반 규칙 매칭 (우선순위: 수동 보정 > 프로파일 규칙 > 기본 규칙). 미매핑 항목은 아래 표에서 보정하세요."
      />
      <LoadFeedback resource={dist} label="숙주 분포" />
        <div className="grid grid-cols-1 lg:grid-cols-5 gap-6 lg:flex-1 lg:min-h-0">
          <ExpandableSection title="숙주 분포 차트" className="relative lg:col-span-2 min-w-0 lg:overflow-auto lg:pr-1">
            {dist.data && dist.data.total_count > 0 ? <><HostStats data={dist.data} /><HostDistributionChart data={dist.data} /></>
              : !dist.loading && !dist.error && <EmptyState>수집된 서열이 없습니다. NCBI 수집을 실행하거나 GISAID 파일을 업로드하세요.</EmptyState>}
          </ExpandableSection>
          <ExpandableSection title="숙주 원문 보고서 표" className="lg:col-span-3 min-w-0 flex flex-col lg:min-h-0">
            <form aria-label="숙주 원문 보고서 검색" onSubmit={submitSearch} className="mb-3 space-y-2">
              <label className="block text-body-xs font-medium">숙주 원문 검색<input type="search" maxLength={255} value={currentSearch.draft} className={`${inputClass} mt-1 w-full`} onChange={event => setSearch({ ...currentSearch, draft: event.target.value })} placeholder="숙주 원문의 일부를 입력하세요" /></label>
              <div className="flex flex-wrap gap-2"><Button type="submit" size="xs" busy={report.loading}>숙주 검색</Button><Button size="xs" variant="tertiary" onClick={() => {
                if (!currentSearch.query) void report.reload();
                setSearch({ runId: run.id, draft: "", query: "" });
              }}>검색 초기화</Button></div>
              <p className="text-body-xs text-fg-subtle">보고서는 검색에 일치한 숙주 원문을 집계합니다. 왼쪽 분포는 전체 분석 회차 기준입니다. 보정은 검색 범위와 관계없이 이 회차의 같은 숙주 원문 전체에 적용됩니다.</p>
              {currentSearch.query && <p role="status" className="text-body-xs text-fg-primary">적용된 검색: {currentSearch.query}</p>}
            </form>
            {report.error ? <Alert tone="danger" live="assertive" compact title="숙주 원문 보고서 조회 실패">{report.error}<span className="mt-1 block">검색어로 범위를 좁히거나 검색을 초기화한 뒤 다시 조회해 주세요.</span></Alert> : <LoadFeedback resource={report} label="숙주 원문 보고서" />}
            {report.data && <HostReportTable items={report.data} onChanged={() => { void dist.reload(); void report.reload(); }} />}
            {report.data?.length === 0 && <p className="text-body-xs text-fg-subtle">검색에 맞는 숙주 원문이 없습니다.</p>}
          </ExpandableSection>
        </div>
    </Card>
  );
}

function HostStats({ data }: { data: HostDistributionResponse }) {
  const tiles = [
    { label: "전체 서열", value: data.total_count },
    { label: "고유 서열", value: data.unique_count },
    { label: "미매핑 숙주", value: data.unmapped_count, warn: data.unmapped_count > 0 },
  ];
  return (
    <dl className="grid grid-cols-3 gap-2 mb-5">
      {tiles.map((t) => (
        <div key={t.label} className={`rounded-lg border p-3 ${t.warn ? "border-danger-20 bg-danger-5" : "border-line bg-surface-subtle"}`}>
          <dt className={`flex items-center gap-1 text-label-xs ${t.warn ? "text-fg-danger font-medium" : "text-fg-subtle"}`}>
            {t.warn && <AlertTriangle aria-hidden className="size-3.5 shrink-0" />}{t.label}
          </dt>
          <dd className={`text-heading-sm font-bold tabular-nums ${t.warn ? "text-fg-danger" : "text-fg-bolder"}`}>{t.value.toLocaleString()}</dd>
        </div>
      ))}
    </dl>
  );
}

function HostReportTable({ items, onChanged }: { items: HostReportItem[]; onChanged: () => void }) {
  const { run, refresh } = useRunWorkspace();
  const toast = useToast();
  const categories = useLoader(getHostCategories, []);
  const [onlyUnmapped, setOnlyUnmapped] = useState(true);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const unmapped = items.filter((i) => i.rule === "unmapped" || i.rule === "empty");
  const shown = onlyUnmapped && unmapped.length ? unmapped : items;

  const save = async (item: HostReportItem) => {
    const category = draft[item.host_key];
    if (!category) return;
    setBusyKey(item.host_key);
    try {
      const raw = item.examples[0] ?? item.host_key;
      const res = await setHostOverride(run.id, raw, category);
      toast.success(`'${raw}' → ${category}`, `${res.updated_sequences}건 재분류 (승인 이력에 기록)`);
      onChanged();
      await refresh();
    } catch (err) {
      toast.error("숙주 보정 실패", errorText(err));
    } finally {
      setBusyKey(null);
    }
  };

  const revoke = async (item: HostReportItem) => {
    setBusyKey(item.host_key);
    try {
      const res = await deleteHostOverride(run.id, item.examples[0] ?? item.host_key);
      toast.info("수동 보정 해제", `${res.updated_sequences}건 재분류`);
      onChanged();
      await refresh();
    } catch (err) {
      toast.error("보정 해제 실패", errorText(err));
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="flex flex-col lg:flex-1 lg:min-h-0">
      <LoadFeedback resource={categories} label="숙주 카테고리" />
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
        <h3 className="text-heading-xxs font-bold text-fg-bolder">숙주 원문 보고서 ({shown.length}/{items.length})</h3>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-label-sm text-fg cursor-pointer">
            <input type="checkbox" className={checkClass} checked={onlyUnmapped} onChange={(e) => setOnlyUnmapped(e.target.checked)} />
            미매핑만 보기 {unmapped.length ? `(${unmapped.length})` : ""}
          </label>
          <ExpandControl />
        </div>
      </div>
      {onlyUnmapped && !unmapped.length && (
        <p role="status" className="flex items-center gap-1.5 text-body-xs text-fg-success font-medium mb-2">
          <CheckCircle2 aria-hidden className="size-4" /> 미매핑 숙주가 없습니다. 전체 목록을 표시합니다.
        </p>
      )}
      <div className={`${tbl.wrap} max-h-96 lg:max-h-none lg:flex-1 lg:min-h-0`} tabIndex={0} role="region" aria-label="숙주 원문 보고서 (스크롤)">
        <table className={tbl.table}>
          <caption className="sr-only">숙주 원문별 서열 수, 현재 분류와 수동 보정</caption>
          <thead className={`${tbl.thead} sticky top-0 z-10`}>
            <tr>
              <th scope="col" className={tbl.th}>숙주 원문</th>
              <th scope="col" className={`${tbl.th} text-right`}>서열</th>
              <th scope="col" className={tbl.th}>현재 분류</th>
              <th scope="col" className={tbl.th}>보정</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((item) => {
              const rule = RULE_LABEL[item.rule] ?? { label: item.rule, tone: "gray" as const };
              const rawName = item.examples[0] ?? "(없음)";
              return (
                <tr key={item.host_key || "(empty)"} className={tbl.tr}>
                  <td className={`${tbl.td} py-2`}>
                    <span className="font-medium text-fg">{item.examples[0] ?? <em className="text-fg-muted">(없음)</em>}</span>
                    <span className="text-body-xs text-fg-muted ml-1">{item.sources.join("/")}</span>
                  </td>
                  <td className={`${tbl.td} py-2 text-right font-mono tabular-nums`}>{item.count}</td>
                  <td className={`${tbl.td} py-2`}>
                    <span className="flex flex-wrap items-center gap-1">
                      <span className="text-fg">{item.category}</span><Badge tone={rule.tone}>{rule.label}</Badge>
                    </span>
                  </td>
                  <td className={`${tbl.td} py-2`}>
                    {item.host_key ? (
                      <div className="flex items-center gap-1">
                        <select aria-label={`'${rawName}' 표준 카테고리`} value={draft[item.host_key] ?? ""}
                          onChange={(e) => setDraft((d) => ({ ...d, [item.host_key]: e.target.value }))} className={`${inputClass} h-8 px-2 min-w-[9rem]`}>
                          <option value="">카테고리 선택</option>
                          {(categories.data ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
                        </select>
                        <Button variant="tertiary" size="xs" className="w-8 px-0" busy={busyKey === item.host_key}
                          disabled={!draft[item.host_key]} onClick={() => save(item)} icon={<Check />}
                          aria-label={`'${rawName}' 보정 저장`} title="보정 저장" />
                        {item.rule === "manual" && (
                          <Button variant="text" size="xs" className="w-8 px-0" onClick={() => revoke(item)} icon={<Undo2 />}
                            aria-label={`'${rawName}' 수동 보정 해제`} title="수동 보정 해제" />
                        )}
                      </div>
                    ) : <span className="text-fg-muted">원문 없음</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
