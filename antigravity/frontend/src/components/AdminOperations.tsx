import { useState, type FormEvent } from "react";
import { RefreshCw } from "lucide-react";
import { cancelAdminJob, getAdminJob, getAdminOverview, getAdminResources, getAdminSystem, koreanDateRange, listAdminJobs, reconcileAdminJobExecution, retryAdminJob, type AdminJob, type AdminOverview, type AdminResources, type AdminSearch } from "../adminApi";
import { useLoader } from "../hooks/useLoader";
import { usePolling } from "../hooks/usePolling";
import { errorText, formatKoreanTime as formatTime } from "../lib/format";
import { JOB_LABEL } from "../lib/labels";
import { isExecutionPending, jobExecutionLabel } from "../lib/jobExecution";
import { isActiveJobStatus } from "../lib/jobStatus";
import { jobErrorTitle } from "../lib/jobErrors";
import { resourceReason, suggestedRetryGrade } from "../lib/jobResources";
import { workspaceHref } from "../lib/workspaceRoute";
import { inputClass, labelTextClass, tbl } from "../lib/styles";
import type { JobLifecycleMetadata, JobStatus } from "../types";
import { PageLink } from "./PageLink";
import { LoadFeedback } from "./LoadFeedback";
import { Alert, Badge, Button, EmptyState, Modal, ModalActions } from "./ui";
import { JobExecutionFeedback } from "./JobExecutionFeedback";
import { AdminResourcePanel } from "./AdminResourcePanel";
import { JobRetryGrade } from "./JobRetryGrade";
import { JobFailureAlert } from "./JobFailureAlert";

const states: Record<JobStatus, string> = { QUEUED: "대기", RUNNING: "실행 중", SUCCEEDED: "완료", FAILED: "실패", CANCEL_REQUESTED: "취소 중", CANCELLED: "취소됨" };
function JobState(job: JobLifecycleMetadata & { status: JobStatus }) {
  const { status } = job;
  const executionLabel = jobExecutionLabel(job);
  if (executionLabel) return <Badge tone={job.result_committed && job.execution?.state !== "UNVERIFIED" ? "info" : "warning"}>{executionLabel}</Badge>;
  return <Badge tone={status === "FAILED" ? "danger" : status === "SUCCEEDED" ? "success" : status === "RUNNING" ? "info" : "gray"}>{states[status] ?? "미확인"}</Badge>;
}

export function AdminPagination({ total, offset, loading, onChange }: { total: number | undefined; offset: number; loading: boolean; onChange: (value: number) => void }) {
  return <nav aria-label="검색 결과 페이지" className="flex flex-wrap items-center justify-end gap-3 text-body-xs">
    <span role="status">{total === undefined ? "전체 건수 미확인" : `총 ${total.toLocaleString()}건 · ${total ? `${offset + 1}–${Math.min(offset + 25, total)}` : "0"}건 표시`}</span>
    <Button size="xs" variant="tertiary" disabled={loading || offset === 0} onClick={() => onChange(Math.max(0, offset - 25))}>이전</Button>
    <Button size="xs" variant="tertiary" disabled={loading || total === undefined || offset + 25 >= total} onClick={() => onChange(offset + 25)}>다음</Button>
  </nav>;
}

interface Attention { key: string; tone: "danger" | "warning" | "info"; title: string; detail: string; section: string; tab?: string; filters?: AdminSearch }
const ATTENTION_ORDER = { danger: 0, warning: 1, info: 2 };

