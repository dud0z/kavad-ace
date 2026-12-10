import { useEffect, useMemo, useState } from "react";
import { AlertCircle, CalendarRange, Download, Play, Search, SlidersHorizontal, X } from "lucide-react";
import { previewNcbiQuery, triggerNcbiCollection } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { errorText } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { inputClass, labelTextClass, textareaClass } from "../../lib/styles";
import type { NcbiQueryPreview } from "../../types";
import { Badge, Button, Card, HelpTooltip, ToggleChip } from "../ui";
import { ActiveJobNotice } from "../JobWaitNotice";
import { CollectionRuleFields } from "../CollectionRuleFields";
import { collectionForm, collectionParams, collectionRangeError } from "../../lib/collectionRules";

/** 로컬 시간대 기준 YYYY-MM-DD (toISOString은 UTC라 자정 전후로 하루 밀린다) */
const toIso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

const today = () => toIso(new Date());
const yearsAgo = (n: number) => {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return toIso(d);
};

/** 등록일(PDAT) 범위 빠른 선택. from/to가 빈 문자열이면 해당 경계를 걸지 않는다. */
const DATE_PRESETS: { label: string; from: () => string; to: () => string }[] = [
  { label: "전체 기간", from: () => "", to: () => "" },
  { label: "최근 1년", from: () => yearsAgo(1), to: () => today() },
  { label: "최근 3년", from: () => yearsAgo(3), to: () => today() },
  { label: "최근 5년", from: () => yearsAgo(5), to: () => today() },
  { label: "2020년 이후", from: () => "2020-01-01", to: () => today() },
];

/** 달력 아이콘을 정확히 누르지 않아도 입력칸 어디를 눌러도 달력이 열리게 한다 (미지원 브라우저는 무시) */
const openPicker = (e: { currentTarget: HTMLInputElement }) => {
  try {
    e.currentTarget.showPicker?.();
  } catch {
    /* 사용자 조작 없이 호출된 경우 등 — 기본 동작에 맡긴다 */
  }
};

