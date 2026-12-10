import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api";
import { currentSession, login, logout, type AuthSession } from "../authApi";
import { AuthContext } from "../context/authContext";
import { AUTH_EXPIRED_EVENT, setCsrfToken } from "../lib/authSession";
import { errorText } from "../lib/format";
import { PLATFORM_NAME } from "../lib/brand";
import { inputClass, labelTextClass } from "../lib/styles";
import { navigate, useAppPath } from "../lib/navigation";
import { isWorkspacePath } from "../lib/workspaceRoute";
import { PageLink } from "./PageLink";
import { HomePage } from "./HomePage";
import { RegistrationPage } from "./RegistrationPage";
import { AccountRequestPage } from "./AccountRequestPage";
import { AdminPage } from "./AdminPage";
import { PortalHeader } from "./PortalHeader";
import { SkipLink } from "./SkipLink";
import { Alert, Button, Card, Spinner } from "./ui";

export function AuthGate({ children }: { children: ReactNode }) {
  const path = useAppPath();
  const [session, setSession] = useState<AuthSession | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [generation, setGeneration] = useState(0);
  const loginId = useId();
  const previousPath = useRef(path);
  useEffect(() => {
    if (loading || previousPath.current === path) return;
    // 작업대 안의 모듈·회차 이동은 같은 화면의 탐색이므로 누른 자리의 초점을 빼앗지 않는다.
    const withinWorkspace = isWorkspacePath(previousPath.current) && isWorkspacePath(path);
    previousPath.current = path;
    // 새 페이지의 시작으로 초점을 옮겨 화면 전환을 키보드 사용자에게도 전달한다.
    if (!withinWorkspace) document.getElementById("main")?.focus();
  }, [path, loading]);
  useEffect(() => { if (session && path === "/login") navigate("/"); }, [session, path]);
  useEffect(() => {
    let active = true;
    const expire = () => {
      setGeneration(value => value + 1);
      setSession(null); setCsrfToken(null); setPassword("");
      setError("로그인이 만료되었습니다. 다시 로그인해주세요.");
      navigate("/login");
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, expire);
    void currentSession().then((value) => {
      if (active) { setCsrfToken(value.csrf_token); setSession(value); }
    }).catch((err: unknown) => {
      if (active && !(err instanceof ApiError && err.status === 401)) setError(errorText(err));
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; window.removeEventListener(AUTH_EXPIRED_EVENT, expire); };
  }, []);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const value = await login(username, password);
      setCsrfToken(value.csrf_token); setSession(value); setPassword("");
      setGeneration(value => value + 1);
      // 공유받은 분석 링크로 들어와 로그인했다면 그 화면을 그대로 연다.
      if (!window.location.pathname.startsWith("/projects/")) navigate("/");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  const signOut = async () => {
    try { await logout(); } catch (err) { if (!(err instanceof ApiError && err.status === 401)) throw err; }
    setCsrfToken(null); setSession(null); setPassword(""); setError(null);
    setGeneration(value => value + 1);
    navigate("/");
  };
  if (loading) return <Spinner label="로그인 상태를 확인하는 중입니다..." className="py-20" />;
  const workspacePath = isWorkspacePath(path);
  const protectedPath = workspacePath || path === "/admin";
  const loginForm = <><form aria-label="로그인" onSubmit={submit} className="mt-5 space-y-4">
        <p className="text-body-xs text-fg-subtle">모든 항목은 필수 입력입니다.</p>
        <label className={labelTextClass}>사용자 이름<input className={`${inputClass} mt-2 w-full`} autoComplete="username" required maxLength={64} aria-describedby={error ? `${loginId}-error` : undefined} value={username} onChange={(e) => setUsername(e.target.value)} /></label>
        <label className={labelTextClass}>비밀번호<input type="password" className={`${inputClass} mt-2 w-full`} autoComplete="current-password" required maxLength={128} aria-describedby={error ? `${loginId}-error` : undefined} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        {error && <div id={`${loginId}-error`}><Alert tone="danger" live="assertive">{error}</Alert></div>}
        <Button type="submit" busy={busy} className="w-full">로그인</Button>
      </form>
      <div className="flex flex-wrap gap-4 mt-5 text-body-xs text-link underline"><PageLink href="/account-request">ID·비밀번호 변경 요청</PageLink></div></>;
  const loginPage = <main id="main" tabIndex={-1} className="flex items-center justify-center p-4 py-10">
    <Card className="w-full max-w-md">
      <h1 className="text-heading-lg font-bold">{PLATFORM_NAME} 로그인</h1>
      {loginForm}
      <PageLink href="/register" className="mt-4 inline-block text-body-sm text-link underline">계정 생성 신청</PageLink>
    </Card>
  </main>;
  let page: ReactNode;
  if (!session && protectedPath) page = loginPage;
  else if (session && workspacePath) page = children;
  else if (path === "/") page = <HomePage loginForm={loginForm} />;
  else if (path === "/register") page = <RegistrationPage />;
  else if (path === "/account-request") page = <AccountRequestPage />;
  else if (path === "/admin" && session) page = session.user.role === "admin" ? <AdminPage /> : <main id="main" tabIndex={-1} className="max-w-3xl mx-auto p-8"><h1 className="mb-4 text-heading-lg font-bold">관리자 전용 페이지</h1><Alert tone="danger">관리자 권한이 필요합니다.</Alert><PageLink href="/work" className="text-link underline mt-4 inline-block">내 작업으로 이동</PageLink></main>;
  else if (path === "/login") page = loginPage;
  else page = <main id="main" tabIndex={-1} className="max-w-3xl mx-auto p-8"><h1 className="text-heading-lg font-bold">페이지를 찾을 수 없습니다.</h1><PageLink href="/" className="text-link underline mt-4 inline-block">홈으로 이동</PageLink></main>;
  const content = <>{path !== "/" && !(session && workspacePath) && <><SkipLink /><PortalHeader compact /></>}{page}</>;
  return session ? <AuthContext.Provider key={generation} value={{ user: session.user, signOut }}>{content}</AuthContext.Provider> : content;
}