/** 관리자가 지금 손봐야 하는 일만 급한 순서로 모은다. 0건인 항목은 만들지 않는다. */
function attentionItems(data: AdminOverview, resources: AdminResources | null | undefined): Attention[] {
  const items: Attention[] = [];
  const jobs = (key: string, tone: Attention["tone"], count: number | undefined, title: string, detail: string) => {
    if (count && count > 0) items.push({ key, tone, title: `${title} ${count.toLocaleString()}건`, detail, section: "operations", tab: "jobs", filters: { attention: key } });
  };
  jobs("unverified", "danger", data.unverified_executions, "종료를 확인하지 못한 작업", "자원을 계속 잡고 있어 다른 작업이 대기할 수 있습니다. 작업 상세의 절차에 따라 종료를 확인하세요.");
  jobs("stale_running", "warning", data.stale_running, "생존 확인이 지연된 작업", "실행 중으로 표시되지만 최근 보고가 없습니다. 장애로 확정된 것은 아니니 워커 상태와 함께 확인하세요.");
  jobs("failed_24h", "warning", data.failed_24h, "최근 24시간에 실패한 작업", "원인을 확인하고 필요하면 재시도하세요.");
  jobs("long_queued", "warning", data.long_queued, "30분 넘게 대기 중인 작업", "자원이 부족하거나 새 작업 배정이 멈춰 있을 수 있습니다.");
  if (data.pending_requests > 0) items.push({ key: "requests", tone: "info", title: `승인을 기다리는 신청 ${data.pending_requests.toLocaleString()}건`,
    detail: "가입과 계정 변경 신청을 합한 건수입니다.", section: "accounts", tab: "signup" });
  const pool = resources?.pool;
  if (pool) {
    const system = { section: "operations", tab: "system" };
    if (pool.paused) items.push({ key: "paused", tone: "warning", title: "새 작업 배정이 일시 중지된 상태입니다", detail: "대기 중인 작업이 시작되지 않습니다. 점검이 끝났다면 배정을 다시 허용하세요.", ...system });
    else if (pool.worker.reason) items.push({ key: "worker", tone: "warning", title: resourceReason(pool.worker.reason), detail: "워커 상태나 배정 정책을 확인해야 새 작업을 배정합니다.", ...system });
    const ram = pool.ram_capacity_bytes > 0 ? Math.round(pool.ram_reserved_bytes / pool.ram_capacity_bytes * 100) : 0;
    if (ram >= 90 || pool.slots_reserved >= pool.slot_capacity) items.push({ key: "capacity", tone: "info", title: "배정 용량이 거의 찼습니다",
      detail: `메모리 ${ram}% · 실행 슬롯 ${pool.slots_reserved}/${pool.slot_capacity}개를 쓰고 있습니다. 새 작업은 자리가 날 때까지 대기합니다.`, ...system });
    const storage = resources.storage;
    if (storage && storage.state !== "KNOWN") items.push({ key: "storage", tone: "warning", title: "저장 공간 상태를 확인하지 못했습니다", detail: "확인되지 않은 값은 여유 공간으로 쓰지 않으므로 새 업로드가 거부될 수 있습니다.", ...system });
    else if (storage && storage.filesystem_free_bytes != null && storage.filesystem_free_bytes <= storage.min_free_bytes) items.push({ key: "storage", tone: "danger", title: "디스크 여유가 부족해 새 업로드를 받지 않습니다", detail: "디스크를 정리하거나 용량을 늘려야 합니다.", ...system });
    else if (storage && storage.admission_available_bytes != null && storage.admission_available_bytes <= 0) items.push({ key: "storage", tone: "warning", title: "업로드 임시 저장 한도가 가득 찼습니다", detail: "끝내지 않은 업로드가 정리되면 다시 받을 수 있습니다.", ...system });
  }
  return items.sort((a, b) => ATTENTION_ORDER[a.tone] - ATTENTION_ORDER[b.tone]);
}

