import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle, ChevronRight, Clock, RefreshCw, RotateCcw, X, XCircle } from "lucide-react";
import { cancelJob, getJob, retryJob } from "../api";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { useToast } from "../context/toastContext";
import { errorText, formatClock, formatTime } from "../lib/format";
import { usePolling } from "../hooks/usePolling";
import { useLoader } from "../hooks/useLoader";
import { LoadFeedback } from "./LoadFeedback";
import { JOB_LABEL } from "../lib/labels";
import { isActiveJobStatus } from "../lib/jobStatus";
import { isExecutionPending, jobExecutionLabel } from "../lib/jobExecution";
import { jobErrorTitle } from "../lib/jobErrors";
import { suggestedRetryGrade } from "../lib/jobResources";
import { jobTarget, type JobTarget } from "../lib/jobTargets";
import { WORKSPACE_MODULES } from "../lib/moduleRegistry";
import type { Job, JobStatus } from "../types";
import { Alert, Badge, Button, Modal } from "./ui";
import { JobExecutionFeedback } from "./JobExecutionFeedback";
import { JobRetryGrade } from "./JobRetryGrade";
import { JobFailureAlert } from "./JobFailureAlert";

/** 이 폭부터는 패널을 본문 옆에 고정해도 가운데 화면이 넓은 화면 배치(1024px 이상)를 유지한다. */
export const JOB_PANEL_DOCK_QUERY = "(min-width: 96rem)";
export const JOB_PANEL_ID = "job-panel";

function StatusBadge({ job }: { job: Job }) {
  const { status } = job;
  const executionLabel = jobExecutionLabel(job);
  if (executionLabel) return <Badge tone={job.result_committed && job.execution?.state !== "UNVERIFIED" ? "info" : "warning"}>{executionLabel}</Badge>;
  switch (status) {
    case "SUCCEEDED":
      return <Badge tone="success"><CheckCircle aria-hidden />완료</Badge>;
    case "RUNNING":
      return <Badge tone="info"><RefreshCw aria-hidden className="animate-spin" />실행 중</Badge>;
    case "QUEUED":
      return <Badge tone="warning"><Clock aria-hidden />대기 중</Badge>;
    case "FAILED":
      return <Badge tone="danger"><AlertTriangle aria-hidden />실패</Badge>;
    case "CANCEL_REQUESTED":
      return <Badge tone="warning"><Clock aria-hidden />취소 중</Badge>;
    case "CANCELLED":
      return <Badge><XCircle aria-hidden />취소됨</Badge>;
    default:
      return <Badge>{status}</Badge>;
  }
}

