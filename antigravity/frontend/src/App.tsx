import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { FolderPlus, PlayCircle, RefreshCw } from "lucide-react";
import { Navbar } from "./components/Navbar";
import { Workspace } from "./components/Workspace";
import { CreateProjectModal, CreateRunModal } from "./components/Modals";
import { LoadFeedback } from "./components/LoadFeedback";
import { API_CONNECTION_EVENT, type ApiConnection } from "./lib/apiConnection";
import { Alert, Button, Card, HelpTooltip, Spinner } from "./components/ui";
import { useToast } from "./context/toastContext";
import { AuthContext } from "./context/authContext";
import { errorText } from "./lib/format";
import { projectDisplayName } from "./lib/labels";
import { useAppLocation } from "./lib/navigation";
import { goToWorkspace, isWorkspacePath, readWorkspaceRoute } from "./lib/workspaceRoute";
import { getHealth, getProfiles, getProjectRuns, getProjects } from "./api";
import type { AnalysisRun, Health, AntigenProfile, Project } from "./types";
import { SkipLink } from "./components/SkipLink";

function readStored(key: string): number | null {
  try {
    const v = localStorage.getItem(key);
    const parsed = v ? Number(v) : null;
    return parsed !== null && Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
  } catch {
    return null;
  }
}
function store(key: string, value: number | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, String(value));
  } catch {
    /* 브라우저 저장소를 사용할 수 없는 경우 선택값을 저장하지 않는다. */
  }
}

interface RunsState { projectId: number | null; status: "loading" | "ready" | "error"; list: AnalysisRun[]; error: string | null }
const PENDING_RUNS: RunsState = { projectId: null, status: "loading", list: [], error: null };