export function AdminOverviewPanel({ onOpen }: { onOpen: (section: string, tab?: string, filters?: AdminSearch) => void }) {
  const state = useLoader(getAdminOverview, []);
  // 용량·저장 공간의 경고도 첫 화면에서 함께 보여 준다. 조회에 실패해도 작업 지표는 그대로 표시한다.
  const resources = useLoader(getAdminResources, []);
  const data = state.data;
  const attention = data ? attentionItems(data, resources.data) : [];
  const metrics = data ? [
    ["실행 중", (data.jobs.RUNNING ?? 0) + (data.jobs.CANCEL_REQUESTED ?? 0), "operations", "jobs", { attention: "active" }],
    ["대기", data.jobs.QUEUED ?? 0, "operations", "jobs", { status: "QUEUED" }], ["최근 24시간 실패", data.failed_24h, "operations", "jobs", { attention: "failed_24h" }],
    ["30분 이상 대기", data.long_queued, "operations", "jobs", { attention: "long_queued" }], ["생존 확인 지연", data.stale_running, "operations", "jobs", { attention: "stale_running" }],
    ["승인 대기", data.pending_requests, "accounts", "signup", {}],
  ] as const : [];
  return <section aria-label="운영 개요" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-heading-sm font-bold">운영 개요</h2><Button variant="tertiary" size="xs" busy={state.loading || resources.loading} icon={<RefreshCw />} onClick={() => void Promise.all([state.reload(), resources.reload()])}>개요 새로고침</Button></div>
    <LoadFeedback resource={state} label="운영 개요" />
    {data && <><section aria-labelledby="admin-attention" className="space-y-2">
      <h3 id="admin-attention" className="flex items-center gap-2 text-heading-xs font-bold">조치가 필요한 항목{attention.length > 0 && <Badge tone={attention[0].tone === "info" ? "info" : attention[0].tone}>{attention.length}</Badge>}</h3>
      {attention.length ? <ul className="space-y-2">{attention.map(item => <li key={item.key}>
        <Alert tone={item.tone} compact title={item.title}
          action={<Button size="xs" variant="tertiary" aria-label={`${item.title} 확인`} onClick={() => onOpen(item.section, item.tab, item.filters)}>확인하기</Button>}>{item.detail}</Alert>
      </li>)}</ul> : <p className="rounded-lg border border-line bg-surface-subtle px-4 py-3 text-body-sm text-fg-subtle">지금 조치가 필요한 항목이 없습니다.</p>}
      {resources.error && <p className="text-body-xs text-fg-warning">용량·저장 공간 상태는 확인하지 못했습니다. 시스템 상태에서 다시 확인하세요.</p>}
    </section>
      <p className="text-body-xs text-fg-subtle">확인 시각 {formatTime(data.checked_at)} · 작업 DB 기준 · 생존 확인 지연은 장애 확정이 아닙니다.</p>
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-3">{metrics.map(([label, value, section, tab, filters]) => <div key={label} className="rounded-lg border border-line bg-surface-subtle p-4"><dt className="text-body-sm text-fg-subtle">{label}</dt><dd className="mt-2 text-heading-md font-bold tabular-nums">{value.toLocaleString()}<span className="ml-1 text-body-sm font-normal">건</span></dd><Button size="xs" variant="text" className="mt-2 -ml-2" onClick={() => onOpen(section, tab, filters)}>{section === "accounts" ? "승인 관리로 이동" : `${label} 목록 보기`}</Button></div>)}</dl>
      <p className="text-body-sm text-fg-subtle">활성 계정 {data.active_users}명 · 가입·계정 변경 신청을 합산한 승인 대기 건수입니다.</p>
    </>}
    <Button variant="tertiary" onClick={() => onOpen("operations", "system")}>시스템 상태 확인</Button>
  </section>;
}

export function AdminSystemPanel() {
  const state = useLoader(getAdminSystem, []);
  const names: Record<string, string> = { api: "API 서버", database: "데이터베이스", broker: "Redis 브로커", workers: "Celery 워커" };
  return <section aria-label="시스템 상태판" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-heading-sm font-bold">시스템 상태판</h2><Button variant="tertiary" size="xs" busy={state.loading} icon={<RefreshCw />} onClick={() => void state.reload()}>시스템 상태 새로고침</Button></div>
    <p className="text-body-sm text-fg-subtle">구성 요소를 각각 확인합니다. 워커의 무응답은 중단 확정이 아니라 확인 불가로 표시합니다.</p>
    <LoadFeedback resource={state} label="시스템 상태" />
    {state.data && <><p className="text-body-xs text-fg-subtle">확인 시각 {formatTime(state.data.checked_at)} · {state.data.cache_seconds}초 캐시</p>
      <ul className="grid gap-3 sm:grid-cols-2">{state.data.components.map(component => <li key={component.key} className="rounded-lg border border-line p-4">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-heading-xs font-bold">{names[component.key] ?? component.key}</h3><Badge tone={component.state === "healthy" ? "success" : component.state === "unavailable" ? "danger" : "warning"}>{component.state === "healthy" ? "응답 확인" : component.state === "unavailable" ? "확인 실패" : "미확인"}</Badge></div>
        <p className="mt-3 text-body-sm text-fg-subtle">{component.message}</p>
      </li>)}</ul>
    </>}
    <AdminResourcePanel />
  </section>;
}

