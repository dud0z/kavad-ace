import { useContext, useState, type ReactNode } from "react";
import { LogIn } from "lucide-react";
import { getProfiles } from "../api";
import { AuthContext } from "../context/authContext";
import { useLoader } from "../hooks/useLoader";
import { navigate } from "../lib/navigation";
import { workspaceHref } from "../lib/workspaceRoute";
import { PLATFORM_FULL_NAME, PLATFORM_NAME } from "../lib/brand";
import { CreateProjectModal } from "./Modals";
import { NoticeBoard } from "./NoticeBoard";
import { PortalAdminDashboard } from "./PortalAdminDashboard";
import { PortalHeader } from "./PortalHeader";
import { PortalWorkList } from "./PortalWorkList";
import { RegistrationForm } from "./RegistrationPage";
import { SkipLink } from "./SkipLink";
import { ResultsDashboard } from "./ResultsDashboard";
import { TechnologyDialog } from "./TechnologyDialog";
import { CreditsDialog } from "./CreditsDialog";
import { Alert, Button, Card, Modal, Spinner, Tabs, TabPanel } from "./ui";

export function HomePage({ loginForm }: { loginForm?: ReactNode }) {
  const auth = useContext(AuthContext);
  const [accountTab, setAccountTab] = useState<"login" | "register">("login");
  const [creating, setCreating] = useState(false);
  const [showTechnology, setShowTechnology] = useState(false);
  const [showCredits, setShowCredits] = useState(false);
  const [homeTab, setHomeTab] = useState<"results" | "work">("results");
  const profiles = useLoader(getProfiles, [auth?.user.id], { autoLoad: Boolean(auth) });
  const openWorkspace = (projectId: number, runId: number | null) => {
    navigate(workspaceHref({ projectId, runId }));
  };
  return <div className="min-h-dvh bg-surface-subtle">
    <SkipLink />
    <PortalHeader />
    <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1600px] px-4 py-5 md:px-6 md:py-6">
      {/* 로그인한 홈은 탭과 목록이 곧 내용이므로 제목 줄을 따로 두지 않는다. 화면 낭독기용 제목만 남긴다. */}
      <h1 className={auth ? "sr-only" : "mb-5 text-heading-lg font-bold text-secondary-80"}>프로젝트 홈</h1>
      {!auth ? <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(20rem,25rem)]">
        <NoticeBoard />
        <Card labelledBy="portal-account" className="!p-0 overflow-hidden">
          <div className="border-b border-line bg-secondary-80 px-5 py-4 text-white"><h2 id="portal-account" className="flex items-center gap-2 text-heading-xs font-bold"><LogIn aria-hidden className="size-5" />계정</h2></div>
          <div className="p-5"><Tabs items={[{ key: "login", label: "로그인" }, { key: "register", label: "회원가입" }]} value={accountTab} onChange={setAccountTab} label="계정 메뉴" idPrefix="portal-account" />
            <TabPanel idPrefix="portal-account" tabKey={accountTab} className="pt-1">{accountTab === "login" ? loginForm : <RegistrationForm onLogin={() => setAccountTab("login")} />}</TabPanel>
          </div>
        </Card>
      </div> : <div className={`grid items-start gap-5 ${auth.user.role === "admin" ? "min-[1440px]:grid-cols-[minmax(0,1fr)_18rem]" : ""}`}>
        {/* 공지사항을 가장 먼저 보여 주고 그 아래에 결과·작업 목록을 둔다. 관리 현황은 넓은 화면에서 옆 열로 빼 본문을 밀어내지 않게 한다. */}
        <div className="min-w-0 space-y-5">
          <NoticeBoard />
          <div>
            <Tabs items={[{ key: "results", label: "분석 결과" }, { key: "work", label: "작업 목록" }]} value={homeTab} onChange={setHomeTab} label="홈 메뉴" idPrefix="home" />
            <TabPanel idPrefix="home" tabKey={homeTab} className="pt-4">
              {homeTab === "results" ? <ResultsDashboard profiles={profiles.data ?? []} onCreate={() => setCreating(true)} />
                : <PortalWorkList onOpen={openWorkspace} onCreate={() => setCreating(true)} />}
            </TabPanel>
          </div>
        </div>
        {auth.user.role === "admin" && <PortalAdminDashboard />}
      </div>}
      <footer className="mt-6 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3 text-body-xs text-fg-muted">
        <span>{PLATFORM_NAME} · {PLATFORM_FULL_NAME}</span>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <button type="button" aria-haspopup="dialog" onClick={() => setShowCredits(true)} className="rounded-sm text-link underline underline-offset-2 focus-inset">Credits</button>
          <button type="button" aria-haspopup="dialog" onClick={() => setShowTechnology(true)} className="rounded-sm text-link underline underline-offset-2 focus-inset">기술 스택 · 버전</button>
          <span>대구가톨릭대학교 학부 캡스톤 과제 · 국가첨단백신개발센터 공식 서비스 아님</span>
        </div>
      </footer>
    </main>
    {showCredits && <CreditsDialog onClose={() => setShowCredits(false)} />}
    {showTechnology && <TechnologyDialog onClose={() => setShowTechnology(false)} />}
    {creating && (profiles.data ? <CreateProjectModal profiles={profiles.data} onClose={() => setCreating(false)} onCreated={project => openWorkspace(project.id, null)} /> : <Modal title="프로젝트 준비" onClose={() => setCreating(false)} size="sm">
      {profiles.error ? <Alert tone="danger">{profiles.error}</Alert> : <Spinner label="프로파일을 불러오는 중입니다..." />}
      <div className="mt-4 flex justify-end gap-2">{profiles.error && <Button variant="tertiary" onClick={() => void profiles.reload()}>다시 시도</Button>}<Button variant="tertiary" onClick={() => setCreating(false)}>취소</Button></div>
    </Modal>)}
  </div>;
}
