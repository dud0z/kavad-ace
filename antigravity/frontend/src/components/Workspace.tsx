import { lazy, Suspense, useContext, useEffect, useRef, useState, type ComponentType, type LazyExoticComponent } from "react";
import { PlayCircle } from "lucide-react";
import { RunWorkspaceProvider } from "../context/RunWorkspace";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { AuthContext } from "../context/authContext";
import type { AnalysisRun } from "../types";
import { WORKSPACE_MODULES, RUN_STATUS_LABEL, type WorkspaceModuleMeta, type WorkspaceModuleProps } from "../lib/moduleRegistry";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { JOB_LABEL } from "../lib/labels";
import { countActiveJobs } from "../lib/jobStatus";
import { useUploadTransfer } from "../lib/uploadTransfer";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useWorkspaceView } from "../hooks/useWorkspaceView";
import type { WorkspaceTab } from "./PipelineStepper";
import { Button, HelpTooltip } from "./ui";
import { ErrorBoundary } from "./ErrorBoundary";
import { LoadFeedback } from "./LoadFeedback";
import { JobPanel, JOB_PANEL_DOCK_QUERY } from "./JobPanel";

export function Workspace({ run, onNewRun, maxUploadMb }: { run: AnalysisRun; onNewRun: () => void; maxUploadMb?: number }) {
  return (
    <ErrorBoundary key={run.id}>
    <RunWorkspaceProvider run={run} maxUploadMb={maxUploadMb}>
      <WorkspaceBody onNewRun={onNewRun} />
    </RunWorkspaceProvider>
    </ErrorBoundary>
  );
}

const MODULE_VIEWS = Object.fromEntries((WORKSPACE_MODULES satisfies readonly WorkspaceModuleMeta[])
  .map(module => [module.key, lazy<ComponentType<WorkspaceModuleProps>>(module.load)])) as Record<WorkspaceTab, LazyExoticComponent<ComponentType<WorkspaceModuleProps>>>;

function readPinned(key: string): boolean {
  try { return localStorage.getItem(key) === "1"; } catch { return false; }
}
function storePinned(key: string, pinned: boolean) {
  try { localStorage.setItem(key, pinned ? "1" : "0"); } catch { /* 저장하지 못해도 현재 화면에서는 그대로 동작한다. */ }
}

function WorkspaceBody({ onNewRun }: { onNewRun: () => void }) {
  const auth = useContext(AuthContext);
  const { run, summary, error, loading, refresh } = useRunWorkspace();
  // 보고 있는 모듈·하위 화면·필터·작업은 주소가 기준이다. 뒤로 가기와 공유 링크가 같은 화면을 연다.
  const view = useWorkspaceView(run);
  const { tab } = view;
  const contentViewport = useRef<HTMLDivElement>(null);
  useEffect(() => { if (contentViewport.current) contentViewport.current.scrollTop = 0; }, [tab]);

  // 작업 패널: 넓은 화면에서는 본문 옆에 고정하고 열림 상태를 기억한다.
  // 그보다 좁으면 가운데 화면의 폭을 줄이지 않도록 필요할 때만 대화상자로 연다.
  const docked = useMediaQuery(JOB_PANEL_DOCK_QUERY);
  const pinKey = `kavad.jobPanel:${auth?.user.id ?? "guest"}`;
  const [panelOpen, setPanelOpen] = useState(() => view.jobId !== null || (docked && readPinned(pinKey)));
  const showJobs = (jobId?: string) => {
    setPanelOpen(true);
    if (docked) storePinned(pinKey, true);
    if (jobId) view.selectJob(jobId);
  };
  const hideJobs = () => {
    setPanelOpen(false);
    if (docked) storePinned(pinKey, false);
    view.selectJob(null);
  };

  const state = { data: summary, error, loading, reload: refresh };
  const ModuleView = MODULE_VIEWS[tab];
  // 모듈 탐색은 왼쪽, 작업 패널은 오른쪽에 두고 그 사이 전체를 분석 화면에 쓴다.
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col lg:flex-row">
      <WorkspaceSidebar current={tab} onSelect={view.selectTab}
        jobs={{ open: panelOpen, docked, show: showJobs, hide: hideJobs }}
        renderStatus={open => <WorkspaceStatus layout="sidebar" onOpenJobs={open} onNewRun={onNewRun} />} />
      <div ref={contentViewport} className="min-w-0 flex-1 p-4 md:p-5 lg:min-h-0 lg:overflow-auto">
      {!summary && <LoadFeedback resource={state} label="분석 상태" />}
      {summary && <>
      {/* 선택 모듈의 접근성 탭 패널 */}
      <div role="tabpanel" id={`ws-panel-${tab}`} aria-labelledby={`ws-tab-${tab}`} tabIndex={0}
        className="min-w-0 lg:h-full rounded-xl focus-visible:shadow-none focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2">
        <Suspense fallback={<p role="status" className="p-4 text-body-sm">분석 모듈을 불러오는 중입니다…</p>}>
          <ModuleView onNavigate={(next, sub) => view.open(next, sub ?? null)} initialFilter={view.filter} onFilterChange={view.setFilter}
            sub={view.sub} onSubChange={view.selectSub} />
        </Suspense>
      </div></>}
      </div>
      <JobPanel open={panelOpen} docked={docked} selectedId={view.jobId} onSelect={view.selectJob} onClose={hideJobs}
        onOpenModule={target => view.open(target.tab, target.sub ?? null)} />
    </div>
  );
}

