import { RefreshCw } from "lucide-react";
import { listAccounts } from "../authApi";
import { listAccountRequests, listAdminSessions, type AccountRequestKind } from "../adminApi";
import { useLoader } from "../hooks/useLoader";
import { formatTime } from "../lib/format";
import { PageLink } from "./PageLink";

const kindLabels: Record<AccountRequestKind, string> = {
  signup: "가입", password_reset: "비밀번호", username_change: "아이디",
};
const linkClass = "text-secondary-70 underline underline-offset-2 hover:text-secondary-90 focus-inset";

/** 관리자 홈의 실조회 요약. 각 조회 실패를 다른 항목의 정상 응답과 구분한다. */
export function PortalAdminDashboard() {
  const accounts = useLoader(listAccounts, []);
  const sessions = useLoader(listAdminSessions, []);
  const signup = useLoader(() => listAccountRequests("signup", "pending", 0, 3), []);
  const password = useLoader(() => listAccountRequests("password_reset", "pending", 0, 3), []);
  const username = useLoader(() => listAccountRequests("username_change", "pending", 0, 3), []);
  const resources = [
    { label: "활성 사용자", ...accounts }, { label: "유효 세션", ...sessions },
    { label: "가입 대기", ...signup }, { label: "비밀번호 수정 대기", ...password }, { label: "아이디 수정 대기", ...username },
  ];
  const loading = resources.some(resource => resource.loading);
  const errors = resources.filter(resource => resource.error);
  const requestSources = [signup, password, username];
  const requestError = requestSources.some(resource => resource.error);
  const requestLoading = requestSources.some(resource => resource.loading);
  const recent = requestSources.flatMap(resource => resource.error ? [] : resource.data?.items ?? [])
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id).slice(0, 4);
  const metrics = [
    { label: "활성 사용자", href: "/admin?tab=users", value: accounts.error ? null : accounts.data?.filter(account => account.active).length, error: Boolean(accounts.error) },
    { label: "유효 세션", href: "/admin?tab=sessions", value: sessions.error ? null : sessions.data?.length, error: Boolean(sessions.error) },
    { label: "가입 대기", href: "/admin?tab=signup", value: signup.error ? null : signup.data?.total, error: Boolean(signup.error) },
    { label: "수정 대기", href: "/admin?tab=requests", value: password.error || username.error || !password.data || !username.data ? null : password.data.total + username.data.total, error: Boolean(password.error || username.error) },
  ];
  return <section aria-label="관리 현황" className="rounded-lg border border-secondary-10 bg-surface overflow-hidden">
    <div className="flex items-center justify-between gap-2 border-b border-secondary-10 bg-secondary-80 px-4 py-2.5 text-white">
      <h2 className="text-body-sm font-bold">관리 현황</h2>
      <button type="button" aria-label="관리 현황 새로고침" disabled={loading}
        className="inline-flex size-8 items-center justify-center rounded-sm hover:bg-white/10 disabled:opacity-50 focus-inset"
        onClick={() => void Promise.all(resources.map(resource => resource.reload()))}>
        <RefreshCw aria-hidden className={`size-4 ${loading ? "animate-spin" : ""}`} />
      </button>
    </div>
    <div className="p-3 space-y-3">
      <dl className="grid grid-cols-2 gap-2" aria-label="관리 지표" aria-live="polite">
        {metrics.map(metric => <div key={metric.label} className="min-w-0 rounded-md border border-secondary-10 bg-secondary-5 px-3 py-2">
          <dt className="text-body-xs"><PageLink href={metric.href} className={linkClass}>{metric.label}</PageLink></dt>
          <dd className="mt-1 font-mono text-heading-xs font-bold text-secondary-90 tabular-nums">
            {metric.error ? <span className="font-sans text-body-xs font-medium text-danger-60">조회 실패</span>
              : metric.value == null ? <span className="text-fg-muted" aria-label="불러오는 중">—</span>
                : <>{metric.value.toLocaleString()}<span className="sr-only">{metric.label === "활성 사용자" ? "명" : "건"}</span></>}
          </dd>
        </div>)}
      </dl>
      {errors.length > 0 && <div role="alert" className="space-y-2 rounded-md border border-danger-10 bg-danger-5 p-2 text-body-xs">
        {errors.map(resource => <div key={resource.label} className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          <p className="min-w-0 break-words text-danger-60">{resource.label}: {resource.error}</p>
          <button type="button" disabled={resource.loading} aria-label={`${resource.label} 다시 시도`} className={`${linkClass} min-h-8 shrink-0 px-1 text-body-xs`}
            onClick={() => void resource.reload()}>다시 시도</button>
        </div>)}
      </div>}
      <div>
        <h3 className="mb-1 text-body-xs font-bold text-secondary-90">최근 대기 신청</h3>
        {recent.length ? <ul className="divide-y divide-line">
          {recent.map(item => <li key={`${item.kind}-${item.id}`} className="flex min-w-0 items-center justify-between gap-2 py-2 text-body-xs">
            <PageLink href={`/admin?tab=${item.kind === "signup" ? "signup" : "requests"}`} className={`${linkClass} flex min-w-0 flex-wrap items-baseline gap-x-1.5`}>
              <span className="break-all font-medium">{item.username}</span><span className="text-fg-subtle">{kindLabels[item.kind]}</span>
            </PageLink>
            <time dateTime={item.created_at} aria-label={formatTime(item.created_at)} title={formatTime(item.created_at)} className="shrink-0 whitespace-nowrap font-mono text-fg-subtle">{formatTime(item.created_at).slice(5, 16)}</time>
          </li>)}
        </ul> : <p role="status" className="py-2 text-body-xs text-fg-subtle">{requestLoading ? "신청 불러오는 중…" : requestError ? "신청 목록 조회 실패" : "대기 신청 없음"}</p>}
        {recent.length > 0 && requestError && <p className="text-body-xs text-danger-60">일부 신청 목록 조회 실패</p>}
      </div>
      <div className="flex justify-end border-t border-line pt-2 text-body-xs"><PageLink href="/admin?tab=audit" className={`${linkClass} inline-flex min-h-8 items-center`}>감사 이력</PageLink></div>
    </div>
  </section>;
}