export default function App() {
  const toast = useToast();
  const auth = useContext(AuthContext);
  // 프로젝트·회차 선택의 기준은 주소다. 뒤로·앞으로 이동과 공유 링크가 같은 선택을 다시 연다.
  const location = useAppLocation();
  const route = useMemo(() => readWorkspaceRoute(new URL(location, window.location.origin)), [location]);
  // 공용 legacy 키는 다른 계정의 선택일 수 있으므로 읽거나 이관하지 않는다.
  const projectStorageKey = `kavad.projectId:${auth?.user.id ?? "guest"}`;
  const runStorageKey = `kavad.runId:${auth?.user.id ?? "guest"}`;
  const [health, setHealth] = useState<Health | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(true);
  const initialLoad = useRef(0);
  const [connection, setConnection] = useState<ApiConnection | null>(null);
  useEffect(() => {
    const receive = (event: Event) => {
      const next = (event as CustomEvent<ApiConnection>).detail;
      setConnection((previous) => previous?.state === next.state && previous?.message === next.message ? previous : next);
    };
    window.addEventListener(API_CONNECTION_EVENT, receive);
    return () => window.removeEventListener(API_CONNECTION_EVENT, receive);
  }, []);
  const [profiles, setProfiles] = useState<AntigenProfile[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [runsState, setRunsState] = useState<RunsState>(PENDING_RUNS);
  const runRequest = useRef(0);
  const [modal, setModal] = useState<"project" | "run" | null>(null);

  // 주소가 가리키는 프로젝트가 없을 때만 이 계정이 마지막으로 연 프로젝트, 그다음 첫 프로젝트로 보정한다.
  const projectId = useMemo(() => {
    if (!projects.length) return null;
    if (route.projectId !== null && projects.some((p) => p.id === route.projectId)) return route.projectId;
    const remembered = readStored(projectStorageKey);
    return (projects.find((p) => p.id === remembered) ?? projects[0]).id;
  }, [projects, route.projectId, projectStorageKey]);

  const loadRuns = useCallback(async (pid: number) => {
    const attempt = ++runRequest.current;
    setRunsState({ projectId: pid, status: "loading", list: [], error: null });
    try {
      const list = await getProjectRuns(pid);
      if (attempt === runRequest.current) setRunsState({ projectId: pid, status: "ready", list, error: null });
    } catch (err) {
      if (attempt === runRequest.current) setRunsState({ projectId: pid, status: "error", list: [], error: errorText(err) });
    }
  }, []);
  useEffect(() => {
    if (projectId === null) return;
    let active = true;
    void Promise.resolve().then(() => { if (active) return loadRuns(projectId); });
    // 다른 프로젝트로 옮긴 뒤 늦게 도착한 목록은 반영하지 않는다.
    return () => { active = false; runRequest.current += 1; };
  }, [projectId, loadRuns]);

  // 아직 이 프로젝트의 목록이 아니면 이전 프로젝트의 분석을 보여 주지 않는다.
  const runsCurrent = runsState.projectId === projectId ? runsState : PENDING_RUNS;
  const runs = runsCurrent.list;
  const runsReady = projectId !== null && runsCurrent.status === "ready";
  const runsLoading = projectId !== null && runsCurrent.status === "loading";
  const runsError = runsCurrent.status === "error" ? runsCurrent.error : null;
  // 주소가 지정한 프로젝트를 열지 못했다면 함께 온 회차도 그 프로젝트의 것이므로 따르지 않는다.
  const requestedRunId = route.projectSpecified && route.projectId !== projectId ? null : route.runId;
  const runId = useMemo(() => {
    if (!runsReady) return null;
    const remembered = readStored(runStorageKey);
    return (runs.find((r) => r.id === requestedRunId) ?? runs.find((r) => r.id === remembered) ?? runs[0])?.id ?? null;
  }, [runsReady, runs, requestedRunId, runStorageKey]);

  useEffect(() => { if (projectId !== null) store(projectStorageKey, projectId); }, [projectId, projectStorageKey]);
  useEffect(() => { if (runsReady) store(runStorageKey, runId); }, [runsReady, runId, runStorageKey]);
  // 분석이 있는 화면의 주소는 작업대가 모듈까지 포함해 맞춘다. 여기서는 분석이 없는 프로젝트만 바로잡는다.
  useEffect(() => {
    if (projectId !== null && runsReady && runId === null && isWorkspacePath(window.location.pathname)) goToWorkspace({ projectId }, "replace");
  }, [projectId, runsReady, runId, location]);

  const loadApplication = useCallback(async () => {
    const attempt = ++initialLoad.current;
    try {
      // 초기 연결이 오래 지연되면 복구 동작을 제공한다. 파일 업로드 요청에는 적용하지 않는다.
      const signal = AbortSignal.timeout(15000);
      const [h, profs, projs] = await Promise.all([getHealth(signal), getProfiles(signal), getProjects(signal)]);
      if (attempt !== initialLoad.current) return;
      setHealth(h);
      setProfiles(profs);
      setProjects(projs);
      setBackendError(null);
    } catch (err) {
      if (attempt === initialLoad.current) {
        setBackendError(err instanceof DOMException && err.name === "TimeoutError" ? "서버 응답 대기 시간이 초과되었습니다." : errorText(err));
      }
    } finally {
      if (attempt === initialLoad.current) setConnecting(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => { if (active) return loadApplication(); });
    return () => { active = false; initialLoad.current += 1; };
  }, [loadApplication]);

  const project = projects.find((p) => p.id === projectId) ?? null;
  const run = runs.find((r) => r.id === runId && r.project_id === projectId) ?? null;
  const projectProfile = profiles.find((p) => p.id === project?.pathogen_profile_id);
  const workspaceVisible = Boolean(run && health && !backendError && !connecting && !runsLoading && !runsError);

  const onRunCreated = async (created: AnalysisRun) => {
    setModal(null);
    if (project) {
      // 목록을 다시 불러오는 상태를 먼저 걸어, 새 회차가 목록에 없는 동안 이전 회차 화면이 주소를 되돌리지 않게 한다.
      const reloaded = loadRuns(project.id);
      goToWorkspace({ projectId: project.id, runId: created.id });
      await reloaded;
    }
    toast.success(`분석 #${created.id} 생성`, "필요한 분석 모듈을 선택해 시작할 수 있습니다.");
  };

  return (
    // lg 이상: 화면 높이에 고정된 작업대 레이아웃 (페이지 스크롤 대신 영역별 내부 스크롤)
    <div className="relative min-h-dvh lg:h-dvh lg:overflow-hidden bg-surface-subtle text-fg flex flex-col">
      <SkipLink />
      <Navbar
        health={connecting ? null : health}
        backendError={backendError}
        connection={connection}
        projects={projects}
        project={project}
        runs={runs}
        runsLoading={runsLoading}
        runsError={Boolean(runsError)}
        run={run}
        onSelectProject={(id) => goToWorkspace({ projectId: id })}
        onSelectRun={(id) => { if (project) goToWorkspace({ projectId: project.id, runId: id }); }}
        onNewProject={() => setModal("project")}
        onNewRun={() => setModal("run")}
      />

      <main id="main" tabIndex={-1} className={`relative flex-1 min-h-0 flex flex-col w-full ${workspaceVisible ? "lg:overflow-hidden" : "px-4 py-4 md:px-6 lg:overflow-auto"}`}>
        {backendError ? (
          <Alert tone="danger" live="assertive" title="서버에 연결할 수 없습니다."
            action={<Button onClick={() => { setConnecting(true); setBackendError(null); void loadApplication(); }} icon={<RefreshCw />}>다시 연결</Button>}>
            <div className="flex items-center gap-1">
              <p className="text-fg-subtle">서버 실행 상태를 확인한 뒤 다시 연결해주세요.</p>
              <HelpTooltip label="연결 오류" content={<>
                <span className="block">다시 연결하면 프로젝트와 분석 목록을 불러옵니다. 저장된 결과는 그대로 유지됩니다.</span>
                <span className="block mt-1 break-words">오류 상세: {backendError}</span>
              </>} />
            </div>
          </Alert>
        ) : connecting || !health ? (
          <Spinner label="시스템 데이터를 불러오는 중입니다..." className="py-20" />
        ) : !project ? (
          <Card className="text-center py-12">
            <FolderPlus aria-hidden className="size-10 text-primary-50 mx-auto mb-3" />
            <h2 className="text-heading-sm font-bold text-fg-bolder">분석 프로젝트가 없습니다</h2>
            <p className="text-body-sm text-fg-subtle mt-1">항원 프로파일을 선택해 첫 프로젝트를 만드세요.</p>
            <Button size="md" className="mt-6" onClick={() => setModal("project")} icon={<FolderPlus />}>
              프로젝트 생성
            </Button>
          </Card>
        ) : runsLoading || runsError ? (
          <LoadFeedback label="분석 목록" resource={{ data: null, loading: runsLoading, error: runsError,
            // 주소가 요청한 회차는 그대로 있으므로 다시 불러오면 같은 선택으로 열린다.
            reload: () => loadRuns(project.id) }} />
        ) : !run ? (
          <Card className="text-center py-12">
            <PlayCircle aria-hidden className="size-10 text-primary-50 mx-auto mb-3" />
            <h2 className="text-heading-sm font-bold text-fg-bolder">첫 분석을 만들어주세요</h2>
            <div className="flex items-center justify-center gap-1 mt-1">
              <p className="text-body-sm text-fg-subtle">이 프로젝트에서 사용할 분석 회차를 만드세요.</p>
              <HelpTooltip label="분석 시작" content="프로젝트는 분석을 모아두는 공간이고, 분석 회차(Run)는 설정과 결과를 따로 보관하는 작업 단위입니다. 생성 후 필요한 분석 모듈을 독립적으로 선택할 수 있습니다. 생성만으로 작업이 실행되지는 않습니다." />
            </div>
            <Button size="md" className="mt-6" onClick={() => setModal("run")} icon={<PlayCircle />}>
              첫 분석 만들기
            </Button>
          </Card>
        ) : (
          <Workspace key={run.id} run={run} maxUploadMb={health.max_upload_mb} onNewRun={() => setModal("run")} />
        )}
      </main>

      {modal === "project" && (
        <CreateProjectModal
          profiles={profiles}
          onClose={() => setModal(null)}
          onCreated={(proj) => {
            setModal(null);
            setProjects((list) => [proj, ...list]);
            goToWorkspace({ projectId: proj.id });
            toast.success("프로젝트 생성", projectDisplayName(proj));
          }}
        />
      )}
      {modal === "run" && project && (
        <CreateRunModal project={project} profile={projectProfile} onClose={() => setModal(null)} onCreated={onRunCreated} />
      )}
    </div>
  );
}
