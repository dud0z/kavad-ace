import { useContext, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, House, LogOut, Settings, ShieldCheck, UserRound } from "lucide-react";
import { createAccount, listAccounts, listAuditEvents, updateAccount, type Account } from "../authApi";
import { AuthContext } from "../context/authContext";
import { useLoader } from "../hooks/useLoader";
import { errorText, formatTime } from "../lib/format";
import { inputClass, labelTextClass, tbl } from "../lib/styles";
import { PageLink } from "./PageLink";
import { LoadFeedback } from "./LoadFeedback";
import { Alert, Badge, Button, EmptyState } from "./ui";

export function AccountControls({ hideNavigation = false, compact = false }: {
  /** 상단에 주요 메뉴가 있으면 같은 링크를 중복해 넣지 않는다. "md"는 주요 메뉴를 숨기는 좁은 화면에서만 이 메뉴에 링크를 둔다. */
  hideNavigation?: boolean | "md"; compact?: boolean;
}) {
  const auth = useContext(AuthContext);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const menuRef = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!compact) return;
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && menuRef.current && !menuRef.current.contains(event.target)) menuRef.current.open = false;
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [compact]);
  if (!auth) return null;
  const signOut = async () => {
    setBusy(true); setError(null);
    try { await auth.signOut(); } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  const content = <div className="flex flex-wrap items-center gap-2 text-label-xs">
    {!hideNavigation && <PageLink href={compact ? "/" : "/work"} className="text-link underline">{compact ? "프로젝트 홈" : "내 작업"}</PageLink>}
    <span>{auth.user.username} · {auth.user.role === "admin" ? "관리자" : "연구자"}</span>
    {!hideNavigation && auth.user.role === "admin" && <PageLink href="/admin" className="text-link underline">관리자 페이지</PageLink>}
    <PageLink href="/account-request" className="text-link underline">계정 변경 요청</PageLink>
    <Button variant="text" size="xs" busy={busy} onClick={() => void signOut()}>로그아웃</Button>
    {error && <span role="alert" className="text-danger-60">{error}</span>}
  </div>;
  const menuLinkClass = "flex min-h-11 items-center gap-3 rounded-md px-3 py-2 text-label-sm font-medium text-fg no-underline hover:bg-secondary-5 active:bg-secondary-10";
  const navLinkClass = hideNavigation === "md" ? `${menuLinkClass} md:hidden` : menuLinkClass;
  const showNavigation = hideNavigation !== true;
  const closeMenu = () => { if (menuRef.current) menuRef.current.open = false; };
  return compact ? <details ref={menuRef} className="group/account relative shrink-0" onBlur={event => {
    if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) closeMenu();
  }} onKeyDown={event => {
    if (event.key === "Escape") { event.preventDefault(); if (menuRef.current) menuRef.current.open = false; menuRef.current?.querySelector("summary")?.focus(); }
  }}>
    <summary aria-label="계정 메뉴" title={`${auth.user.username} · ${auth.user.role === "admin" ? "관리자" : "연구자"}`}
      className="flex min-h-10 cursor-pointer list-none items-center gap-2 rounded-md border border-line px-3 text-label-sm font-medium hover:bg-secondary-5 active:bg-secondary-10 group-open/account:border-primary-60 group-open/account:bg-primary-5 group-open/account:text-primary-60 [&::-webkit-details-marker]:hidden">
      <UserRound aria-hidden className="size-5" /><span>계정</span><ChevronDown aria-hidden className="size-4 group-open/account:rotate-180" />
    </summary>
    <div className="absolute right-0 top-full z-50 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-xl border border-line bg-surface shadow-lg" aria-label="계정 및 관리 메뉴">
      <div className="border-b border-line px-5 py-4">
        <p className="mb-2 text-body-xs text-fg-subtle">로그인 계정</p>
        <div className="flex items-start gap-2">
          <span className="min-w-0 flex-1 break-all text-heading-xs font-bold text-fg-bolder">{auth.user.username}</span>
          <Badge tone={auth.user.role === "admin" ? "primary" : "gray"} className="shrink-0">{auth.user.role === "admin" ? "관리자" : "연구자"}</Badge>
        </div>
      </div>
      <nav aria-label="계정 페이지" className="space-y-1 p-2">
        {showNavigation && <PageLink href="/" className={navLinkClass} onClick={closeMenu}>
          <House aria-hidden className="size-5 shrink-0 text-fg-subtle" /><span className="flex-1">프로젝트 홈</span><ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        </PageLink>}
        {showNavigation && auth.user.role === "admin" && <PageLink href="/admin" className={navLinkClass} onClick={closeMenu}>
          <ShieldCheck aria-hidden className="size-5 shrink-0 text-fg-subtle" /><span className="flex-1">관리자 페이지</span><ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        </PageLink>}
        <PageLink href="/account-request" className={menuLinkClass} onClick={closeMenu}>
          <Settings aria-hidden className="size-5 shrink-0 text-fg-subtle" /><span className="flex-1">계정 변경 요청</span><ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        </PageLink>
      </nav>
      <div className="border-t border-line p-2">
        <Button variant="text" size="sm" busy={busy} icon={<LogOut />} className="min-h-11 w-full justify-start gap-3 px-3 text-label-sm [&_svg]:size-5" onClick={() => void signOut()}>로그아웃</Button>
        {error && <p role="alert" className="px-3 pb-2 pt-1 text-body-sm text-danger-60">{error}</p>}
      </div>
    </div>
  </details> : content;
}

