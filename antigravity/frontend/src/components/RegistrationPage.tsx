import { useId, useRef, useState, type FormEvent } from "react";
import { requestRegistration } from "../accountApi";
import { errorText } from "../lib/format";
import { PageLink } from "./PageLink";
import { inputClass, labelTextClass } from "../lib/styles";
import { Alert, Button, Card } from "./ui";

export function RegistrationPage() {
  return <main id="main" tabIndex={-1} className="max-w-lg mx-auto p-4 md:py-10"><Card>
    <h1 className="text-heading-lg font-bold">계정 생성 신청</h1>
    <RegistrationForm />
  </Card></main>;
}

export function RegistrationForm({ onLogin }: { onLogin?: () => void }) {
  const [username, setUsername] = useState("");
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
    if (password !== confirmation) { setError(null); setConfirmationInvalid(true); confirmationRef.current?.focus(); return; }
    setConfirmationInvalid(false);
    setBusy(true); setError(null);
    try { await requestRegistration(username, password); setPassword(""); setConfirmation(""); setSubmitted(true); }
    catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <>{submitted ? <div className="space-y-4 mt-4" role="status">
      <h2 className="text-heading-xs font-bold">가입 신청 접수 · 관리자 승인 대기</h2>
      {onLogin ? <Button variant="tertiary" onClick={onLogin}>로그인으로</Button> : <PageLink href="/login" className="text-link underline">로그인 페이지로 이동</PageLink>}
    </div> : <form aria-label="계정 생성 신청" onSubmit={submit} className="space-y-5 mt-4" aria-describedby={error ? `${formId}-error` : undefined}>
      <p className="text-body-sm text-fg-subtle">모든 항목은 필수 입력입니다. 관리자 승인 후 이용할 수 있습니다.</p>
      <div>
        <label className={labelTextClass}>ID<input className={`${inputClass} w-full mt-2`} required maxLength={64} pattern="[a-zA-Z0-9_.\-]+" autoComplete="username" aria-describedby={`${formId}-username-hint`} value={username} onChange={e => setUsername(e.target.value)} /></label>
        <p id={`${formId}-username-hint`} className="mt-2 text-body-xs text-fg-subtle">영문·숫자·._- 1~64자, 대소문자 구분 없음</p>
      </div>
      <div>
        <label className={labelTextClass}>비밀번호<input type="password" className={`${inputClass} w-full mt-2`} required minLength={12} maxLength={128} autoComplete="new-password" aria-describedby={`${formId}-password-hint`} value={password} onChange={e => { setPassword(e.target.value); setConfirmationInvalid(false); }} /></label>
        <p id={`${formId}-password-hint`} className="mt-2 text-body-xs text-fg-subtle">비밀번호는 12~128자로 입력하세요.</p>
      </div>
      <div>
        <label className={labelTextClass}>비밀번호 확인<input ref={confirmationRef} type="password" className={`${inputClass} w-full mt-2`} required minLength={12} maxLength={128} autoComplete="new-password" aria-invalid={confirmationInvalid || undefined} aria-describedby={`${formId}-confirmation-${confirmationInvalid ? "error" : "hint"}`} value={confirmation} onChange={e => { setConfirmation(e.target.value); setConfirmationInvalid(false); }} /></label>
        {confirmationInvalid ? <p id={`${formId}-confirmation-error`} role="alert" className="mt-2 text-body-sm text-fg-danger">비밀번호 확인이 일치하지 않습니다.</p>
          : <p id={`${formId}-confirmation-hint`} className="mt-2 text-body-xs text-fg-subtle">위에서 입력한 비밀번호를 다시 입력하세요.</p>}
      </div>
      {error && <div id={`${formId}-error`}><Alert tone="danger" live="assertive">{error}</Alert></div>}
      <Button type="submit" busy={busy} className="w-full">승인 신청</Button>
    </form>}
  </>;
}
