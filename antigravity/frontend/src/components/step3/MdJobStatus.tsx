import { useState } from "react";
import { XCircle } from "lucide-react";
import { cancelJob, getJob } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useLoader } from "../../hooks/useLoader";
import { usePolling } from "../../hooks/usePolling";
import { errorText, formatTime } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import type { Job } from "../../types";
import { Alert, Button, Card } from "../ui";
import { LoadFeedback } from "../LoadFeedback";
import { JobWaitNotice } from "../JobWaitNotice";
import { MdTimingStatus } from "./MdTimingStatus";

/** 설정을 접거나 페이지에 다시 진입해도 현재 작업을 확인·취소할 수 있다. */
export function MdJobStatus({ job, pendingJobId }: { job?: Job; pendingJobId: string | null }) {
  const { refresh, summary } = useRunWorkspace();
  const [busy, setBusy] = useState(false);
  const [requestedId, setRequestedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [logsOpen, setLogsOpen] = useState(false);
  const id = pendingJobId ?? job?.id;
  const current = pendingJobId ? undefined : job;
  const status = current?.status ?? "QUEUED";
  const active = isActiveJobStatus(status);
  const cancelling = status === "CANCEL_REQUESTED" || (requestedId === id && active);
  const detail = useLoader(() => id ? getJob(id) : Promise.resolve(null), [id, logsOpen], { autoLoad: Boolean(id && logsOpen), keepPreviousData: false });
  usePolling(detail.reload, 1500, Boolean(id && logsOpen && active), { immediate: false });
  const progress = Math.max(0, Math.min(100, current?.progress ?? 0));
  const raw = current?.result_json?.md_progress;
  const snapshot = raw && typeof raw === "object" ? raw as Record<string, unknown> : null;
  const stage = typeof snapshot?.stage === "string" ? snapshot.stage : null;
  const completed = typeof snapshot?.completed_steps === "number" ? snapshot.completed_steps : null;
  const total = typeof snapshot?.total_steps === "number" ? snapshot.total_steps : null;
  const simulatedNs = typeof snapshot?.simulated_ns === "number" ? snapshot.simulated_ns : null;
  const durationNs = typeof snapshot?.duration_ns === "number" ? snapshot.duration_ns : null;
  const updatedAt = typeof snapshot?.updated_at === "string" ? snapshot.updated_at : null;
  const execution = current?.result_json?.md_execution as { platform?: string; properties?: Record<string, string> } | undefined;

  const cancel = async () => {
    if (!id || !active || cancelling || busy) return;
    setBusy(true); setError(null);
    try {
      await cancelJob(id);
      setRequestedId(id);
      await refresh();
    } catch (err) {
      setError(errorText(err));
      await refresh();
    } finally { setBusy(false); }
  };

  if (!id || status === "SUCCEEDED") return null;
  const label = cancelling ? "MD 취소 중" : pendingJobId ? "MD 작업 등록 완료 · 상태 확인 중"
    : status === "RUNNING" ? `MD 실행 중 · ${progress}%` : status === "QUEUED" ? "MD 대기 중"
    : status === "CANCELLED" ? "최근 MD 작업이 취소되었습니다." : "최근 MD 작업 실패";

  return <Card>
    <section aria-label="MD 작업 진행상황" className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status" className="text-label-md font-semibold">{label}</p>
        {active && <Button type="button" size="sm" variant="danger" icon={<XCircle />} busy={busy} disabled={busy || cancelling}
          onClick={() => void cancel()}>{cancelling ? "취소 요청됨" : "MD 작업 취소"}</Button>}
      </div>
      {active && <div role="progressbar" aria-label="MD 전체 작업 진행률" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}
        aria-valuetext={`${progress}%${stage ? ` · ${stage}` : ""}`} className="h-2 overflow-hidden rounded-full bg-gray-10">
        <div className="h-full bg-primary-50 transition-all" style={{ width: `${progress}%` }} />
      </div>}
      {stage && <p className="text-body-sm">{stage}</p>}
      {execution?.platform && <p className="text-body-xs">실제 실행 플랫폼: {execution.platform}{execution.properties?.DeviceName && ` · ${execution.properties.DeviceName}`}</p>}
      {completed !== null && total !== null && <p className="text-body-xs font-mono">
        {completed.toLocaleString()} / {total.toLocaleString()} steps
        {simulatedNs !== null && durationNs !== null && ` · ${simulatedNs.toLocaleString(undefined, { maximumFractionDigits: 6 })} / ${durationNs} ns`}
      </p>}
      {status === "RUNNING" && !cancelling && <MdTimingStatus estimate={snapshot?.estimate} updatedAt={updatedAt} mock={snapshot?.mode === "mock" || (snapshot?.mode === undefined && summary?.adapter_mode === "mock")} />}
      {cancelling && <p className="text-body-xs text-fg-warning">현재 계산 구간이 끝나면 중단합니다. 구조 준비·궤적 분석 중에는 해당 단계가 끝날 때까지 기다릴 수 있습니다.</p>}
      {status === "QUEUED" && !cancelling && (current
        ? <JobWaitNotice job={current} />
        : <p className="text-body-xs text-fg-subtle">작업 상태를 확인하고 있습니다. 대기 중에도 취소할 수 있습니다.</p>)}
      {status === "FAILED" && <Alert tone="danger" compact>{current?.error_message || "실행 로그에서 오류를 확인하세요."}</Alert>}
      {error && <Alert tone="danger" compact live="assertive">취소 요청 실패: {error}</Alert>}
      <div className="flex flex-wrap items-center justify-between gap-2 text-body-xs text-fg-subtle">
        <span className="break-all">{id}{updatedAt && ` · 마지막 보고 ${formatTime(updatedAt)}`}</span>
        <Button type="button" variant="tertiary" size="xs" aria-expanded={logsOpen} onClick={() => setLogsOpen(!logsOpen)}>실행 로그 {logsOpen ? "접기" : "보기"}</Button>
      </div>
      {logsOpen && <>
        <LoadFeedback resource={detail} label="MD 실행 로그" />
        <pre role="log" aria-label="MD 실행 로그" tabIndex={0} className="max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-md bg-surface-subtle p-3 font-mono text-body-xs focus-inset">
          {detail.data?.logs || (detail.loading ? "로그 불러오는 중…" : "아직 실행 로그가 없습니다.")}
        </pre>
      </>}
    </section>
  </Card>;
}