export function UsersPanel({ selfId }: { selfId: number }) {
  const formId = useId();
  const accounts = useLoader(listAccounts, []);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Account["role"]>("researcher");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Account | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const mutate = async (operation: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true); setError(null);
    try { await operation(); await accounts.reload(); }
    catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void mutate(async () => { await createAccount(username, password, role); setUsername(""); setPassword(""); });
  };
  return <section aria-label="사용자 계정 관리" className="space-y-4">
    <form aria-label="사용자 계정 생성" onSubmit={submit} className="grid sm:grid-cols-2 gap-3">
      <p className="sm:col-span-2 text-body-xs text-fg-subtle">새 사용자 이름·초기 비밀번호는 필수 입력입니다.</p>
      <div><label className={labelTextClass}>새 사용자 이름<input className={`${inputClass} mt-2 w-full`} value={username} autoComplete="off" maxLength={64} pattern="[a-zA-Z0-9_.\-]+" required aria-describedby={`${formId}-username-hint`} onChange={e => setUsername(e.target.value)} /></label><p id={`${formId}-username-hint`} className="mt-2 text-body-xs text-fg-subtle">영문·숫자·밑줄·점·하이픈, 1~64자</p></div>
      <div><label className={labelTextClass}>초기 비밀번호<input className={`${inputClass} mt-2 w-full`} value={password} type="password" autoComplete="new-password" minLength={12} maxLength={128} required aria-describedby={`${formId}-password-hint`} onChange={e => setPassword(e.target.value)} /></label><p id={`${formId}-password-hint`} className="mt-2 text-body-xs text-fg-subtle">비밀번호는 12~128자로 입력하세요.</p></div>
      <label className={labelTextClass}>역할<select className={`${inputClass} mt-1 w-full`} value={role} onChange={e => setRole(e.target.value as Account["role"])}><option value="researcher">연구자</option><option value="admin">관리자</option></select></label>
      <div className="flex items-end pb-1.5"><Button type="submit" busy={busy}>계정 만들기</Button></div>
    </form>
    {error && <Alert tone="danger" live="assertive">{error}</Alert>}
    <LoadFeedback resource={accounts} label="사용자 계정" />
    {accounts.data && <div className={`${tbl.wrap} max-h-[40dvh]`} tabIndex={0} role="region" aria-label="사용자 계정 목록"><table className={tbl.table}>
      <caption className="sr-only">사용자 계정의 역할·활성 상태 및 관리 기능</caption>
      <thead className={tbl.thead}><tr>{["계정", "역할", "상태", "관리"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
      <tbody>{accounts.data.map(account => <tr key={account.id} className={tbl.tr}>
        <td className={tbl.td}>{account.username}{account.id === selfId && " (본인)"}</td>
        <td className={tbl.td}><select aria-label={`${account.username} 역할`} className={inputClass} value={account.role} disabled={busy || account.id === selfId} onChange={e => void mutate(() => updateAccount(account.id, { role: e.target.value as Account["role"] }))}><option value="researcher">연구자</option><option value="admin">관리자</option></select></td>
        <td className={tbl.td}><Badge tone={account.active ? "success" : "gray"}>{account.active ? "사용 중" : "비활성"}</Badge></td>
        <td className={`${tbl.td} space-x-2`}><Button size="xs" variant="tertiary" disabled={busy || account.id === selfId} onClick={() => void mutate(() => updateAccount(account.id, { active: !account.active }))}>{account.active ? "비활성화" : "활성화"}</Button><Button size="xs" variant="text" disabled={busy} onClick={() => { setEditing(account); setNewPassword(""); }}>비밀번호 변경<span className="sr-only">: {account.username}</span></Button></td>
      </tr>)}</tbody>
    </table></div>}
    {editing && <form aria-label={`${editing.username} 비밀번호 변경`} className="border border-line rounded-lg p-4 space-y-3" onSubmit={event => {
      event.preventDefault(); void mutate(async () => { await updateAccount(editing.id, { password: newPassword }); setEditing(null); setNewPassword(""); });
    }}>
      <label className={labelTextClass}>{editing.username} 새 비밀번호<input className={`${inputClass} mt-1 w-full`} type="password" autoComplete="new-password" minLength={12} maxLength={128} required aria-describedby={`${formId}-reset-hint`} value={newPassword} onChange={e => setNewPassword(e.target.value)} /></label>
      <p id={`${formId}-reset-hint`} className="text-body-xs text-fg-subtle">새 비밀번호는 필수 입력입니다. 12~128자로 입력하세요. 변경하면 해당 계정의 기존 로그인 세션이 만료됩니다.</p>
      <div className="flex gap-2"><Button type="submit" busy={busy}>비밀번호 저장</Button><Button variant="tertiary" disabled={busy} onClick={() => { setEditing(null); setNewPassword(""); }}>취소</Button></div>
    </form>}
  </section>;
}

export function AuditPanel() {
  const [offset, setOffset] = useState(0);
  const events = useLoader(() => listAuditEvents(offset), [offset], { keepPreviousData: false });
  return <section aria-label="감사 이력">
    <LoadFeedback resource={events} label="감사 이력" />
    {events.data && (events.data.items.length ? <div className={`${tbl.wrap} max-h-[50dvh]`} tabIndex={0} role="region" aria-label="감사 이력 목록"><table className={tbl.table}>
      <caption className="sr-only">요청 시각·사용자·요청 경로·대상 및 처리 결과 감사 이력</caption>
      <thead className={tbl.thead}><tr>{["시각", "사용자", "요청", "대상", "결과"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
      <tbody>{events.data.items.map(event => <tr key={event.id} className={tbl.tr}>
        <td className={`${tbl.td} whitespace-nowrap`}>{formatTime(event.created_at)}</td><td className={tbl.td}>{event.username ?? "미인증"}</td>
        <td className={`${tbl.td} font-mono text-body-xs break-all`}>{event.method} {event.route}</td>
        <td className={`${tbl.td} break-all text-body-xs`}>{event.target_json && Object.keys(event.target_json).length ? JSON.stringify(event.target_json) : "—"}{event.request_id && <span className="block text-fg-muted">요청 ID: {event.request_id}</span>}</td>
        <td className={tbl.td}>{event.status_code}</td>
      </tr>)}</tbody>
    </table></div> : <EmptyState>기록된 감사 이력이 없습니다.</EmptyState>)}
    <div className="flex items-center gap-3 justify-end mt-3"><Button variant="tertiary" size="xs" disabled={offset === 0 || events.loading} onClick={() => setOffset(Math.max(0, offset - 25))}>이전</Button><span className="text-body-xs">총 {events.data?.total ?? "—"}건</span><Button variant="tertiary" size="xs" disabled={!events.data || offset + 25 >= events.data.total || events.loading} onClick={() => setOffset(offset + 25)}>다음</Button></div>
  </section>;
}
