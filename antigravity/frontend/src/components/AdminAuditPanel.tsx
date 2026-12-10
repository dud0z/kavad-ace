import { useState, type FormEvent } from "react";
import { RefreshCw } from "lucide-react";
import { koreanDateRange, searchAuditEvents, type AdminSearch } from "../adminApi";
import type { AuditEvent } from "../authApi";
import { useLoader } from "../hooks/useLoader";
import { formatKoreanTime as formatTime } from "../lib/format";
import { inputClass, labelTextClass, tbl } from "../lib/styles";
import { AdminPagination } from "./AdminOperations";
import { LoadFeedback } from "./LoadFeedback";
import { Badge, Button, EmptyState, HelpTooltip, Modal, ModalActions } from "./ui";

const empty = { username: "", route: "", request_id: "", method: "", outcome: "", from: "", to: "" };

export function AdminAuditPanel({ initialRequestId = "" }: { initialRequestId?: string }) {
  const [draft, setDraft] = useState({ ...empty, request_id: initialRequestId });
  const [filters, setFilters] = useState<AdminSearch>(initialRequestId ? { request_id: initialRequestId } : {});
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<AuditEvent | null>(null);
  const state = useLoader(() => searchAuditEvents(filters, offset), [filters, offset], { keepPreviousData: false });
  const invalid = Boolean(draft.from && draft.to && draft.from > draft.to);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (invalid) return;
    const { from, to, ...search } = draft;
    setFilters({ ...search, ...koreanDateRange(from, to) }); setOffset(0);
  };
  return <section aria-label="감사 검색" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><div className="flex items-center gap-1"><h2 className="text-heading-sm font-bold">감사 검색</h2><HelpTooltip label="감사 검색" content="변경 요청·권한 거부 등 기록된 이벤트를 검색합니다. 일반 조회 요청 전체를 기록하지 않으며, 기간은 한국 시간 기준입니다." /></div><Button size="xs" variant="tertiary" icon={<RefreshCw />} busy={state.loading} onClick={() => void state.reload()}>감사 이력 새로고침</Button></div>
    <form aria-label="감사 검색 조건" onSubmit={submit} className="space-y-3 rounded-lg bg-surface-subtle p-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <label className={labelTextClass}>사용자 아이디<input type="search" maxLength={64} className={`${inputClass} mt-2 w-full`} value={draft.username} onChange={e => setDraft({ ...draft, username: e.target.value })} /></label>
        <label className={labelTextClass}>API 경로<input type="search" maxLength={255} className={`${inputClass} mt-2 w-full`} value={draft.route} onChange={e => setDraft({ ...draft, route: e.target.value })} /></label>
        <label className={labelTextClass}>처리 결과<select className={`${inputClass} mt-2 w-full`} value={draft.outcome} onChange={e => setDraft({ ...draft, outcome: e.target.value })}><option value="">전체 결과</option><option value="success">정상 응답 (400 미만)</option><option value="error">오류 응답 (400 이상)</option></select></label>
      </div>
      <details><summary className="w-fit cursor-pointer rounded-sm py-2 text-label-sm font-medium">상세 검색 조건</summary><div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className={labelTextClass}>요청 ID<input maxLength={64} className={`${inputClass} mt-2 w-full`} value={draft.request_id} onChange={e => setDraft({ ...draft, request_id: e.target.value })} /></label>
        <label className={labelTextClass}>요청 방식<select className={`${inputClass} mt-2 w-full`} value={draft.method} onChange={e => setDraft({ ...draft, method: e.target.value })}><option value="">전체 방식</option>{["GET", "POST", "PATCH", "PUT", "DELETE"].map(method => <option key={method}>{method}</option>)}</select></label>
        <label className={labelTextClass}>기록 시작일<input type="date" max={draft.to || undefined} aria-invalid={invalid || undefined} aria-describedby={invalid ? "admin-audit-dates" : undefined} className={`${inputClass} mt-2 w-full min-w-0`} value={draft.from} onChange={e => setDraft({ ...draft, from: e.target.value })} /></label>
        <label className={labelTextClass}>기록 종료일<input type="date" min={draft.from || undefined} aria-invalid={invalid || undefined} aria-describedby={invalid ? "admin-audit-dates" : undefined} className={`${inputClass} mt-2 w-full min-w-0`} value={draft.to} onChange={e => setDraft({ ...draft, to: e.target.value })} /></label>
      </div></details>
      {invalid && <p id="admin-audit-dates" role="alert" className="text-body-sm text-fg-danger">종료일은 시작일보다 빠를 수 없습니다.</p>}
      <div className="flex gap-2"><Button type="submit" disabled={invalid}>감사 검색 실행</Button><Button variant="tertiary" onClick={() => { setDraft(empty); setFilters({}); setOffset(0); }}>초기화</Button></div>
    </form>
    <LoadFeedback resource={state} label="감사 이력" />
    {state.data && (state.data.items.length ? <div className={`${tbl.wrap} max-h-[55dvh]`} role="region" aria-label="감사 검색 결과" tabIndex={0}><table className={tbl.table}><caption className="sr-only">감사 이벤트 시각·사용자·API 경로·응답 코드 및 상세 조회</caption><thead className={tbl.thead}><tr>{["시각", "사용자", "요청", "결과", "상세"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead><tbody>{state.data.items.map(event => <tr key={event.id} className={tbl.tr}>
      <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(event.created_at)}</td><td className={tbl.td}>{event.username ?? "미인증 / 미확인"}</td><td className={`${tbl.td} break-all`}><span className="font-medium">{event.method}</span><span className="block font-mono text-body-xs">{event.route}</span></td><td className={tbl.td}><Badge tone={event.status_code >= 400 ? "danger" : "success"}>{event.status_code >= 400 ? "오류" : "정상"} {event.status_code}</Badge></td><td className={tbl.td}><Button size="xs" variant="tertiary" aria-label={`감사 이벤트 ${event.id} 상세`} onClick={() => setSelected(event)}>상세</Button></td>
    </tr>)}</tbody></table></div> : <EmptyState>검색 조건에 맞는 감사 이력이 없습니다.</EmptyState>)}
    <AdminPagination total={state.data?.total} offset={offset} loading={state.loading} onChange={setOffset} />
    {selected && <Modal title="감사 이벤트 상세" size="md" onClose={() => setSelected(null)}><div className="space-y-4 text-body-sm"><dl className="space-y-2">{[["이벤트", `#${selected.id}`], ["사용자", selected.username ?? "미인증 / 미확인"], ["시각", formatTime(selected.created_at)], ["요청", `${selected.method} ${selected.route}`], ["응답 코드", selected.status_code], ["요청 ID", selected.request_id ?? "미확인"], ["접속 IP", selected.access_context?.client_ip ?? "보관 기한 경과 / 미수집"], ["브라우저 정보", selected.access_context?.user_agent ?? "미확인"], ["세션 참조 ID", selected.access_context?.session_ref ?? "미확인"], ["로그인 시도", selected.access_context?.attempted_username ?? "해당 없음"]].map(([label, value]) => <div key={label} className="flex flex-wrap gap-3"><dt className="w-24 shrink-0 text-fg-subtle">{label}</dt><dd className="min-w-0 flex-1 break-all">{value}</dd></div>)}</dl><div><h3 className="font-bold">대상 정보</h3><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md border border-line bg-surface-subtle p-3 text-body-xs" tabIndex={0} aria-label="감사 대상 정보">{selected.target_json ? JSON.stringify(selected.target_json, null, 2) : "기록된 대상 정보가 없습니다."}</pre></div><ModalActions><Button variant="tertiary" onClick={() => setSelected(null)}>닫기</Button></ModalActions></div></Modal>}
  </section>;
}