const emptyFilters = { q: "", owner: "", status: "", job_type: "", attention: "", from: "", to: "" };
export function AdminJobsPanel({ initialFilters = {} }: { initialFilters?: AdminSearch }) {
  const [draft, setDraft] = useState({ ...emptyFilters, ...initialFilters });
  const [filters, setFilters] = useState<AdminSearch>(initialFilters);
  const [offset, setOffset] = useState(0);
  const [automatic, setAutomatic] = useState(true);
  const [selected, setSelected] = useState<AdminJob | null>(null);
  const state = useLoader(() => listAdminJobs(filters, offset), [filters, offset], { keepPreviousData: false });
  usePolling(state.reload, 10000, automatic, { immediate: false });
  const invalidDates = Boolean(draft.from && draft.to && draft.from > draft.to);
  const submit = (event: FormEvent) => {
    event.preventDefault(); if (invalidDates) return;
    const { from, to, ...search } = draft;
    setFilters({ ...search, ...koreanDateRange(from, to) }); setOffset(0);
  };
  return <section aria-label="전체 작업 관제" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-heading-sm font-bold">전체 작업 관제</h2><div className="flex flex-wrap items-center gap-3"><label className="flex items-center gap-2 text-body-xs"><input type="checkbox" checked={automatic} onChange={e => setAutomatic(e.target.checked)} />10초마다 새로고침</label><Button size="xs" variant="tertiary" busy={state.loading} icon={<RefreshCw />} onClick={() => void state.reload()}>작업 새로고침</Button></div></div>
    <p className="text-body-xs text-fg-subtle">소유자는 프로젝트 소유자이며 작업 실행자와 다를 수 있습니다. 기간은 등록 시각·한국 시간 기준입니다.</p>
    <form aria-label="작업 검색" onSubmit={submit} className="space-y-3 rounded-lg bg-surface-subtle p-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <label className={labelTextClass}>작업 ID·프로젝트<input type="search" maxLength={150} className={`${inputClass} mt-2 w-full`} value={draft.q} onChange={e => setDraft({ ...draft, q: e.target.value })} /></label>
        <label className={labelTextClass}>작업 상태<select className={`${inputClass} mt-2 w-full`} value={draft.status} onChange={e => setDraft({ ...draft, status: e.target.value })}><option value="">전체 상태</option>{Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label className={labelTextClass}>확인이 필요한 작업<select className={`${inputClass} mt-2 w-full`} value={draft.attention} onChange={e => setDraft({ ...draft, attention: e.target.value })}><option value="">전체</option><option value="active">실행 중·취소 중</option><option value="failed_24h">최근 24시간 실패</option><option value="long_queued">30분 이상 대기</option><option value="stale_running">생존 확인 지연</option><option value="unverified">종료 미확인</option></select></label>
      </div>
      <details><summary className="w-fit cursor-pointer rounded-sm py-2 text-label-sm font-medium">상세 검색 조건</summary><div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className={labelTextClass}>프로젝트 소유자<input maxLength={100} className={`${inputClass} mt-2 w-full`} value={draft.owner} onChange={e => setDraft({ ...draft, owner: e.target.value })} /></label>
        <label className={labelTextClass}>작업 종류<select className={`${inputClass} mt-2 w-full`} value={draft.job_type} onChange={e => setDraft({ ...draft, job_type: e.target.value })}><option value="">전체 종류</option>{Object.entries(JOB_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label className={labelTextClass}>등록 시작일<input type="date" max={draft.to || undefined} aria-invalid={invalidDates || undefined} aria-describedby={invalidDates ? "admin-job-dates" : undefined} className={`${inputClass} mt-2 w-full min-w-0`} value={draft.from} onChange={e => setDraft({ ...draft, from: e.target.value })} /></label>
        <label className={labelTextClass}>등록 종료일<input type="date" min={draft.from || undefined} aria-invalid={invalidDates || undefined} aria-describedby={invalidDates ? "admin-job-dates" : undefined} className={`${inputClass} mt-2 w-full min-w-0`} value={draft.to} onChange={e => setDraft({ ...draft, to: e.target.value })} /></label>
      </div></details>
      {invalidDates && <p id="admin-job-dates" role="alert" className="text-body-sm text-fg-danger">종료일은 시작일보다 빠를 수 없습니다.</p>}
      <div className="flex gap-2"><Button type="submit" disabled={invalidDates}>작업 검색</Button><Button variant="tertiary" onClick={() => { setDraft(emptyFilters); setFilters({}); setOffset(0); }}>초기화</Button></div>
    </form>
    <LoadFeedback resource={state} label="전체 작업" />
    {state.data && <><p className="text-body-xs text-fg-subtle">마지막 조회 {formatTime(state.data.checked_at)}{state.error ? " · 이전 조회 결과" : ""}</p>
      {state.data.items.length ? <div className={`${tbl.wrap} max-h-[55dvh]`} role="region" aria-label="전체 작업 검색 결과" tabIndex={0}><table className={tbl.table}><caption className="sr-only">작업 종류·프로젝트 소유자·상태·등록 시각과 상세 조회</caption><thead className={tbl.thead}><tr>{["작업", "프로젝트 / 소유자", "상태", "등록 시각", "상세"].map(title => <th key={title} scope="col" className={tbl.th}>{title}</th>)}</tr></thead><tbody>{state.data.items.map(job => <tr key={job.id} className={tbl.tr}>
        <td className={tbl.td}><span className="font-medium text-fg">{JOB_LABEL[job.job_type] ?? job.job_type}</span><span className="block break-all font-mono text-body-xs">{job.id}</span></td><td className={tbl.td}>{job.project_name}<span className="block text-body-xs">{job.owner_name ?? "소유자 미확인"} · 회차 #{job.run_id}</span></td><td className={tbl.td}><JobState {...job} />{job.status === "RUNNING" && <span className="mt-1 block text-body-xs">{job.progress != null && job.progress >= 0 && job.progress <= 100 ? `${job.progress}%` : "진행률 미확인"}</span>}{job.error_class && <span className="mt-1 block text-body-xs text-fg-danger" title={job.error_class}>{jobErrorTitle(job.error_class)}</span>}</td><td className={`${tbl.td} whitespace-nowrap`}>{formatTime(job.queued_at)}</td><td className={tbl.td}><Button variant="tertiary" size="xs" aria-label={`${job.id} 작업 상세`} onClick={() => setSelected(job)}>상세</Button></td>
      </tr>)}</tbody></table></div> : <EmptyState>검색 조건에 맞는 작업이 없습니다.</EmptyState>}
    </>}
    <AdminPagination total={state.data?.total} offset={offset} loading={state.loading} onChange={setOffset} />
    {selected && <AdminJobDialog job={selected} onClose={() => setSelected(null)} onChanged={() => state.reload()} />}
  </section>;
}

function AdminJobDialog({ job, onClose, onChanged }: { job: AdminJob; onClose: () => void; onChanged: () => Promise<void> }) {
  const detail = useLoader(() => getAdminJob(job.id), [job.id]);
  const [action, setAction] = useState<"cancel" | "retry" | "reconcile" | null>(null);
  const [chosenGrade, setRetryGrade] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const current = detail.data ? { ...detail.data, execution: detail.data.execution ?? job.execution,
    delivery: detail.data.delivery ?? job.delivery, resources: detail.data.resources ?? job.resources,
    result_committed: detail.data.result_committed || job.result_committed } : null;
  const status = current?.status;
  // 직접 고르기 전에는 실패 원인에 맞는 등급을 기본값으로 제안한다.
  const retryGrade = chosenGrade ?? (current ? suggestedRetryGrade(current) : "");
  const canCancel = Boolean(current && !current.result_committed && current.execution?.state !== "UNVERIFIED" && current.execution?.state !== "STOPPING" && status && ["QUEUED", "RUNNING"].includes(status));
  const canRetry = Boolean(current && !current.result_committed && current.resources?.reservation.state !== "HELD" && !isExecutionPending(current) && status && ["FAILED", "CANCELLED"].includes(status));
  const canReconcile = current?.execution?.state === "UNVERIFIED";
  const validGrade = !retryGrade || Boolean(current?.resources?.retry_grades.some(grade => grade.name === retryGrade && grade.available));
  const actionAllowed = action === "reconcile" ? canReconcile : action === "cancel" ? canCancel : canRetry && validGrade;
  usePolling(detail.reload, 3000, Boolean(current && (isActiveJobStatus(current.status) || isExecutionPending(current))), { immediate: false });
  const act = async () => {
    if (!action || busy || !actionAllowed) return;
    setBusy(true); setError(null);
    try {
      if (action === "cancel") { await cancelAdminJob(job.id); setNotice("취소 요청을 접수했습니다."); }
      else if (action === "reconcile") { await reconcileAdminJobExecution(job.id); setNotice("종료 상태 재확인을 요청했습니다. 실제 종료 확인 전까지 예약과 재시도 제한을 유지합니다."); }
      else { const result = retryGrade ? await retryAdminJob(job.id, { ram_grade: retryGrade }) : await retryAdminJob(job.id); setNotice(`새 작업 ${result.job_id}을 등록했습니다. 처음부터 실행하며 원본 이력을 유지합니다.`); }
      setAction(null); await detail.reload(); await onChanged();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <Modal title="작업 상세" size={current?.resources ? "lg" : "md"} onClose={() => { if (!busy) onClose(); }}>
    <div className="space-y-4"><p className="break-all font-mono text-body-sm">{job.id}</p><p className="text-body-sm">{job.project_name} · 소유자 {job.owner_name ?? "미확인"} · 회차 #{job.run_id}</p>
      {job.retry_of && <p className="break-all text-body-xs text-fg-subtle">재시도 원본 {job.retry_of} · 새 작업을 처음부터 실행합니다.</p>}
      <LoadFeedback resource={detail} label="작업 상세" />
      {current && <><JobState {...current} /><dl className="grid gap-2 text-body-sm">{[["등록", current.queued_at], ["시작", current.started_at], ["종료", current.ended_at], ["생존 확인", current.heartbeat_at]].map(([label, value]) => <div key={label} className="flex flex-wrap gap-3"><dt className="w-20 text-fg-subtle">{label}</dt><dd>{formatTime(value)}</dd></div>)}</dl>
        <JobExecutionFeedback job={current} audience="admin" />
        {(current.error_message || current.error_class) && <JobFailureAlert errorClass={current.error_class} message={current.error_message} />}
        <div><h3 className="text-heading-xs font-bold">작업 로그</h3><p className="mt-1 text-body-xs text-fg-muted">{current.log_limit} · 로그 원문의 시각은 워커 환경 기준이며 한국 시간과 다를 수 있습니다.</p><pre tabIndex={0} role="region" aria-label="작업 상세 로그" className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md border border-line bg-surface-subtle p-3 font-mono text-body-xs focus-inset">{current.logs || "기록된 로그가 없습니다."}</pre></div>
      </>}
      {notice && <p role="status" className="text-body-sm text-fg-success">{notice}</p>}
      {error && <Alert tone="danger" live="assertive">{error}</Alert>}
      {action ? <div className="space-y-3 rounded-lg border border-warning-20 bg-warning-5 p-4"><p className="text-body-sm">{action === "cancel" ? "이 작업에 취소를 요청합니다. 작업이 즉시 종료되지 않을 수 있습니다." : action === "reconcile" ? "워커에 실행 종료 상태를 다시 확인하도록 요청합니다. 워커가 그동안 재시작되지 않았을 때만 확인할 수 있으며, 실제 종료 확인 전까지 자원 예약과 재시도 제한을 유지합니다. 요청 뒤에도 그대로면 위 안내의 호스트 점검 절차를 진행하세요." : "새 작업을 처음부터 실행합니다. 서버 자원을 사용하며 원본 작업 이력은 유지됩니다."}</p>
        {action === "retry" && <JobRetryGrade job={current} value={retryGrade} onChange={setRetryGrade} disabled={busy || !canRetry} />}
        <div className="flex flex-wrap gap-2"><Button autoFocus variant="tertiary" disabled={busy} onClick={() => setAction(null)}>돌아가기</Button><Button busy={busy} disabled={detail.loading || Boolean(detail.error) || !actionAllowed} onClick={() => void act()}>{action === "cancel" ? "취소 요청 확인" : action === "reconcile" ? "종료 상태 재확인 요청" : "재시도 등록 확인"}</Button></div></div>
        : <div className="flex flex-wrap gap-2"><Button variant="tertiary" disabled={detail.loading || Boolean(detail.error) || !canCancel} onClick={() => setAction("cancel")}>{current?.result_committed && isExecutionPending(current) ? "정리 확인 대기" : "작업 취소 요청"}</Button><Button variant="tertiary" disabled={detail.loading || Boolean(detail.error) || !canRetry} onClick={() => setAction("retry")}>재시도</Button>{canReconcile && <Button variant="tertiary" disabled={detail.loading || Boolean(detail.error) || busy} onClick={() => setAction("reconcile")}>종료 상태 재확인</Button>}</div>}
      <PageLink href={workspaceHref({ projectId: job.project_id, runId: job.run_id, jobId: job.id })} className="inline-block rounded-sm text-link underline">작업대에서 이 작업 열기</PageLink>
      <ModalActions><Button variant="tertiary" disabled={busy} onClick={onClose}>닫기</Button></ModalActions>
    </div>
  </Modal>;
}
