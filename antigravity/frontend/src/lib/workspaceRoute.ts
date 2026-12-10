import { navigate, replaceLocation } from "./navigation";
import { WORKSPACE_TAB_KEYS, type WorkspaceTab } from "./moduleRegistry";

/**
 * 작업대의 위치는 주소가 기준이다.
 *   /projects/{프로젝트}/runs/{회차}/{모듈}[/{하위 화면}][?filter=…][&job=…]
 * 뒤로 가기·새 탭·링크 공유가 같은 화면을 다시 연다. 이전 형식(/work?project=&run=&tab=)도 계속 읽는다.
 */
export type EpitopeFilter = "all" | "bcell" | "tcell" | "both" | "surface";
const FILTERS: ReadonlySet<string> = new Set(["all", "bcell", "tcell", "both", "surface"]);
const ID = /^[1-9]\d*$/;
const SUB = /^[a-z0-9-]{1,32}$/;
const JOB = /^[A-Za-z0-9_-]{1,50}$/;
/** 경로로 옮겨 간 이전 형식의 선택 쿼리. 주소를 다시 쓸 때 정리한다. */
const LEGACY = ["project", "run", "tab", "md"];

export interface WorkspaceRoute {
  /** 주소가 프로젝트를 지정했는지. 지정했지만 잘못된 값이면 함께 온 회차도 따르지 않는다. */
  projectSpecified: boolean;
  projectId: number | null;
  runId: number | null;
  tab: WorkspaceTab | null;
  /** 모듈 안의 하위 화면. 유효한 값인지는 각 모듈이 판단한다. */
  sub: string | null;
  filter: EpitopeFilter;
  jobId: string | null;
}

export interface WorkspaceTarget {
  projectId: number;
  runId?: number | null;
  tab?: WorkspaceTab | null;
  sub?: string | null;
  filter?: EpitopeFilter;
  jobId?: string | null;
}

const toId = (raw: string | null | undefined) => raw && ID.test(raw) && Number.isSafeInteger(Number(raw)) ? Number(raw) : null;

export function isWorkspacePath(pathname: string): boolean {
  return pathname === "/work" || pathname === "/workspace" || pathname === "/projects" || pathname.startsWith("/projects/");
}

export function readWorkspaceRoute(url: URL): WorkspaceRoute {
  const single = (name: string) => url.searchParams.getAll(name).length === 1 ? url.searchParams.get(name) : null;
  const job = single("job");
  const jobId = job && JOB.test(job) ? job : null;
  const filterOf = (tab: WorkspaceTab | null): EpitopeFilter => {
    const filter = single("filter");
    return tab === "step4" && filter && FILTERS.has(filter) ? filter as EpitopeFilter : "all";
  };
  const segments = url.pathname.split("/").filter(Boolean);
  if (segments[0] === "projects" && segments.length > 1) {
    const projectId = toId(segments[1]);
    const runId = projectId !== null && segments[2] === "runs" ? toId(segments[3]) : null;
    const tab = runId !== null && segments[4] && WORKSPACE_TAB_KEYS.has(segments[4]) ? segments[4] as WorkspaceTab : null;
    const sub = tab && segments.length === 6 && SUB.test(segments[5]) ? segments[5] : null;
    return { projectSpecified: true, projectId, runId, tab, sub, filter: filterOf(tab), jobId: runId !== null ? jobId : null };
  }
  const projectId = toId(single("project"));
  const runId = toId(single("run"));
  const rawTab = single("tab");
  const tab = projectId !== null && runId !== null && rawTab && WORKSPACE_TAB_KEYS.has(rawTab)
    ? (rawTab === "step3" && single("md") === "1" ? "md" : rawTab as WorkspaceTab) : null;
  return { projectSpecified: url.searchParams.has("project"), projectId, runId, tab, sub: null, filter: filterOf(tab), jobId: runId !== null ? jobId : null };
}

/** `from`을 주면 작업대 소유가 아닌 쿼리와 해시를 그대로 가져간다. */
export function workspaceHref(target: WorkspaceTarget, from?: URL): string {
  const query = new URLSearchParams(from?.search ?? "");
  for (const key of LEGACY) query.delete(key);
  // 작업대가 소유한 쿼리만 바꾼다. 이미 있는 값은 제자리에서 고쳐 올바른 주소를 다시 쓰지 않는다.
  const own = (key: string, value: string | null) => { if (value) query.set(key, value); else query.delete(key); };
  let path = `/projects/${target.projectId}`;
  let filter: string | null = null, job: string | null = null;
  if (target.runId != null) {
    path += `/runs/${target.runId}`;
    if (target.tab) {
      path += `/${target.tab}`;
      if (target.sub && SUB.test(target.sub)) path += `/${target.sub}`;
      if (target.tab === "step4" && target.filter && target.filter !== "all") filter = target.filter;
    }
    if (target.jobId && JOB.test(target.jobId)) job = target.jobId;
  }
  own("filter", filter);
  own("job", job);
  const search = query.toString();
  return `${path}${search ? `?${search}` : ""}${from?.hash ?? ""}`;
}

/** 결과 화면으로 가는 링크. 다른 페이지(홈·결과 대시보드)에서 사용한다. */
export function workspaceResultHref(projectId: number, runId: number, tab: WorkspaceTab, filter: EpitopeFilter = "all") {
  return workspaceHref({ projectId, runId, tab, filter });
}

/**
 * 작업대 안에서 이동한다. push는 뒤로 가기로 돌아올 수 있는 새 화면, replace는 같은 화면의 주소 보정이다.
 * 이미 같은 주소면 아무것도 하지 않아 이력이 중복되거나 보정이 반복되지 않는다.
 */
export function goToWorkspace(target: WorkspaceTarget, mode: "push" | "replace" = "push") {
  const current = new URL(window.location.href);
  // 새 화면으로 옮길 때는 이전 화면의 위치 표시(해시)를 가져가지 않는다.
  const from = mode === "replace" ? current : new URL(`${current.pathname}${current.search}`, current.origin);
  const href = workspaceHref(target, from);
  if (href === `${current.pathname}${current.search}${current.hash}`) return;
  if (mode === "replace") replaceLocation(href);
  else navigate(href);
}
