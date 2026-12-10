import { useState, type FormEvent } from "react";
import { Plus, RefreshCw, Search } from "lucide-react";
import { getResultsDashboard } from "../api";
import { useLoader } from "../hooks/useLoader";
import { usePolling } from "../hooks/usePolling";
import { formatTime } from "../lib/format";
import { inputClass, labelTextClass, linkClass, tbl } from "../lib/styles";
import { workspaceHref, workspaceResultHref } from "../lib/workspaceRoute";
import { mdSummaryText } from "../lib/md";
import type { AntigenProfile, DashboardResult } from "../types";
import { LoadFeedback } from "./LoadFeedback";
import { PageLink } from "./PageLink";
import { Badge, Button, EmptyState } from "./ui";

const LIMIT = 10;
const states = { both: "B·T 모두 등록", partial: "일부 결과 등록", none: "결과 없음" };
const sourceLabels = { sample: "샘플", external: "외부 자료", computed: "실행 결과", unknown: "출처 확인 필요", placeholder: "자리표시자 포함" };

export function ResultsDashboard({ profiles, onCreate }: { profiles: AntigenProfile[]; onCreate: () => void }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [profileId, setProfileId] = useState("");
  const [state, setState] = useState("all");
  const [offset, setOffset] = useState(0);
  const result = useLoader(() => getResultsDashboard({ q: query, profile_id: profileId ? Number(profileId) : undefined,
    state, offset, limit: LIMIT }), [query, profileId, state, offset], { keepPreviousData: false });
  const active = result.data?.items.some(row => row.active_runs.length > 0) ?? false;
  // 정지 중인 목록에도 다른 사용자의 결과 등록이 반영되며 숨긴 탭에서는 조회하지 않는다.
  usePolling(result.reload, active ? 5000 : 30000, true, { immediate: false });
  const submit = (event: FormEvent) => { event.preventDefault(); setOffset(0); setQuery(search.trim()); };
  const data = result.data;
  return <section aria-labelledby="results-title" className="min-w-0 space-y-4">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div><h2 id="results-title" className="text-heading-sm font-bold text-fg-bolder">프로젝트별 분석 결과</h2>
        <p className="mt-1 text-body-sm text-fg-subtle">공동 프로젝트에서 가장 최근에 결과가 등록된 회차를 확인하세요.</p></div>
      <div className="flex flex-wrap gap-2">
        <Button variant="tertiary" size="sm" icon={<RefreshCw />} busy={result.loading} onClick={() => void result.reload()}>결과 새로고침</Button>
        <Button size="sm" icon={<Plus />} onClick={onCreate}>프로젝트 만들기</Button>
      </div>
    </div>
    <form onSubmit={submit} aria-label="분석 결과 검색" className="flex flex-wrap items-end gap-3 rounded-lg border border-line bg-surface p-4">
      <div className="min-w-0 flex-[2] basis-64"><label htmlFor="result-search" className={labelTextClass}>프로젝트 검색</label>
        <input id="result-search" type="search" maxLength={150} placeholder="프로젝트·프로파일·소유자" className={`${inputClass} w-full`}
          value={search} onChange={event => setSearch(event.target.value)} /></div>
      <div className="min-w-0 flex-1 basis-48"><label htmlFor="result-profile" className={labelTextClass}>프로파일</label>
        <select id="result-profile" className={`${inputClass} w-full`} value={profileId} onChange={event => { setProfileId(event.target.value); setOffset(0); }}>
          <option value="">전체 프로파일</option>{profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
        </select></div>
      <div className="min-w-0 flex-1 basis-40"><label htmlFor="result-state" className={labelTextClass}>결과 등록 상태</label>
        <select id="result-state" className={`${inputClass} w-full`} value={state} onChange={event => { setState(event.target.value); setOffset(0); }}>
          <option value="all">전체 상태</option>{Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></div>
      <Button type="submit" size="sm" variant="secondary" icon={<Search />}>검색</Button>
      <Button type="button" size="sm" variant="text" onClick={() => { setSearch(""); setQuery(""); setProfileId(""); setState("all"); setOffset(0); }}>초기화</Button>
    </form>
    <LoadFeedback resource={result} label="분석 결과" />
    {data && <>
      {/* 건수는 표 바로 위 한 줄에 모아, 표를 밀어내는 큰 타일을 두지 않는다. */}
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 text-body-sm">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
          <p role="status">검색 결과 <strong className="text-fg-bolder">{data.total.toLocaleString()}</strong>개 프로젝트</p>
          <dl aria-label="조회 범위의 프로젝트 현황" className="flex flex-wrap items-center gap-x-4 gap-y-1 text-body-xs text-fg-subtle">
            {[["결과 있음", data.counts.with_results], ["B·T 모두 등록", data.counts.both_registered], ["결과 등록 전", data.counts.without_results]].map(([label, value]) =>
              <div key={label} className="flex items-baseline gap-1"><dt>{label}</dt><dd className="font-mono font-bold text-fg">{value}</dd></div>)}
          </dl>
        </div>
        <p className="text-body-xs text-fg-subtle">B·T 수치는 잔기 수입니다. 샘플은 출처 배지로 구분합니다.</p>
      </div>
      {data.items.length ? <div className={tbl.wrap} role="region" aria-label="프로젝트 분석 결과 표" tabIndex={0}>
        <table className={`${tbl.table} min-w-[1040px]`}>
          <caption className="sr-only">프로젝트별 현재 결과 회차와 원본 좌표 기준 잔기 수. 미등록·확인 필요는 0개와 구분합니다.</caption>
          <thead className={tbl.thead}><tr>{["프로젝트 / 프로파일", "결과 회차 / 상태", "구조", "MD", "B-cell", "T-cell", "B·T 동시", "결과 등록일", "상세 보기"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
          <tbody>{data.items.map(row => <ResultRow key={row.project_id} row={row} />)}</tbody>
        </table>
      </div> : <EmptyState><p>{query || profileId || state !== "all" ? "조건에 맞는 프로젝트가 없습니다. 검색 조건을 변경해 주세요." : "등록된 프로젝트가 없습니다. 첫 프로젝트에서 분석을 시작하세요."}</p></EmptyState>}
      <div className="flex flex-wrap items-center justify-between gap-3 text-body-xs text-fg-subtle">
        <p>동일 체인·잔기 번호·삽입 코드로 집계하며, 자리표시자는 잔기 수에서 제외합니다.</p>
        {data.total > 0 && <nav aria-label="분석 결과 페이지" className="flex items-center gap-3">
          <Button size="xs" variant="tertiary" disabled={data.offset === 0 || result.loading} onClick={() => setOffset(Math.max(0, data.offset - LIMIT))}>이전</Button>
          <span>{Math.floor(data.offset / LIMIT) + 1} / {Math.ceil(data.total / LIMIT)}페이지</span>
          <Button size="xs" variant="tertiary" disabled={data.offset + LIMIT >= data.total || result.loading} onClick={() => setOffset(data.offset + LIMIT)}>다음</Button>
        </nav>}
      </div>
    </>}
  </section>;
}

function ResultRow({ row }: { row: DashboardResult }) {
  const mdText = mdSummaryText(row.md);
  const count = (value: number | null, registered: boolean) => value == null ? <span className="text-body-xs">{registered ? "확인 필요" : "미등록"}</span> : <span className="font-mono tabular-nums">{value.toLocaleString()}</span>;
  const fallback = row.latest_run_id === null ? workspaceHref({ projectId: row.project_id }) : workspaceResultHref(row.project_id, row.latest_run_id, "step1");
  const primary = row.run_id === null ? fallback : workspaceResultHref(row.project_id, row.run_id,
    row.bcell_registered || row.tcell_registered ? "step4" : row.structure?.tab ?? "step1");
  return <tr className={tbl.tr}>
    <th scope="row" className={`${tbl.td} min-w-56 max-w-72 text-left`}>
      <PageLink href={primary} className={`${linkClass} block break-words font-bold`}>{row.project_name}</PageLink>
      <span className="mt-1 block text-body-xs">{!row.profile_code || row.profile_code === "CUSTOM" ? "자유 설정" : <>{row.profile_name} · v{row.profile_version ?? "?"}</>}</span>
      <span className="block text-body-xs">{row.target_protein ?? "대상 미확인"} · {row.owner_name || "소유자 미확인"}</span>
    </th>
    <td className={`${tbl.td} min-w-48`}>
      {row.run_id !== null && <span className="mb-1 block text-body-xs">분석 #{row.run_id}{row.run_label && ` · ${row.run_label}`}</span>}
      <Badge tone={row.state === "both" ? "info" : "gray"}>{states[row.state]}</Badge>
      <div className="mt-1 flex max-w-64 flex-wrap gap-1">{row.sources.map(source => <Badge key={source} tone={source === "sample" || source === "placeholder" ? "warning" : "gray"}>{sourceLabels[source]}</Badge>)}</div>
      {row.active_runs.map(active => <PageLink key={active.run_id} href={workspaceResultHref(row.project_id, active.run_id, "step1")}
        className={`${linkClass} mt-1 block text-body-xs`}>분석 #{active.run_id} · 진행·대기 {active.jobs}건</PageLink>)}
    </td>
    <td className={tbl.td}>{row.structure ? <Badge tone="info">등록</Badge> : <span className="text-body-xs">미등록</span>}</td>
    <td className={`${tbl.td} min-w-40 text-body-xs`}>{mdText && row.run_id !== null
      ? <><PageLink className={`${linkClass} inline-flex min-h-8 items-center`} href={workspaceResultHref(row.project_id, row.run_id, "md")} aria-label={`${row.project_name} MD 결과 보기`}>{mdText}</PageLink>
        <span className="mt-1 block text-fg-subtle">{row.md?.duration_ns ?? "—"} ns · 평균 RMSF {row.md?.mean_rmsf_angstrom?.toFixed(2) ?? "—"} Å</span></>
      : <span>MD 결과 없음</span>}</td>
    <td className={tbl.td}>{count(row.bcell_count, row.bcell_registered)}</td>
    <td className={tbl.td}>{count(row.tcell_count, row.tcell_registered)}</td>
    <td className={tbl.td}>{row.run_id !== null && row.both_count !== null
      ? <PageLink href={workspaceResultHref(row.project_id, row.run_id, "step4", "both")} className={`${linkClass} inline-flex min-h-8 items-center font-mono font-bold`}
        aria-label={`${row.project_name} B·T 동시 해당 잔기 ${row.both_count}개 보기`}>{row.both_count.toLocaleString()}</PageLink>
      : count(null, row.bcell_registered && row.tcell_registered)}</td>
    <td className={`${tbl.td} whitespace-nowrap text-body-xs`}>{row.updated_at ? <time dateTime={row.updated_at}>{formatTime(row.updated_at)}</time> : "—"}</td>
    <td className={`${tbl.td} min-w-28`}><div className="flex flex-col items-start gap-1">
      {row.run_id !== null && (row.bcell_registered || row.tcell_registered) && <PageLink className={`${linkClass} inline-flex min-h-8 items-center`} href={workspaceResultHref(row.project_id, row.run_id, "step4")} aria-label={`${row.project_name} 결과 보기`}>결과 보기</PageLink>}
      {row.run_id !== null && row.structure && <PageLink className={`${linkClass} inline-flex min-h-8 items-center`} href={workspaceResultHref(row.project_id, row.run_id, row.structure.tab)} aria-label={`${row.project_name} 구조 보기`}>구조 보기</PageLink>}
      {row.run_id === null && <PageLink className={`${linkClass} inline-flex min-h-8 items-center`} href={fallback} aria-label={`${row.project_name} 작업 시작`}>작업 시작</PageLink>}
    </div></td>
  </tr>;
}