const RUN_STATUS = RUN_STATUS_LABEL;
const JOB_STATUS: Record<string, string> = {
  QUEUED: "대기", RUNNING: "실행 중", SUCCEEDED: "완료", FAILED: "실패",
  CANCEL_REQUESTED: "취소 중", CANCELLED: "취소됨",
};

/** 이미 조회한 회차·작업 상태를 표시한다. 추가 조회나 분석은 실행하지 않는다. */
export function WorkspaceStatus({ onOpenJobs, onNewRun, layout = "inline" }: { onOpenJobs: (jobId?: string) => void; onNewRun?: () => void; layout?: "inline" | "sidebar" }) {
  const { run, summary, jobs, loading, error, refresh } = useRunWorkspace();
  // 업로드 화면을 떠나 있어도 진행 중인 파일 전송을 알 수 있게 한다.
  const transfer = useUploadTransfer(run.id);
  const transferred = transfer?.active && transfer.session
    ? Math.floor(Math.min(transfer.session.received_bytes, transfer.session.size_bytes) / Math.max(transfer.session.size_bytes, 1) * 100) : null;
  const recent = [...jobs].sort((a, b) => (Date.parse(b.queued_at) || 0) - (Date.parse(a.queued_at) || 0)).slice(0, 2);
  const counts: [string, number | "—"][] = summary ? [
    ["진행", countActiveJobs(summary.jobs) - (summary.jobs.QUEUED ?? 0)],
    ["대기", summary.jobs.QUEUED ?? 0], ["실패", summary.jobs.FAILED ?? 0],
  ] : [["진행", "—"], ["대기", "—"], ["실패", "—"]];
  const stateLabel = summary ? RUN_STATUS[summary.status] ?? "상태 미확인" : loading ? "상태 확인 중" : "상태 미확인";
  return <section aria-label="현재 작업 현황" className={`shrink-0 flex rounded-lg border border-line bg-surface px-3 text-body-xs ${layout === "sidebar" ? "flex-col items-stretch gap-2 py-3" : "flex-wrap items-center gap-x-3 gap-y-1 py-1"}`}>
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
      <h2 className="font-bold text-fg-bolder">분석 #{run.id}</h2>
      <span className="text-fg-subtle">{stateLabel}</span>
    </div>
    <dl aria-label="작업 상태별 건수" className="flex flex-wrap items-center gap-2">
      {counts.map(([label, count]) => <div key={label} className="flex items-center gap-1">
        <dt className={label === "실패" && Number(count) > 0 ? "text-fg-danger" : "text-fg-subtle"}>{label}</dt>
        <dd className="font-mono font-bold tabular-nums text-fg" aria-label={`${label} ${count}건`}>{count}</dd>
      </div>)}
    </dl>
    {summary && recent.length > 0 && <ul aria-label="최근 작업" className={`flex min-w-0 gap-x-3 gap-y-1 ${layout === "sidebar" ? "flex-col items-start" : "flex-1 flex-wrap items-center"}`}>
      {recent.map((job) => {
        const progress = job.status === "RUNNING"
          ? Number.isFinite(job.progress) && job.progress >= 0 && job.progress <= 100 ? ` ${job.progress}%` : " 진행률 미확인"
          : "";
        const text = `${JOB_LABEL[job.job_type] ?? job.job_type} · ${JOB_STATUS[job.status] ?? "상태 미확인"}${progress}`;
        return <li key={job.id} className="min-w-0 max-w-full lg:max-w-48"><button type="button" onClick={() => onOpenJobs(job.id)}
          title={text}
          aria-haspopup="dialog" aria-label={`${text} 작업 상세 열기`}
          className={`max-w-full truncate rounded-sm text-left underline decoration-line-dark underline-offset-4 focus-inset hover:text-fg-primary ${job.status === "FAILED" ? "text-fg-danger" : "text-fg"}`}>{text}</button></li>;
      })}
    </ul>}
    {summary && !recent.length && <span className="text-fg-muted">작업 없음</span>}
    {transfer?.active && <span className="text-fg-primary">파일 전송 중{transferred !== null && ` · ${transferred}%`} · 서열 분석의 데이터 수집에서 확인</span>}
    <RunBanners onNewRun={onNewRun} />
    {error ? <span className="inline-flex items-center text-fg-danger">
      <span>{summary ? "갱신 실패 · 마지막 확인값" : "조회 실패"}</span>
      <HelpTooltip compact label="분석 상태 조회 오류" content={error} />
    </span>
      : summary && loading ? <span className="text-fg-muted">갱신 중</span> : null}
    {error && summary && <Button size="xs" variant="text" onClick={() => void refresh()}>상태 다시 조회</Button>}
    <Button size="xs" variant="text" className="ml-auto" disabled={!summary} aria-haspopup="dialog" onClick={() => onOpenJobs()}>작업 목록</Button>
  </section>;
}