function resultLines(job: Job): [string, string][] {
  const r = job.result_json || {};
  const fmt = (v: unknown) => (Array.isArray(v) ? (v.length ? v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ") : "없음") : String(v));
  const pick = (pairs: [string, string][]) =>
    pairs.filter(([k]) => r[k] !== undefined && r[k] !== null).map(([k, label]) => [label, fmt(r[k])] as [string, string]);
  const sampleMode: [string, string][] = r.adapter_mode === "mock" ? [["데이터", "샘플"]] : [];
  switch (job.job_type) {
    case "NCBI_COLLECT":
      return [...sampleMode, ...pick([["query", "검색식"], ["total_hits", "전체 검색 결과"], ["fetched", "수신"],
        ["ingested", "신규 적재"], ["duplicates", "중복 제외"], ["unmapped_hosts", "미매핑 숙주"], ["conflicts", "중복키 충돌"]])];
    case "ALIGNMENT":
      return [
        ...(r.reference ? [["참조", `${r.reference.name ?? ""} ${r.reference.accession ?? ""}`.trim()] as [string, string]] : []),
        ...pick([["engine", "엔진"], ["engine_version", "엔진 버전"], ["total_sequences", "정렬 서열"],
          ["excluded", "제외"], ["msa_length", "MSA 길이"], ["restricted", "내보내기 제한 전파"]]),
      ];
    case "RCSB_SEARCH":
      return [...sampleMode, ...pick([["query", "검색어"], ["max_resolution", "최대 해상도(Å)"], ["total_hits", "전체 검색 결과"],
        ["stored", "저장된 구조"], ["failed", "실패"]])];
    case "CHAIN_EXTRACT":
      return pick([["pdb_id", "PDB"], ["chain_id", "체인"], ["residues", "잔기"], ["atoms", "원자"], ["format", "형식"], ["sha256", "SHA-256"]]);
    default:
      return Object.entries(r).slice(0, 8).map(([k, v]) => [k, fmt(v)]);
  }
}

function JobProgress({ job, className = "" }: { job: Job; className?: string }) {
  const pct = Number.isFinite(job.progress) ? Math.max(0, Math.min(100, job.progress)) : undefined;
  return <span role="progressbar" aria-label="진행률" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}
    aria-valuetext={pct === undefined ? "진행률 미확인" : `${pct}%`}
    className={`block w-full bg-gray-10 h-1.5 rounded-full overflow-hidden ${className}`}>
    <span className={`block h-full transition-all duration-300 ${job.status === "FAILED" ? "bg-danger-50" : "bg-primary-50"}`}
      style={{ width: `${pct ?? 0}%` }} />
  </span>;
}

export interface JobPanelProps {
  open: boolean;
  /** 넓은 화면에서는 본문 옆에 붙는 비모달 패널로, 그 밖에는 본문 폭을 줄이지 않도록 대화상자로 연다. */
  docked?: boolean;
  selectedId: string | null;
  onSelect: (jobId: string | null) => void;
  onClose: () => void;
  /** 작업을 실행한 모듈 화면으로 이동한다. 없으면 이동 버튼을 표시하지 않는다. */
  onOpenModule?: (target: JobTarget) => void;
}

/**
 * 작업 목록·상세·로그. 완료 알림이 동작하도록 닫혀 있어도 항상 마운트해 둔다.
 * 대화상자에서는 목록과 상세를 나란히, 고정 패널에서는 좁은 폭에 맞춰 목록 → 상세 순서로 보여 준다.
 */
export function JobPanel({ open, docked = false, selectedId, onSelect, onClose, onOpenModule }: JobPanelProps) {
  const { jobs, refresh } = useRunWorkspace();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [cancelRequestedIds, setCancelRequestedIds] = useState<ReadonlySet<string>>(new Set());
  const [pendingRetry, setPendingRetry] = useState<{ jobId: string; jobType: string } | null>(null);
  const [retrySelection, setRetrySelection] = useState({ jobId: "", grade: "" });
  const seen = useRef<Set<string>>(new Set());
  const logRef = useRef<HTMLPreElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const latest = useRef({ open, docked, onSelect });
  useEffect(() => { latest.current = { open, docked, onSelect }; });

  // 종료 시 결과 토스트. 대화상자가 열려 있으면 방금 시작한 작업을 바로 보여 준다.
  // 고정 패널은 목록이 전체 작업을 계속 보여 주므로 보고 있는 화면을 바꾸지 않는다.
  const prevStatus = useRef<Record<string, JobStatus>>({});
  useEffect(() => {
    const fresh = jobs.find((j) => !seen.current.has(j.id) && isActiveJobStatus(j.status));
    jobs.forEach((j) => {
      const before = prevStatus.current[j.id];
      if (before && isActiveJobStatus(before) && !isActiveJobStatus(j.status)) {
        const label = JOB_LABEL[j.job_type] ?? j.job_type;
        if (j.status === "SUCCEEDED") toast.success(`${label} 완료`, j.id);
        else if (j.status === "FAILED") toast.error(`${label} 실패 · ${jobErrorTitle(j.error_class)}`, j.error_message);
      }
      prevStatus.current[j.id] = j.status;
    });
    if (fresh && seen.current.size > 0 && latest.current.open && !latest.current.docked) latest.current.onSelect(fresh.id);
    jobs.forEach((j) => seen.current.add(j.id));
  }, [jobs, toast]);

  // 사용자가 연 패널은 초점을 패널로 옮기고, 닫으면 열었던 자리로 돌려준다. 복원된 패널은 초점을 가져가지 않는다.
  const wasOpen = useRef(open);
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    if (!docked || open === wasOpen.current) { wasOpen.current = open; return; }
    wasOpen.current = open;
    if (open) { opener.current = document.activeElement; panelRef.current?.focus(); }
    else if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus();
  }, [open, docked]);

  const explicit = jobs.find((j) => j.id === selectedId) ?? null;
  // 대화상자는 상세 영역이 항상 보이므로 고르지 않았을 때 진행 중인 작업, 없으면 첫 작업을 보여 준다.
  const fallback = docked ? null : jobs.find((j) => isActiveJobStatus(j.status)) ?? jobs[0] ?? null;
  const selected = explicit ?? fallback;
  const activeId = selected?.id ?? null;
  const fallbackId = open && !explicit ? fallback?.id ?? null : null;
  useEffect(() => {
    // 처음 보여 준 작업을 선택으로 고정해, 목록이 갱신돼도 보고 있던 작업이 바뀌지 않게 한다.
    if (fallbackId) latest.current.onSelect(fallbackId);
  }, [fallbackId]);
  const detailState = useLoader(() => activeId && open ? getJob(activeId) : Promise.resolve(null),
    [activeId, open], { keepPreviousData: false });
  const detail = detailState.data;
  usePolling(detailState.reload, selected && (isActiveJobStatus(selected.status) || isExecutionPending(selected)) ? 1500 : 6000, Boolean(activeId && open), { immediate: false });

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [detail?.logs]);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      toast.info(ok);
      await refresh();
    } catch (err) {
      toast.error("요청 실패", errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const requestCancel = async (jobId: string) => {
    const response = await cancelJob(jobId);
    if (response.status === "CANCEL_REQUESTED") {
      setCancelRequestedIds(previous => new Set([...previous, jobId]));
    }
  };

  const requestRetry = async (job: Job) => {
    const grade = retrySelection.jobId === job.id ? retrySelection.grade : suggestedRetryGrade(job);
    if (grade && !job.resources?.retry_grades.some(option => option.name === grade && option.available)) return;
    const response = grade ? await retryJob(job.id, { ram_grade: grade }) : await retryJob(job.id);
    setPendingRetry({ jobId: response.job_id, jobType: job.job_type });
  };

  const active = jobs.filter((j) => isActiveJobStatus(j.status) || isExecutionPending(j)).length;
  const failed = jobs.filter((j) => j.status === "FAILED").length;
  // 목록·상세 조회 시차가 있어도 확인된 종료 상태와 취소 요청을 과거 실행 상태로 되돌리지 않는다.
  const candidate = selected && !isActiveJobStatus(selected.status) ? selected : detail && detail.id === activeId ? detail : selected;
  // 조회 시차가 있어도 확인된 결과 저장 사실과 실행 메타데이터를 빠뜨리지 않는다.
  const current = candidate ? { ...candidate,
    execution: candidate.execution ?? selected?.execution ?? (detail?.id === activeId ? detail.execution : undefined),
    delivery: candidate.delivery ?? selected?.delivery,
    resources: candidate.resources ?? selected?.resources ?? (detail?.id === activeId ? detail.resources : undefined),
    result_committed: candidate.result_committed || selected?.result_committed || (detail?.id === activeId && detail.result_committed),
  } : null;
  const shown = current && isActiveJobStatus(current.status) && (selected?.status === "CANCEL_REQUESTED" || cancelRequestedIds.has(current.id))
    ? { ...current, status: "CANCEL_REQUESTED" as const } : current;
  // 직접 고르기 전에는 실패 원인에 맞는 등급을 기본값으로 제안한다.
  const selectedGrade = !shown ? "" : retrySelection.jobId === shown.id ? retrySelection.grade : suggestedRetryGrade(shown);
  const gradeAvailable = !selectedGrade || shown?.resources?.retry_grades.some(grade => grade.name === selectedGrade && grade.available);
  const retryExecutionBlocked = shown && (shown.result_committed || shown.resources?.reservation.state === "HELD" || isExecutionPending(shown) || jobs.some(job => job.job_type === shown.job_type && (isActiveJobStatus(job.status) || isExecutionPending(job)))
    || (pendingRetry?.jobType === shown.job_type && !jobs.some(job => job.id === pendingRetry.jobId)));
  const retryBlocked = retryExecutionBlocked || !gradeAvailable;
  const cancelLabel = shown?.result_committed ? "정리 확인 대기" : shown?.execution?.state === "UNVERIFIED" ? "종료 미확인 · 관리자 확인 필요"
    : shown?.execution?.state === "STOPPING" ? "중단 중 · 종료 확인 대기" : shown?.status === "CANCEL_REQUESTED" ? "취소 중 · 종료 확인 대기" : "취소";

  if (!open) return null;

  const target = shown && onOpenModule ? jobTarget(shown.job_type) : null;
  const targetTitle = target ? WORKSPACE_MODULES.find(module => module.key === target.tab)?.title : null;

  const list = <ul aria-label="작업 목록" className={`relative space-y-2 p-0.5 -m-0.5 ${docked ? "" : "lg:max-h-[60dvh] overflow-y-auto"}`}>
    {jobs.map((job) => {
      const isSel = activeId === job.id;
      return (
        <li key={job.id}>
          <button type="button" onClick={() => onSelect(job.id)} aria-pressed={docked ? undefined : isSel}
            className={`w-full text-left p-3 rounded-lg border transition-colors focus-inset ${isSel
              ? "bg-primary-5 border-primary-50 shadow-[inset_0_0_0_1px_var(--color-primary-50)]"
              : "bg-surface border-line hover:bg-gray-5 hover:border-line-strong"}`}>
            <span className="flex items-center justify-between mb-2 gap-2">
              <span className="text-label-sm font-bold text-fg truncate">{JOB_LABEL[job.job_type] ?? job.job_type}</span>
              <span className="flex shrink-0 items-center gap-1"><StatusBadge job={job} />{docked && <ChevronRight aria-hidden className="size-4 text-fg-muted" />}</span>
            </span>
            <JobProgress job={job} className="mb-2" />
            <span className="flex items-center justify-between text-body-xs text-fg-muted font-mono gap-2">
              <span className="truncate">
                {job.id}{job.retry_of && <span title="재시도된 작업"> ↻<span className="sr-only"> 재시도</span></span>}
              </span>
              <span>{formatClock(job.queued_at)}</span>
            </span>
            {job.status === "FAILED" && (
              <span className="block text-body-xs text-fg-danger mt-1 line-clamp-2">{jobErrorTitle(job.error_class)}{job.error_message && ` · ${job.error_message}`}</span>
            )}
          </button>
        </li>
      );
    })}
  </ul>;

  const detailView = shown && (
    <div className="min-w-0 flex flex-col gap-3">
      {docked && <Button variant="text" size="xs" className="-ml-2 self-start" icon={<ArrowLeft />} onClick={() => onSelect(null)}>작업 목록으로</Button>}
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-heading-xs font-bold text-fg-bolder">{JOB_LABEL[shown.job_type] ?? shown.job_type}</h3>
        <StatusBadge job={shown} />
      </div>
      {docked && <JobProgress job={shown} />}
      <dl className={`text-body-xs grid grid-cols-1 gap-x-6 gap-y-1 ${docked ? "" : "xl:grid-cols-2"}`}>
        <div className="flex gap-2"><dt className="text-fg-muted w-24 shrink-0">Job ID</dt><dd className="font-mono text-fg break-all">{shown.id}</dd></div>
        {shown.retry_of && <div className="flex gap-2"><dt className="text-fg-muted w-24 shrink-0">재시도 원본</dt><dd className="font-mono text-fg break-all">{shown.retry_of}</dd></div>}
        <div className="flex gap-2"><dt className="text-fg-muted w-24 shrink-0">시작 / 종료</dt><dd className="text-fg">{formatTime(shown.started_at)} / {formatTime(shown.ended_at)}</dd></div>
        {resultLines(shown).map(([k, v]) => (
          <div key={k} className="flex gap-2"><dt className="text-fg-muted w-24 shrink-0">{k}</dt><dd className="text-fg break-all font-mono">{v}</dd></div>
        ))}
      </dl>
      {target && targetTitle && <Button variant="tertiary" size="xs" className="self-start" icon={<ArrowRight />}
        onClick={() => onOpenModule?.(target)}>{shown.status === "SUCCEEDED" ? `결과 보기 · ${targetTitle}` : `${targetTitle} 화면으로 이동`}</Button>}
      <JobExecutionFeedback job={shown} />
      {shown.status === "FAILED" && (
        <JobFailureAlert errorClass={shown.error_class} message={shown.error_message} />
      )}
      {shown.status === "CANCEL_REQUESTED" && (
        <Alert tone="warning" compact>취소를 요청했습니다. 실제 작업 종료를 확인할 때까지 기다려 주세요.</Alert>
      )}
      <LoadFeedback resource={detailState} label="작업 상세·로그" />
      <pre ref={logRef} role="log" tabIndex={0} aria-label={`${JOB_LABEL[shown.job_type] ?? shown.job_type} 실행 로그`}
        className={`p-3 rounded-lg bg-surface-subtle border border-line font-mono text-body-xs text-fg ${docked ? "h-48" : shown.resources ? "h-32 lg:h-[18dvh]" : "h-64 lg:h-[36dvh]"} overflow-y-auto whitespace-pre-wrap break-all focus-inset`}>
        {detail?.id === shown.id ? detail.logs || "로그 없음" : detailState.error ? "로그 조회에 실패했습니다." : "로그 불러오는 중…"}
      </pre>
      {(shown.status === "FAILED" || shown.status === "CANCELLED") && <>
        <JobRetryGrade job={shown} value={selectedGrade} onChange={grade => setRetrySelection({ jobId: shown.id, grade })} disabled={busy || Boolean(retryExecutionBlocked)} />
        {!shown.resources && <p className="text-body-xs text-fg-subtle">재시도는 원본 이력을 남겨 둔 채 같은 설정의 새 작업을 처음부터 실행합니다.</p>}
      </>}
      <div className="flex gap-2 justify-end">
        {(shown.status === "FAILED" || shown.status === "CANCELLED") && (
          <Button variant="tertiary" busy={busy} disabled={Boolean(retryBlocked)} icon={<RotateCcw />}
            onClick={() => act(() => requestRetry(shown), "새 작업을 등록했습니다. 원본 이력을 유지하고 처음부터 실행합니다.")}>재시도</Button>
        )}
        {(isActiveJobStatus(shown.status) || isExecutionPending(shown)) && (
          <Button variant="danger" busy={busy} disabled={shown.status === "CANCEL_REQUESTED" || Boolean(shown.result_committed) || shown.execution?.state === "UNVERIFIED" || shown.execution?.state === "STOPPING"} icon={<XCircle />}
            onClick={() => act(() => requestCancel(shown.id), "취소를 요청했습니다.")}>{cancelLabel}</Button>
        )}
      </div>
    </div>
  );

  const empty = <p className="text-body-sm text-fg-subtle py-6 text-center">아직 실행된 작업이 없습니다.</p>;

  if (!docked) return (
    <Modal title={`작업 목록 (${jobs.length})`} size="lg" onClose={onClose}>
      {jobs.length === 0 ? empty : <div className="grid grid-cols-1 lg:grid-cols-[320px_1fr] gap-4">{list}{detailView}</div>}
    </Modal>
  );

  return (
    <aside id={JOB_PANEL_ID} ref={panelRef} tabIndex={-1} aria-label="작업 패널"
      onKeyDown={(event) => { if (event.key === "Escape" && !event.defaultPrevented) { event.stopPropagation(); onClose(); } }}
      className="flex w-[26rem] shrink-0 flex-col border-l border-line bg-surface focus-visible:outline-none lg:h-full lg:min-h-0">
      <div className="flex shrink-0 items-center gap-2 border-b border-line px-4 py-2">
        <h2 className="text-heading-xs font-bold text-fg-bolder">작업 <span className="font-normal text-fg-subtle">{jobs.length}건</span></h2>
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
          {active > 0 && <Badge tone="info">진행·대기 {active}</Badge>}
          {failed > 0 && <Badge tone="danger">실패 {failed}</Badge>}
        </span>
        <button type="button" onClick={onClose} aria-label="작업 패널 닫기" title="작업 패널 닫기 (Esc)"
          className="inline-flex size-9 shrink-0 items-center justify-center rounded-md text-fg-subtle hover:bg-gray-5 hover:text-fg focus-inset">
          <X aria-hidden className="size-5" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {jobs.length === 0 ? empty : explicit ? detailView : <>
          {selectedId && <p role="status" className="mb-3 text-body-xs text-fg-warning">주소가 가리킨 작업 {selectedId}을(를) 이 분석에서 찾을 수 없습니다.</p>}
          {list}
        </>}
      </div>
    </aside>
  );
}
