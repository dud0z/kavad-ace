import { useState, type FormEvent } from "react";
import { RefreshCw } from "lucide-react";
import { getSecurityOverview, koreanDateRange, searchAccessEvents, type AccessEvent, type AdminSearch } from "../adminApi";
import { useLoader } from "../hooks/useLoader";
import { formatKoreanTime as formatTime } from "../lib/format";
import { inputClass, labelTextClass, tbl } from "../lib/styles";
import { navigate } from "../lib/navigation";
import { AdminPagination } from "./AdminOperations";
import { LoadFeedback } from "./LoadFeedback";
import { Badge, Button, EmptyState, HelpTooltip, Modal, ModalActions } from "./ui";

const labels: Record<string, string> = { request: "일반 요청", login_success: "로그인 성공", login_failure: "로그인 실패", login_throttled: "로그인 제한", login_problem: "로그인 실패·제한", logout: "로그아웃", access_denied: "접근 거부", csrf_rejected: "요청 검증 실패", origin_rejected: "출처 거부", rate_limited: "요청 제한", server_error: "서버 오류", session_revoked: "세션 강제 종료", file_access: "파일 조회·반출" };
const empty = { username: "", client_ip: "", event_type: "", session_ref: "", request_id: "", from: "", to: "" };

export function AdminSecurityPanel({ onAudit }: { onAudit: (requestId: string) => void }) {
  const summary = useLoader(getSecurityOverview, []);
  const [draft, setDraft] = useState(empty);
  const [filters, setFilters] = useState<AdminSearch>({});
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<AccessEvent | null>(null);
  const events = useLoader(() => searchAccessEvents(filters, offset), [filters, offset], { keepPreviousData: false });
  const invalid = Boolean(draft.from && draft.to && draft.from > draft.to);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (invalid) return;
    const { from, to, ...search } = draft;
    setFilters({ ...search, ...koreanDateRange(from, to) }); setOffset(0);
  };
  const openFailureSource = (address: string | null) => {
    if (!summary.data) return;
    const until = summary.data.checked_at;
    setDraft({ ...empty, client_ip: address ?? "", event_type: "login_problem" });
    setFilters({ client_ip: address ?? "", event_type: "login_problem", since: new Date(Date.parse(until) - 86400000).toISOString(), until });
    setOffset(0);
  };
  return <section aria-label="접속·보안 기록" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-heading-sm font-bold">접속·보안 기록</h2>
        <HelpTooltip label="접속·보안 기록" content="API 요청과 인증 실패를 기록합니다. IP는 공유될 수 있고 브라우저 정보는 위조될 수 있으므로 이용자 신원이나 공격 여부를 단정하지 마세요. 정적 화면 열람만 한 방문자는 집계되지 않으며, 검색 기간은 한국 시간 기준입니다." />
        {summary.data && <>
          <span className="inline-flex items-center gap-1 text-body-xs text-fg-subtle">
            상세 보관 {summary.data.retention_days}일
            <HelpTooltip compact label="접속 기록 수집·보관" content={<>
              <p>이 API 프로세스의 최근 저장: {summary.data.capture.last_success_at ? formatTime(summary.data.capture.last_success_at) : "미확인"}. 신뢰 프록시 {summary.data.trusted_proxy_cidrs.length}개.</p>
              {!summary.data.trusted_proxy_cidrs.length && <p className="mt-2">직접 연결 주소를 사용합니다. 프록시 경유 요청은 프록시 주소로 기록될 수 있습니다.</p>}
            </>} />
          </span>
          {summary.data.capture.failures > 0 && <span role="status" className="inline-flex items-center gap-1">
            <Badge tone="warning">기록 저장 실패 {summary.data.capture.failures}회</Badge>
            <HelpTooltip compact label="접속 기록 저장 실패" content={`이 API 프로세스에서 접속 기록 저장 실패 ${summary.data.capture.failures}회가 관측됐습니다. 마지막 실패 ${formatTime(summary.data.capture.last_failure_at)}. 수집 공백을 확인하세요.`} />
          </span>}
          {summary.data.expired_pending > 0 && <span className="inline-flex items-center gap-1">
            <Badge tone="warning">삭제 대기 {summary.data.expired_pending}건</Badge>
            <HelpTooltip compact label="접속 기록 삭제 대기" content={`보관 기한을 지난 접속 기록 ${summary.data.expired_pending}건이 삭제 대기 중입니다. 별도 유지관리 명령으로 정리해야 합니다.`} />
          </span>}
        </>}
      </div>
      <Button size="xs" variant="tertiary" icon={<RefreshCw />} busy={summary.loading || events.loading} onClick={() => { void summary.reload(); void events.reload(); }}>보안 현황 새로고침</Button>
    </div>
    <LoadFeedback resource={summary} label="보안 현황" />
    {summary.data && <>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">{[
        ["로그인 실패·제한", (summary.data.counts.login_failure ?? 0) + (summary.data.counts.login_throttled ?? 0)],
        ["접근 거부", summary.data.counts.access_denied ?? 0],
        ["요청·출처 검증 실패", (summary.data.counts.csrf_rejected ?? 0) + (summary.data.counts.origin_rejected ?? 0)],
        ["서버 오류", summary.data.counts.server_error ?? 0],
      ].map(([label, count]) => <div key={label} className="rounded-lg border border-line p-3"><p className="text-label-xs text-fg-subtle">최근 24시간 · {label}</p><p className="mt-2 text-heading-md font-bold tabular-nums">{count}</p></div>)}</div>
      {summary.data.failure_sources.length > 0 && <div className="flex flex-wrap items-center gap-2"><span className="text-label-xs font-medium">최근 24시간 로그인 실패·제한 IP</span>{summary.data.failure_sources.map(row => <Button key={row.client_ip ?? "unknown"} size="xs" variant="tertiary" disabled={!row.client_ip} onClick={() => openFailureSource(row.client_ip)}>{row.client_ip ?? "미확인"} · {row.count}회</Button>)}</div>}
    </>}
    <form aria-label="접속 기록 검색 조건" onSubmit={submit} className="space-y-3 rounded-lg bg-surface-subtle p-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <label className={labelTextClass}>계정·로그인 시도 아이디<input className={`${inputClass} mt-2 w-full`} maxLength={64} value={draft.username} onChange={e => setDraft({ ...draft, username: e.target.value })} /></label>
        <label className={labelTextClass}>접속 IP<input className={`${inputClass} mt-2 w-full`} maxLength={45} value={draft.client_ip} onChange={e => setDraft({ ...draft, client_ip: e.target.value })} /></label>
        <label className={labelTextClass}>보안 이벤트<select className={`${inputClass} mt-2 w-full`} value={draft.event_type} onChange={e => setDraft({ ...draft, event_type: e.target.value })}><option value="">전체 이벤트</option>{Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      </div>
      <details><summary className="w-fit cursor-pointer rounded-sm py-2 text-label-sm font-medium">상세 검색 조건</summary><div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className={labelTextClass}>세션 참조 ID<input className={`${inputClass} mt-2 w-full`} maxLength={32} value={draft.session_ref} onChange={e => setDraft({ ...draft, session_ref: e.target.value })} /></label>
        <label className={labelTextClass}>요청 ID<input className={`${inputClass} mt-2 w-full`} maxLength={64} value={draft.request_id} onChange={e => setDraft({ ...draft, request_id: e.target.value })} /></label>
        <label className={labelTextClass}>접속 시작일<input type="date" className={`${inputClass} mt-2 w-full min-w-0`} value={draft.from} max={draft.to || undefined} aria-invalid={invalid || undefined} aria-describedby={invalid ? "admin-security-dates" : undefined} onChange={e => setDraft({ ...draft, from: e.target.value })} /></label>
        <label className={labelTextClass}>접속 종료일<input type="date" className={`${inputClass} mt-2 w-full min-w-0`} value={draft.to} min={draft.from || undefined} aria-invalid={invalid || undefined} aria-describedby={invalid ? "admin-security-dates" : undefined} onChange={e => setDraft({ ...draft, to: e.target.value })} /></label>
      </div></details>
      {invalid && <p id="admin-security-dates" role="alert" className="text-body-sm text-fg-danger">종료일은 시작일보다 빠를 수 없습니다.</p>}
      <div className="flex gap-2"><Button type="submit" disabled={invalid}>접속 기록 검색</Button><Button variant="tertiary" onClick={() => { setDraft(empty); setFilters({}); setOffset(0); }}>초기화</Button></div>
    </form>
    <LoadFeedback resource={events} label="접속 기록" />
    {events.data && (events.data.items.length ? <div className={`${tbl.wrap} max-h-[50dvh]`} role="region" aria-label="접속 기록 검색 결과" tabIndex={0}><table className={tbl.table}><caption className="sr-only">시각·계정·접속 IP·보안 이벤트·처리 결과</caption><thead className={tbl.thead}><tr>{["시각", "계정", "접속 IP", "이벤트", "결과", "상세"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead><tbody>{events.data.items.map(row => <tr key={row.id} className={tbl.tr}>
      <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(row.created_at)}</td><td className={tbl.td}>{row.username ?? "미인증"}{row.attempted_username && row.attempted_username !== row.username && <span className="block text-body-xs text-fg-subtle">시도: {row.attempted_username}</span>}</td><td className={`${tbl.td} font-mono text-body-xs`}>{row.client_ip ?? "미확인"}</td><td className={tbl.td}>{labels[row.event_type] ?? row.event_type}</td><td className={tbl.td}><Badge tone={row.status_code >= 400 ? "danger" : "success"}>{row.status_code}</Badge></td><td className={tbl.td}><Button size="xs" variant="tertiary" onClick={() => setSelected(row)} aria-label={`접속 기록 ${row.id} 상세`}>상세</Button></td>
    </tr>)}</tbody></table></div> : <EmptyState>검색 조건에 맞는 접속 기록이 없습니다.</EmptyState>)}
    <AdminPagination total={events.data?.total} offset={offset} loading={events.loading} onChange={setOffset} />
    {selected && <Modal title="접속 기록 상세" size="md" onClose={() => setSelected(null)}><dl className="space-y-3 text-body-sm">{[
      ["시각", formatTime(selected.created_at)], ["계정", selected.username ?? "미인증"], ["로그인 시도", selected.attempted_username ?? "해당 없음"],
      ["접속 IP", selected.client_ip ?? "미확인"], ["IP 확인 경로", selected.ip_source === "forwarded" ? "신뢰 프록시" : selected.ip_source === "peer" ? "직접 연결 주소" : "미확인"],
      ["브라우저 정보", selected.user_agent ?? "미확인"], ["세션 참조 ID", selected.session_ref ?? "미확인"], ["요청 ID", selected.request_id],
      ["요청", `${selected.method} ${selected.route}`], ["응답·소요 시간", `${selected.status_code} · ${selected.duration_ms.toFixed(1)}ms`], ["거부 사유 코드", selected.reason ?? "해당 없음"],
    ].map(([label, value]) => <div key={label} className="flex flex-wrap gap-3"><dt className="w-28 shrink-0 text-fg-subtle">{label}</dt><dd className="min-w-0 flex-1 break-all">{value}</dd></div>)}</dl><ModalActions><Button variant="tertiary" onClick={() => { onAudit(selected.request_id); setSelected(null); }}>연결된 감사 기록</Button>{selected.session_ref && <Button variant="tertiary" onClick={() => navigate(`/admin?section=accounts&tab=sessions&session_ref=${encodeURIComponent(selected.session_ref!)}`)}>연결된 세션 관리</Button>}<Button onClick={() => setSelected(null)}>닫기</Button></ModalActions></Modal>}
  </section>;
}
