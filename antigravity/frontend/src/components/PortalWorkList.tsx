import { RUN_STATUS_LABEL } from "../lib/moduleRegistry";
import { useState } from "react";
import { Plus, RefreshCw } from "lucide-react";
import { getProjects, getProjectRuns, getRunSummary } from "../api";
import { useLoader } from "../hooks/useLoader";
import { usePolling } from "../hooks/usePolling";
import { formatTime } from "../lib/format";
import { projectDisplayName } from "../lib/labels";
import { mdSummaryText } from "../lib/md";
import { countActiveJobs } from "../lib/jobStatus";
import { inputClass, tbl } from "../lib/styles";
import type { Project } from "../types";
import { LoadFeedback } from "./LoadFeedback";
import { Badge, Button, EmptyState } from "./ui";

const PAGE_SIZE = 6;
const RUN_STATUS = RUN_STATUS_LABEL;

interface Props {
  onOpen: (projectId: number, runId: number | null) => void;
  onCreate: () => void;
  refreshKey?: number;
}

export function PortalWorkList({ onOpen, onCreate, refreshKey = 0 }: Props) {
  const projects = useLoader(() => getProjects(), [refreshKey]);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0);
  const query = search.trim().toLocaleLowerCase();
  const filtered = (projects.data ?? []).filter((project) =>
    [project.name, projectDisplayName(project), project.owner_name, project.profile?.name, project.profile?.code]
      .some((value) => value?.toLocaleLowerCase().includes(query)),
  );
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const visible = filtered.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);

  return <section aria-labelledby="portal-work-title" className="min-w-0 space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 id="portal-work-title" className="text-heading-xs font-bold text-fg-bolder">작업 목록</h2>
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label="작업 목록 검색" type="search" value={search} placeholder="프로젝트·프로파일·소유자 검색"
          className={`${inputClass} w-full sm:w-64`} onChange={(event) => { setSearch(event.target.value); setPage(0); }} />
        <Button variant="tertiary" size="sm" busy={projects.loading} icon={<RefreshCw />}
          onClick={() => { setRevision((value) => value + 1); void projects.reload(); }}>새로고침</Button>
        <Button size="sm" icon={<Plus />} onClick={onCreate}>프로젝트 만들기</Button>
      </div>
    </div>
    <LoadFeedback resource={projects} label="작업 목록" />
    {projects.data !== null && visible.length > 0 && <div className={`${tbl.wrap} max-h-[32rem]`} tabIndex={0} role="region" aria-label="프로젝트 작업 표">
      <table className={`${tbl.table} min-w-[790px]`}>
        <caption className="sr-only">공동 프로젝트의 최신 회차. 진행 건수는 취소 중인 작업을 포함합니다.</caption>
        <thead className={`${tbl.thead} sticky top-0 z-10`}><tr>
          {["프로젝트 / 프로파일", "소유자", "최근 회차", "상태", "진행 / 대기 / 실패", "회차 시각", "작업"].map((label) => <th key={label} scope="col" className={`${tbl.th} py-2`}>{label}</th>)}
        </tr></thead>
        <tbody>{visible.map((project) => <WorkRow key={`${refreshKey}:${revision}:${project.id}`} project={project} onOpen={onOpen} />)}</tbody>
      </table>
    </div>}
    {!projects.loading && !projects.error && projects.data !== null && visible.length === 0 && <EmptyState>
      <p>{query ? "검색 결과가 없습니다." : "등록된 프로젝트가 없습니다."}</p>
      {!query && <span className="mt-3 block"><Button size="sm" onClick={onCreate}>첫 프로젝트 만들기</Button></span>}
    </EmptyState>}
    {projects.data !== null && filtered.length > 0 && <nav aria-label="작업 목록 페이지" className="flex items-center justify-end gap-3 text-body-xs text-fg-subtle">
      <span aria-live="polite">{filtered.length}개 · {currentPage + 1} / {pageCount}페이지</span>
      <Button size="xs" variant="tertiary" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>이전</Button>
      <Button size="xs" variant="tertiary" disabled={currentPage + 1 >= pageCount} onClick={() => setPage(currentPage + 1)}>다음</Button>
    </nav>}
  </section>;
}

