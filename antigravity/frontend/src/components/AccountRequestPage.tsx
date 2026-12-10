import { useContext, useId, useRef, useState, type FormEvent } from "react";
import { requestAccountChange } from "../accountApi";
import { AuthContext } from "../context/authContext";
import { errorText } from "../lib/format";
import { PageLink } from "./PageLink";
import { inputClass, labelTextClass } from "../lib/styles";
import { Alert, Button, Card } from "./ui";

export function AccountRequestPage() {
  const auth = useContext(AuthContext);
  const [username, setUsername] = useState(auth?.user.username ?? "");
  const [kind, setKind] = useState<"password_reset" | "username_change">("password_reset");
  const [requested, setRequested] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const [busy, setBusy] = useState(false);
  const formId = useId();
  const confirmationRef = useRef<HTMLInputElement>(null);
  const [confirmationInvalid, setConfirmationInvalid] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return;
    if (kind === "password_reset" && password !== confirmation) { setError(null); setConfirmationInvalid(true); confirmationRef.current?.focus(); return; }
    setConfirmationInvalid(false);
    setBusy(true); setError(null);
    try {
      await requestAccountChange({ username, kind, requested_username: kind === "username_change" ? requested : undefined, new_password: kind === "password_reset" ? password : undefined });
      setPassword(""); setConfirmation(""); setSubmitted(true);
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <main id="main" tabIndex={-1} className="max-w-lg mx-auto p-4 md:py-10"><Card>
    <h1 className="text-heading-lg font-bold">ID·비밀번호 변경 요청</h1>
    {submitted ? <div role="status" className="space-y-4 mt-4"><h2 className="text-heading-xs font-bold">요청 접수 · 관리자 검토 대기</h2><PageLink href="/login" className="text-link underline">로그인 페이지로 이동</PageLink></div> : <form aria-label="ID·비밀번호 변경 요청" onSubmit={submit} className="space-y-5 mt-4" aria-describedby={error ? `${formId}-error` : undefined}>
      <p className="text-body-sm text-fg-subtle">모든 입력 항목은 필수입니다. 본인 확인·관리자 승인 후 적용됩니다.</p>
      <label className={labelTextClass}>현재 ID<input className={`${inputClass} w-full mt-1`} required maxLength={64} autoComplete="username" value={username} readOnly={Boolean(auth)} onChange={e => setUsername(e.target.value)} /></label>
      <label className={labelTextClass}>요청 종류<select className={`${inputClass} w-full mt-1`} value={kind} onChange={e => { setKind(e.target.value as typeof kind); setPassword(""); setConfirmation(""); setConfirmationInvalid(false); setError(null); }}><option value="password_reset">비밀번호 재설정</option><option value="username_change">ID 변경</option></select></label>
      {kind === "username_change" ? <div><label className={labelTextClass}>변경할 ID<input className={`${inputClass} w-full mt-2`} required maxLength={64} pattern="[a-zA-Z0-9_.\-]+" aria-describedby={`${formId}-username-hint`} value={requested} onChange={e => setRequested(e.target.value)} /></label><p id={`${formId}-username-hint`} className="mt-2 text-body-xs text-fg-subtle">영문·숫자·._- 1~64자, 대소문자 구분 없음</p></div> : <>
        <div><label className={labelTextClass}>새 비밀번호<input type="password" className={`${inputClass} w-full mt-2`} required minLength={12} maxLength={128} autoComplete="new-password" aria-describedby={`${formId}-password-hint`} value={password} onChange={e => { setPassword(e.target.value); setConfirmationInvalid(false); }} /></label><p id={`${formId}-password-hint`} className="mt-2 text-body-xs text-fg-subtle">비밀번호는 12~128자로 입력하세요.</p></div>
        <div><label className={labelTextClass}>새 비밀번호 확인<input ref={confirmationRef} type="password" className={`${inputClass} w-full mt-2`} required minLength={12} maxLength={128} autoComplete="new-password" aria-invalid={confirmationInvalid || undefined} aria-describedby={`${formId}-confirmation-${confirmationInvalid ? "error" : "hint"}`} value={confirmation} onChange={e => { setConfirmation(e.target.value); setConfirmationInvalid(false); }} /></label>
          {confirmationInvalid ? <p id={`${formId}-confirmation-error`} role="alert" className="mt-2 text-body-sm text-fg-danger">비밀번호 확인이 일치하지 않습니다.</p> : <p id={`${formId}-confirmation-hint`} className="mt-2 text-body-xs text-fg-subtle">새 비밀번호를 다시 입력하세요.</p>}
        </div>
      </>}
      <p className="text-body-xs text-fg-subtle">ID를 잊은 경우 관리자에게 문의하세요.</p>
      {error && <div id={`${formId}-error`}><Alert tone="danger" live="assertive">{error}</Alert></div>}
      <Button type="submit" busy={busy}>변경 요청 제출</Button>
    </form>}
  </Card></main>;
}