export function NcbiCollectCard() {
  const { run, jobs, refresh, updateParameters } = useRunWorkspace();
  const toast = useToast();
  const defaults = run.profile_snapshot_json.collection_rules ?? {};
  const initial = run.parameters_json?.custom_collection_rules ?? defaults;
  const [conditions, setConditions] = useState(() => collectionForm(initial));
  const [maxResults, setMaxResults] = useState(50);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [advanced, setAdvanced] = useState(Boolean(initial.query));
  const [override, setOverride] = useState(initial.query ?? "");
  const [previewState, setPreview] = useState<{ key: string; data: NcbiQueryPreview } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [previewAttempt, setPreviewAttempt] = useState(0);

  const running = jobs.some((j) => j.job_type === "NCBI_COLLECT" && isActiveJobStatus(j.status));
  const queued = jobs.some((j) => j.job_type === "NCBI_COLLECT" && j.status === "QUEUED");
  const queryOverride = advanced ? override.trim() : "";
  const options = useMemo(() => ({ ...collectionParams(conditions), date_from: dateFrom, date_to: dateTo, query_override: queryOverride }), [conditions, dateFrom, dateTo, queryOverride]);
  const hasInput = Boolean(queryOverride || options.organism || options.protein_name || options.gene);
  const rangeError = queryOverride ? null : collectionRangeError(conditions);
  const previewKey = JSON.stringify([run.id, options, previewAttempt]);
  // 이전 조건의 건수·오류로 새 조건의 실행 가능 여부를 판단하지 않는다.
  const preview = previewState?.key === previewKey ? previewState.data : null;

  const invalidRange = !!dateFrom && !!dateTo && dateFrom > dateTo;
  const previewPending = hasInput && !invalidRange && !rangeError && preview === null;
  const activePreset = DATE_PRESETS.find((p) => p.from() === dateFrom && p.to() === dateTo)?.label;
  const rangeSummary = invalidRange
    ? "시작일이 종료일보다 늦습니다"
    : !dateFrom && !dateTo ? "전체 기간 — 등록일로 걸러내지 않습니다"
      : dateFrom && !dateTo ? `${dateFrom} 이후 등록된 서열`
        : !dateFrom && dateTo ? `${dateTo} 이전 등록된 서열`
          : `${dateFrom} ~ ${dateTo} 등록된 서열`;

  // 범위가 뒤집힌 동안에는 서버에 묻지 않고 그대로 알린다
  const previewError = invalidRange ? "등록일 시작이 종료보다 늦습니다. 범위를 확인하세요." : rangeError || preview?.error;
  // 예상 0건이면 실행해도 NCBI_NO_RESULTS로 실패하므로 미리 막는다
  const noResults = !previewPending && !previewError && preview?.estimated_count === 0;

  const applyPreset = (p: (typeof DATE_PRESETS)[number]) => {
    setDateFrom(p.from());
    setDateTo(p.to());
  };

  // 조건이 바뀌면 검색식/예상 건수 미리보기 (디바운스)
  useEffect(() => {
    if (invalidRange || rangeError || !hasInput) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const p = await previewNcbiQuery(run.id, options);
        if (!cancelled) setPreview({ key: previewKey, data: p });
      } catch (err) {
        if (!cancelled) setPreview({ key: previewKey, data: { query: "", mode: "", error: errorText(err) } });
      }
    }, 600);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [run.id, options, invalidRange, rangeError, hasInput, previewKey]);

  const start = async () => {
    if (!hasInput || previewPending || previewError || noResults || submitting || running) return;
    setSubmitting(true);
    try {
      const res = await triggerNcbiCollection(run.id, {
        ...options, max_results: maxResults,
      });
      updateParameters?.({ custom_collection_rules: queryOverride ? { query: queryOverride } : collectionParams(conditions) });
      toast.info("NCBI 수집 작업을 등록했습니다", res.job_id);
      await refresh();
    } catch (err) {
      toast.error("NCBI 수집 요청 실패", errorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card className="flex flex-col gap-2 p-3 md:p-3 lg:h-full lg:overflow-hidden" labelledBy="ncbi-title">
      <div className="shrink-0 flex items-center justify-between gap-2">
        <span className="text-label-xs font-bold text-secondary-60 uppercase tracking-wide flex items-center gap-1.5">
          <Download aria-hidden className="size-4" /> NCBI Entrez
        </span>
        {preview?.mode === "mock" && <Badge tone="warning">샘플 조회</Badge>}
      </div>
      <div className="shrink-0">
        <h2 id="ncbi-title" className="flex items-center gap-1 text-heading-xs font-bold text-fg-bolder">
          공공 서열 자동 수집
          <HelpTooltip label="공공 서열 자동 수집" content="생물종, 단백질명 또는 유전자명으로 공개 서열을 찾습니다. 입력한 조건으로 검색식을 조립하며 수집 시 이 분석에 저장합니다." />
        </h2>
      </div>

      <div className="flex flex-col gap-3 lg:flex-1 lg:min-h-0 lg:overflow-y-auto lg:pr-1 focus-inset rounded-sm" tabIndex={0} role="region" aria-label="NCBI 검색 조건">
      <CollectionRuleFields prefix="ncbi" value={conditions} onChange={setConditions} disabled={Boolean(queryOverride)} />
      {run.profile_snapshot_json.code && run.profile_snapshot_json.code !== "CUSTOM" && !run.profile_snapshot_json.is_custom &&
        <Button variant="text" size="xs" className="self-start" onClick={() => { setConditions(collectionForm(defaults)); setOverride(defaults.query ?? ""); setAdvanced(Boolean(defaults.query)); }}>프로파일 기본 조건으로 초기화</Button>}
      <fieldset className="min-w-0 rounded-lg border border-line bg-surface-subtle p-3 flex flex-col gap-2.5">
        <legend className="sr-only">수집 조건 (최대 건수 · NCBI 등록일 범위)</legend>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="등록일 빠른 선택">
          <span aria-hidden className="flex items-center gap-1.5 text-label-sm font-medium text-fg mr-1">
            <CalendarRange className="size-4 text-fg-subtle" /> 등록일 <span className="font-normal text-fg-muted">(선택)</span>
          </span>
          {DATE_PRESETS.map((p) => (
            <ToggleChip key={p.label} pressed={activePreset === p.label} onClick={() => applyPreset(p)}>
              {p.label}
            </ToggleChip>
          ))}
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="w-24 shrink-0">
            <label htmlFor="ncbi-max" className={labelTextClass}>최대 건수</label>
            <input id="ncbi-max" type="number" min={1} max={500} value={maxResults}
              onChange={(e) => setMaxResults(Math.max(1, Math.min(500, Number(e.target.value) || 1)))}
              className={`${inputClass} w-full`} />
          </div>
          <div className="grid grid-cols-1 min-[360px]:grid-cols-2 gap-2 min-w-0 flex-1">
          <div className="min-w-0">
            <label htmlFor="ncbi-from" className={labelTextClass}>시작</label>
            <input id="ncbi-from" type="date" value={dateFrom} max={dateTo || today()} onClick={openPicker}
              onChange={(e) => setDateFrom(e.target.value)} aria-invalid={invalidRange} aria-describedby="ncbi-range-summary"
              className={`${inputClass} w-full min-w-0 cursor-pointer`} />
          </div>
          <div className="min-w-0">
            <label htmlFor="ncbi-to" className={labelTextClass}>종료</label>
            <input id="ncbi-to" type="date" value={dateTo} min={dateFrom || undefined} max={today()} onClick={openPicker}
              onChange={(e) => setDateTo(e.target.value)} aria-invalid={invalidRange} aria-describedby="ncbi-range-summary"
              className={`${inputClass} w-full min-w-0 cursor-pointer`} />
          </div>
          </div>
          {(dateFrom || dateTo) && (
            <Button variant="text" onClick={() => applyPreset(DATE_PRESETS[0])} aria-label="등록일 범위 지우기" title="등록일 범위 지우기"
              className="w-10 px-0" icon={<X />} />
          )}
        </div>

        <p id="ncbi-range-summary" className={`flex items-center gap-1 text-body-xs ${invalidRange ? "text-fg-danger font-medium" : "text-fg-subtle"}`}>
          {invalidRange && <AlertCircle aria-hidden className="size-4 shrink-0" />}{rangeSummary}
        </p>
      </fieldset>

      <Button variant="text" onClick={() => setAdvanced((v) => !v)} aria-expanded={advanced} aria-controls="ncbi-override"
        className="self-start -ml-3 text-fg-subtle" icon={<SlidersHorizontal />}>
        {advanced ? "기본 검색식 사용" : "검색식 직접 수정 (고급)"}
      </Button>
      {advanced && (
        <div>
          <label htmlFor="ncbi-override" className="sr-only">Entrez 검색식 직접 입력</label>
          <textarea id="ncbi-override" rows={2} value={override} onChange={(e) => setOverride(e.target.value)}
            placeholder={preview?.query || "Entrez 검색식"} className={`${textareaClass} w-full font-mono resize-y`} />
        </div>
      )}

      <div className="rounded-lg bg-surface-subtle border border-line p-3 text-body-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 text-fg-subtle mb-1">
          <span className="flex items-center gap-1 font-medium"><Search aria-hidden className="size-4" /> 실행될 검색식</span>
          <span aria-live="polite">
            {previewError ? <span className="text-fg-danger font-medium">조회 실패</span>
              : previewPending ? "확인 중…"
                : preview?.estimated_count !== undefined && preview?.estimated_count !== null
                  ? <>예상 <strong className="text-fg">{preview.estimated_count.toLocaleString()}</strong>건 중 최대 {maxResults}건 수집</> : null}
          </span>
        </div>
        {hasInput ? <code className="block font-mono text-fg break-all">{(!invalidRange && preview?.query) || "…"}</code>
          : <p className="text-fg-subtle">수집할 생물종, 단백질/유전자명 또는 검색식을 입력하면 예상 건수를 미리 확인합니다.</p>}
        {preview?.is_placeholder && <p className="mt-2 text-fg-warning">자리표시자 샘플 · 입력 조건과 무관한 공개 테스트 데이터입니다{preview.fixture_profile_code ? ` (${preview.fixture_profile_code})` : ""}.</p>}
      </div>
      </div>

      {/* 실행 버튼과 비활성 이유는 조건 영역을 스크롤해도 보이도록 둔다. */}
      <div className="shrink-0 border-t border-line pt-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-body-xs text-fg-subtle">
          <span className={`flex items-center gap-1 ${previewError ? "text-fg-danger" : ""}`} role={previewError ? "alert" : "status"}>
            <span>{invalidRange ? "시작일이 종료일보다 늦습니다." : rangeError || (previewError ? "검색 조건을 확인할 수 없습니다." : !hasInput ? "검색 조건을 입력하세요." : previewPending ? "검색 확인 중…" : noResults ? "검색 결과가 없습니다." : preview?.estimated_count != null ? `예상 ${preview.estimated_count.toLocaleString()}건 · 최대 ${maxResults}건` : "검색 조건 확인됨")}</span>
            {previewError && <HelpTooltip label="검색 조건 조회 오류" content={previewError} />}
            {noResults && <HelpTooltip label="검색 결과 없음" content="이 조건에 맞는 공개 레코드가 없어 수집 버튼을 비활성화했습니다. 등록일 범위와 검색식을 확인하세요. 서버 오류 코드: NCBI_NO_RESULTS." />}
          </span>
          {previewError && !invalidRange && !rangeError && <Button size="xs" variant="tertiary" onClick={() => setPreviewAttempt((v) => v + 1)}>검색 다시 확인</Button>}
        </div>
        <Button size="md" onClick={start} busy={submitting || running}
          disabled={!hasInput || previewPending || noResults || Boolean(previewError)}
          icon={<Play />} className="w-full">
          {queued ? "수집 작업 대기 중…" : running ? "수집 작업 실행 중…" : "NCBI 서열 수집 시작"}
        </Button>
        <ActiveJobNotice jobType="NCBI_COLLECT" />
      </div>
    </Card>
  );
}
