import { useContext, useState, type FormEvent } from "react";
import { RefreshCw, ShieldCheck } from "lucide-react";
import {
  listAccountRequests, listAdminSessions, reviewAccountRequest, revokeAdminSession,
  type AdminSearch, type AccountRequest, type AccountRequestKind, type AccountRequestStatus, type AdminSession,
} from "../adminApi";
import { AuthContext } from "../context/authContext";
import { useToast } from "../context/toastContext";
import { useLoader } from "../hooks/useLoader";
import { errorText, formatTime } from "../lib/format";
import { inputClass, labelTextClass, tbl, textareaClass } from "../lib/styles";
import { UsersPanel } from "./AccountControls";
import { LoadFeedback } from "./LoadFeedback";
import { Alert, Badge, Button, Card, EmptyState, HelpTooltip, Modal, ModalActions } from "./ui";
import { PageLink } from "./PageLink";

import { navigate, useAppSearch } from "../lib/navigation";
import { AdminJobsPanel, AdminOverviewPanel, AdminSystemPanel } from "./AdminOperations";
import { AdminAuditPanel } from "./AdminAuditPanel";
import { AdminSecurityPanel } from "./AdminSecurityPanel";
import { NoticeBoard } from "./NoticeBoard";
import { AdminProfilesPanel } from "./AdminProfilesPanel";

type AdminTab = "sessions" | "signup" | "users" | "requests";
const tabs: { key: AdminTab; label: string }[] = [
  { key: "sessions", label: "접속 현황" }, { key: "signup", label: "가입 승인" },
  { key: "users", label: "이용자 관리" }, { key: "requests", label: "계정 수정 요청" },

];
const ADMIN_MENU: { key: string; label: string; items: { section: string; tab?: string; label: string }[] }[] = [
  { key: "operations", label: "운영", items: [{ section: "overview", label: "개요" }, { section: "operations", tab: "jobs", label: "전체 작업" }, { section: "operations", tab: "system", label: "시스템 상태" }] },
  { key: "accounts", label: "계정", items: tabs.map(item => ({ section: "accounts", tab: item.key, label: item.label })) },
  { key: "content", label: "콘텐츠", items: [{ section: "content", tab: "notices", label: "공지사항" }, { section: "content", tab: "profiles", label: "항원 프로파일" }] },
  { key: "audit", label: "감사", items: [{ section: "audit", tab: "history", label: "감사 검색" }, { section: "audit", tab: "security", label: "접속·보안" }] },
];
const adminHref = (section: string, tab?: string) => `/admin?${new URLSearchParams(tab ? { section, tab } : { section })}`;
const requestLabels: Record<AccountRequestKind, string> = {
  signup: "회원가입", password_reset: "비밀번호 재설정", username_change: "아이디 변경",
};
const statusLabels: Record<AccountRequestStatus, string> = { pending: "대기", approved: "승인", rejected: "반려" };