function WorkRow({ project, onOpen }: { project: Project; onOpen: Props["onOpen"] }) {
  const runs = useLoader(() => getProjectRuns(project.id), [project.id], { keepPreviousData: false });
  const latest = [...(runs.data ?? [])].sort((a, b) => b.id - a.id)[0];
  const detail = useLoader(() => latest ? getRunSummary(latest.id) : Promise.resolve(null), [latest?.id], {
    autoLoad: Boolean(latest), keepPreviousData: false,
  });
  const summary = detail.data;
  const active = countActiveJobs(summary?.jobs) > 0;
  usePolling(detail.reload, 5000, active, { immediate: false });
  const noRuns = runs.data?.length === 0 && !runs.error && !runs.loading;
  const latestTime = latest?.completed_at || latest?.started_at;
  const validTime = latestTime && Number.isFinite(Date.parse(latestTime));
  const count = (value: number | undefined) => value === undefined ? 0 : Number.isSafeInteger(value) && value >= 0 ? value : "—";
  const counts = summary ? [
    countActiveJobs(summary.jobs) - (summary.jobs.QUEUED ?? 0), summary.jobs.QUEUED, summary.jobs.FAILED,
  ].map(count) : null;
  const runUnavailable = runs.loading || Boolean(runs.error) || runs.data === null;
  const stateLabel = runs.error ? "회차 조회 실패" : noRuns ? "회차 없음" : runs.loading || (latest && detail.loading && !summary)
    ? "확인 중" : detail.error ? "상태 조회 실패" : summary ? RUN_STATUS[summary.status] ?? "미확인" : "미확인";
  const displayName = projectDisplayName(project);

  return <tr className={tbl.tr} aria-label={`${project.name} 작업`}>
    <th scope="row" className={`${tbl.td} max-w-64 py-2 text-left`}>
      <span className="block truncate font-bold text-fg-bolder" title={displayName}>{displayName}</span>
      <span className="block truncate text-body-xs" title={project.profile?.name}>{!project.profile || project.profile.code === "CUSTOM" ? "자유 설정" : project.profile.name}</span>
    </th>
    <td className={`${tbl.td} max-w-36 py-2 break-all text-body-xs`}>{project.owner_name || "미확인"}</td>
    <td className={`${tbl.td} py-2 whitespace-nowrap font-mono text-body-xs`}>{latest ? `#${latest.id}` : runs.loading ? "확인 중" : "—"}</td>
    <td className={`${tbl.td} py-2`}>
      <Badge tone={runs.error || detail.error ? "danger" : "gray"}>{stateLabel}</Badge>
      {mdSummaryText(summary?.md) && <span className="mt-1 block text-body-xs">{mdSummaryText(summary?.md)}</span>}
      {summary && detail.error && <span className="block text-body-xs">마지막 확인값</span>}
      {(runs.error || (latest && detail.error)) && <Button size="xs" variant="text" busy={runs.error ? runs.loading : detail.loading}
        aria-label={`${project.name} ${runs.error ? "회차" : "상태"} 다시 시도`}
        onClick={() => void (runs.error ? runs.reload() : detail.reload())}>다시 시도</Button>}
    </td>
    <td className={`${tbl.td} py-2 whitespace-nowrap font-mono text-body-xs`} aria-label={counts ? `진행 ${counts[0]} / 대기 ${counts[1]} / 실패 ${counts[2]}` : "작업 건수 미확인"}>
      {counts ? <>{counts[0]} / {counts[1]} / <span className={Number(counts[2]) > 0 ? "font-bold text-fg-danger" : ""}>{counts[2]}</span></> : "— / — / —"}
    </td>
    <td className={`${tbl.td} py-2 whitespace-nowrap text-body-xs`}>{validTime ? <time dateTime={latestTime} title={latest?.completed_at ? "회차 종료 시각" : "회차 생성 시각"}>{formatTime(latestTime)}</time> : "—"}</td>
    <td className={`${tbl.td} py-2`}><Button size="xs" variant="secondary" disabled={runUnavailable}
      aria-label={`${project.name} 작업 열기`} onClick={() => onOpen(project.id, latest?.id ?? null)}>열기</Button></td>
  </tr>;
}