function RunBanners({ onNewRun }: { onNewRun?: () => void }) {
  const { summary } = useRunWorkspace();
  if (!summary) return null;
  const banners = [];
  if (summary.adapter_mode === "mock") {
    banners.push(
      <span key="mock" role="note" className="inline-flex items-center rounded-sm bg-warning-5 px-2 text-fg-warning">
        <span><strong>샘플 데이터 모드</strong> · 연구 결과 사용 금지</span>
        <HelpTooltip compact label="샘플 데이터 모드" content="NCBI/RCSB의 저장된 응답 파일을 재생하는 화면 테스트용입니다. 실제 조회 결과가 아니며, 예측 샘플도 입력에 맞춰 새로 계산되지 않습니다. 조회 조건에 따라 저장된 샘플과 표시 내용이 다를 수 있습니다." />
      </span>,
    );
  } else if (summary.sequences.mock > 0) {
    banners.push(
      <span key="legacy" role="note" className="inline-flex items-center rounded-sm bg-warning-5 px-2 text-fg-warning">
        <strong>샘플 서열 {summary.sequences.mock}건 포함</strong>
        <HelpTooltip compact label="샘플 서열 포함" content="실제 수집이 아닌 샘플 서열이 포함되어 있습니다. 연구 결과로 사용하지 마세요. 실제 조회는 새 분석에서 시작하세요." />
      </span>,
    );
  }
  if (summary.profile.outdated) {
    banners.push(
      <span key="outdated" role="note" className="inline-flex flex-wrap items-center gap-1 text-fg-info">
        이전 설정 {summary.profile.code} v{summary.profile.version}
        <HelpTooltip compact label="프로파일 버전" content={`현재 결과에는 생성 당시의 설정이 유지됩니다. 최신 버전 v${summary.profile.latest_version}을 사용하려면 새 분석을 만드세요.`} />
        {onNewRun && <Button variant="text" size="xs" onClick={onNewRun} icon={<PlayCircle />}>최신 설정으로 새 분석</Button>}
      </span>,
    );
  }
  return <>{banners}</>;
}