/** 관리자 경로에서도 역할을 확인하고, 필요한 관리 항목만 조회한다. */
export function AdminPage() {
  const auth = useContext(AuthContext);
  const search = useAppSearch();
  const params = new URLSearchParams(search);
  const requestedTab = params.get("tab");
  const primary = [
    { key: "overview", label: "개요" }, { key: "operations", label: "운영" },
    { key: "accounts", label: "계정" }, { key: "content", label: "콘텐츠" }, { key: "audit", label: "감사" },
  ];
  const requestedSection = params.get("section") ?? (requestedTab === "audit" ? "audit" : tabs.some(item => item.key === requestedTab) ? "accounts" : "overview");
  const section = primary.some(item => item.key === requestedSection) ? requestedSection : "overview";
  const accountTab: AdminTab = tabs.some(item => item.key === requestedTab) ? requestedTab as AdminTab : "users";
  const operationTab = requestedTab === "system" ? "system" : "jobs";
  const currentTab = section === "operations" ? operationTab : section === "accounts" ? accountTab
    : section === "content" ? (requestedTab === "profiles" ? "profiles" : "notices")
      : section === "audit" ? (requestedTab === "security" ? "security" : "history") : null;
  const open = (next: string, tab?: string, filters: AdminSearch = {}) => {
    const query = new URLSearchParams({ section: next, ...filters });
    if (tab) query.set("tab", tab);
    navigate(`/admin?${query}`);
  };
  const jobFilters = Object.fromEntries(["status", "attention"].flatMap(key => params.get(key) ? [[key, params.get(key)!]] : []));
  if (!auth || auth.user.role !== "admin") return <main id="main" tabIndex={-1} className="mx-auto max-w-5xl p-6">
    <h1 className="mb-4 text-heading-lg font-bold">관리자 페이지</h1>
    <Alert tone="danger" live="assertive" title="관리자 권한이 필요합니다.">관리자 계정으로 로그인한 뒤 이용하세요.</Alert>
  </main>;
  return <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1600px] px-4 py-6 md:px-6 space-y-5">
    <div>
      <h1 className="flex items-center gap-2 text-heading-lg font-bold text-fg-bolder"><ShieldCheck aria-hidden className="size-6" />관리자 페이지</h1>
    </div>
    <div className="grid items-start gap-4 lg:grid-cols-[13rem_minmax(0,1fr)]">
      {/* 대분류와 하위 탭을 두 번 거치지 않도록 모든 관리 화면을 한 메뉴에 펼친다. 항목마다 주소가 있어 새 탭·뒤로 가기가 그대로 동작한다. */}
      <nav aria-label="관리자 메뉴" className="rounded-lg border border-line bg-surface p-2 lg:sticky lg:top-4">
        {ADMIN_MENU.map(group => <div key={group.key} className="py-1">
          <p id={`admin-menu-${group.key}`} className="px-2 py-1 text-label-xs font-bold text-fg-subtle">{group.label}</p>
          <ul aria-labelledby={`admin-menu-${group.key}`} className="flex flex-wrap gap-1 lg:block lg:space-y-0.5">
            {group.items.map(item => {
              const active = item.section === section && (item.tab ?? null) === currentTab;
              return <li key={item.label}><PageLink href={adminHref(item.section, item.tab)} aria-current={active ? "page" : undefined}
                className={`flex min-h-10 items-center rounded-md px-3 text-label-sm focus-inset ${active ? "bg-secondary-5 font-bold text-secondary-70 shadow-[inset_3px_0_0_var(--color-secondary-70)]" : "text-fg hover:bg-gray-5"}`}>{item.label}</PageLink></li>;
            })}
          </ul>
        </div>)}
      </nav>
    <Card className="min-w-0 p-3 md:p-5">
        {section === "overview" && <AdminOverviewPanel onOpen={open} />}
        {section === "operations" && <>
          {operationTab === "system" ? <AdminSystemPanel /> : <AdminJobsPanel key={search} initialFilters={jobFilters} />}
        </>}
        {section === "accounts" && <>
            {accountTab === "sessions" && <SessionsPanel sessionRef={params.get("session_ref")} onCurrentRevoked={auth.signOut} />}
            {accountTab === "signup" && <RequestsPanel key="signup" signup />}
            {accountTab === "users" && <UsersPanel selfId={auth.user.id} />}
            {accountTab === "requests" && <RequestsPanel key="requests" />}
        </>}
        {section === "content" && <>
            {requestedTab === "profiles" ? <AdminProfilesPanel /> : <NoticeBoard />}
        </>}
        {section === "audit" && <>
          {requestedTab === "security" ? <AdminSecurityPanel onAudit={requestId => open("audit", "history", { request_id: requestId })} /> : <AdminAuditPanel key={search} initialRequestId={params.get("request_id") ?? ""} />}
        </>}
    </Card>
    </div>
  </main>;
}

function SessionsPanel({ onCurrentRevoked, sessionRef }: { onCurrentRevoked: () => Promise<void>; sessionRef: string | null }) {
  const toast = useToast();
  const sessions = useLoader(listAdminSessions, []);
  const [selected, setSelected] = useState<AdminSession | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const visible = sessions.data?.filter(session => !sessionRef || session.session_ref === sessionRef);
  const close = () => { if (!busy) { setSelected(null); setError(null); } };
  const revoke = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected || busy) return;
    setBusy(true); setError(null);
    try {
      await revokeAdminSession(selected.id);
      if (selected.is_current) await onCurrentRevoked();
      else { toast.success(`${selected.username}의 세션 #${selected.id}을 종료했습니다.`); await sessions.reload(); }
      setSelected(null);
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <section aria-label="접속 현황" className="space-y-3">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-body-xs text-fg-subtle">유효한 세션 · 마지막 요청 기준</span>
        {sessionRef && <>
          <Badge tone="info">연결된 세션만 표시</Badge>
          <HelpTooltip compact label="세션 검색 범위" content="세션 참조 ID가 일치하는 접속만 표시합니다. 이미 종료된 세션은 목록에 없습니다." />
          <Button size="xs" variant="tertiary" onClick={() => navigate("/admin?section=accounts&tab=sessions")}>전체 세션 보기</Button>
        </>}
      </div>
      <Button size="xs" variant="tertiary" busy={sessions.loading} icon={<RefreshCw />} onClick={() => void sessions.reload()}>접속 현황 새로고침</Button>
    </div>
    <LoadFeedback resource={sessions} label="접속 현황" />
    {visible && (visible.length ? <div className={`${tbl.wrap} max-h-[65dvh]`} tabIndex={0} role="region" aria-label="접속 세션 목록">
      <table className={tbl.table}><caption className="sr-only">이용자와 세션 생성·마지막 활동·만료 시각 및 종료 기능</caption>
        <thead className={tbl.thead}><tr>{["계정", "역할", "접속 환경", "로그인", "마지막 요청", "만료", "관리"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
        <tbody>{visible.map(session => <tr key={session.id} className={tbl.tr}>
          <td className={tbl.td}>{session.username}<span className="block text-body-xs text-fg-muted">세션 #{session.id}</span>{session.is_current && <Badge tone="primary">현재 로그인</Badge>}</td>
          <td className={tbl.td}>{session.role === "admin" ? "관리자" : "연구자"}</td>
          <td className={`${tbl.td} min-w-48 max-w-64 break-all`}><span className="font-mono text-body-xs">로그인 {session.login_ip ?? "미확인"}<br />최근 {session.last_ip ?? "미확인"}</span><details><summary className="mt-1 cursor-pointer text-label-xs">브라우저 정보</summary><p className="mt-1 text-body-xs text-fg-subtle">{session.user_agent ?? "미확인"}</p></details></td>
          <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(session.created_at)}</td>
          <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(session.last_seen_at)}</td>
          <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(session.expires_at)}</td>
          <td className={tbl.td}><Button size="xs" variant="tertiary" onClick={() => { setSelected(session); setError(null); }} aria-label={`${session.username} 세션 ${session.id} 종료`}>세션 종료</Button></td>
        </tr>)}</tbody>
      </table>
    </div> : <EmptyState>유효한 로그인 세션이 없습니다.</EmptyState>)}
    {selected && <Modal title="로그인 세션 종료" onClose={close} size="sm"><form onSubmit={event => void revoke(event)} className="space-y-4">
      <p className="text-body-sm"><strong>{selected.username}</strong>의 세션 #{selected.id}을 종료하시겠습니까?</p>
      {selected.is_current && <Alert tone="warning">현재 관리자 로그인도 종료됩니다.</Alert>}
      {error && <Alert tone="danger" live="assertive">{error}</Alert>}
      <ModalActions><Button variant="tertiary" disabled={busy} onClick={close}>취소</Button><Button type="submit" busy={busy}>종료 확인</Button></ModalActions>
    </form></Modal>}
  </section>;
}

function RequestsPanel({ signup = false }: { signup?: boolean }) {
  const toast = useToast();
  const [kind, setKind] = useState<AccountRequestKind>(signup ? "signup" : "password_reset");
  const [status, setStatus] = useState<AccountRequestStatus>("pending");
  const [offset, setOffset] = useState(0);
  const requests = useLoader(() => listAccountRequests(kind, status, offset), [kind, status, offset], { keepPreviousData: false });
  const [review, setReview] = useState<{ request: AccountRequest; decision: "approve" | "reject" } | null>(null);
  const [verified, setVerified] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const title = signup ? "가입 승인" : "계정 수정 요청";
  const close = () => { if (!busy) { setReview(null); setError(null); } };
  const openReview = (request: AccountRequest, decision: "approve" | "reject") => {
    setReview({ request, decision }); setVerified(false); setNote(""); setError(null);
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!review || busy || (review.decision === "approve" && review.request.requires_identity_verification && !verified)) return;
    setBusy(true); setError(null);
    try {
      await reviewAccountRequest(review.request.id, review.decision, verified, note.trim());
      toast.success(`${review.request.username}의 ${requestLabels[review.request.kind]} 신청을 ${review.decision === "approve" ? "승인" : "반려"}했습니다.`);
      setReview(null);
      await requests.reload();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <section aria-label={title} className="space-y-4">
    <div className="flex flex-wrap items-end gap-3">
      {!signup && <label className={labelTextClass}>요청 종류<select className={`${inputClass} block mt-1`} value={kind} onChange={event => { setKind(event.target.value as AccountRequestKind); setOffset(0); }}>
        <option value="password_reset">비밀번호 재설정</option><option value="username_change">아이디 변경</option>
      </select></label>}
      <label className={labelTextClass}>신청 상태<select className={`${inputClass} block mt-1`} value={status} onChange={event => { setStatus(event.target.value as AccountRequestStatus); setOffset(0); }}>
        <option value="pending">대기</option><option value="approved">승인</option><option value="rejected">반려</option>
      </select></label>
      <Button variant="tertiary" size="xs" busy={requests.loading} icon={<RefreshCw />} onClick={() => void requests.reload()}>신청 목록 새로고침</Button>
    </div>
    <LoadFeedback resource={requests} label={title} />
    {requests.data && (requests.data.items.length ? <div className={`${tbl.wrap} max-h-[60dvh]`} tabIndex={0} role="region" aria-label={`${title} 목록`}>
      <table className={tbl.table}><caption className="sr-only">{title} 신청자·변경 대상·신청 상태 및 검토 기능</caption>
        <thead className={tbl.thead}><tr>{["신청자", "요청", "신청 시각", "상태", "처리"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
        <tbody>{requests.data.items.map(item => <tr key={item.id} className={tbl.tr}>
          <td className={tbl.td}>{item.username}<span className="block text-body-xs text-fg-muted">신청 #{item.id}{item.target_user_id != null ? ` · 계정 #${item.target_user_id}` : ""}</span></td>
          <td className={tbl.td}>{requestLabels[item.kind]}{item.requested_username && <span className="block font-mono">변경 아이디: {item.requested_username}</span>}{item.requires_identity_verification && <span className="block text-body-xs text-warning-60">본인 확인 필요</span>}</td>
          <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(item.created_at)}</td>
          <td className={tbl.td}><Badge tone={item.status === "approved" ? "success" : item.status === "rejected" ? "gray" : "warning"}>{statusLabels[item.status]}</Badge>{item.processed_at && <span className="block text-body-xs text-fg-muted">{formatTime(item.processed_at)}</span>}</td>
          <td className={tbl.td}>{item.status === "pending" ? <div className="flex flex-wrap gap-2">
            <Button size="xs" onClick={() => openReview(item, "approve")} aria-label={`${item.username} 신청 ${item.id} 승인`}>승인</Button>
            <Button size="xs" variant="tertiary" onClick={() => openReview(item, "reject")} aria-label={`${item.username} 신청 ${item.id} 반려`}>반려</Button>
          </div> : <span className="break-words text-body-xs">{item.admin_note || "처리 완료"}</span>}</td>
        </tr>)}</tbody>
      </table>
    </div> : <EmptyState>해당 조건의 신청이 없습니다.</EmptyState>)}
    <div className="flex items-center justify-end gap-3">
      <Button size="xs" variant="tertiary" disabled={offset === 0 || requests.loading} onClick={() => setOffset(Math.max(0, offset - 25))}>이전</Button>
      <span className="text-body-xs">총 {requests.data?.total ?? "—"}건</span>
      <Button size="xs" variant="tertiary" disabled={!requests.data || offset + 25 >= requests.data.total || requests.loading} onClick={() => setOffset(offset + 25)}>다음</Button>
    </div>
    {review && <Modal title={`${requestLabels[review.request.kind]} ${review.decision === "approve" ? "승인" : "반려"} 확인`} onClose={close} size="sm">
      <form onSubmit={event => void submit(event)} className="space-y-4">
        <p className="text-body-sm"><strong>{review.request.username}</strong>의 신청 #{review.request.id}을 {review.decision === "approve" ? "승인" : "반려"}합니다.</p>
        {review.request.requested_username && <p className="text-body-sm">변경할 아이디: <strong>{review.request.requested_username}</strong></p>}
        {review.decision === "approve" && review.request.kind !== "signup" && <Alert tone="warning">대상 계정의 기존 로그인 세션이 종료됩니다.</Alert>}
        {review.decision === "approve" && review.request.requires_identity_verification && <label className="flex items-start gap-2 text-body-sm">
          <input type="checkbox" checked={verified} onChange={event => setVerified(event.target.checked)} disabled={busy} required className="mt-1 accent-primary-50" />
          <span>별도 절차로 신청자의 본인 여부를 확인했습니다.</span>
        </label>}
        <label className={labelTextClass}>처리 메모 (선택)<textarea className={`${textareaClass} block mt-1 w-full`} value={note} maxLength={1000} rows={3} disabled={busy} onChange={event => setNote(event.target.value)} /></label>
        {error && <Alert tone="danger" live="assertive">{error}</Alert>}
        <ModalActions><Button variant="tertiary" disabled={busy} onClick={close}>취소</Button><Button type="submit" busy={busy} disabled={review.decision === "approve" && review.request.requires_identity_verification && !verified}>{review.decision === "approve" ? "승인 확정" : "반려 확정"}</Button></ModalActions>
      </form>
    </Modal>}
  </section>;
}
