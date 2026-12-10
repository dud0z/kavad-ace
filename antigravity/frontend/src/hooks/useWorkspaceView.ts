import { useContext, useEffect, useMemo, useState } from "react";
import { AuthContext } from "../context/authContext";
import { useAppLocation } from "../lib/navigation";
import { WORKSPACE_TAB_KEYS, type WorkspaceTab } from "../lib/moduleRegistry";
import { goToWorkspace, isWorkspacePath, readWorkspaceRoute, type EpitopeFilter, type WorkspaceTarget } from "../lib/workspaceRoute";
import type { AnalysisRun } from "../types";

function restoreWorkspaceTab(key: string): WorkspaceTab {
  try {
    const stored = localStorage.getItem(key);
    if (stored && WORKSPACE_TAB_KEYS.has(stored)) return stored as WorkspaceTab;
  } catch { /* 저장소가 차단돼도 기본 단계에서 작업을 계속할 수 있다. */ }
  return "step1";
}

/**
 * 회차 안에서 보고 있는 화면(모듈·하위 화면·필터·선택한 작업)을 주소와 맞춘다.
 * 주소에 모듈이 없으면 이 회차에서 마지막으로 본 모듈로 열고 주소를 완전한 형태로 바로잡는다.
 */
export function useWorkspaceView(run: AnalysisRun) {
  const auth = useContext(AuthContext);
  const location = useAppLocation();
  const route = useMemo(() => readWorkspaceRoute(new URL(location, window.location.origin)), [location]);
  const mine = route.projectId === run.project_id && route.runId === run.id;
  const storageKey = `kavad.workspaceTab:${auth?.user.id ?? "guest"}:${run.id}`;
  const [remembered] = useState(() => restoreWorkspaceTab(storageKey));
  const tab: WorkspaceTab = mine && route.tab ? route.tab : remembered;
  const sub = mine && route.tab ? route.sub : null;
  const jobId = mine ? route.jobId : null;
  // 에피토프 필터는 다른 모듈을 다녀와도 유지하고, 에피토프 화면에 있을 때만 주소에 싣는다.
  const [filter, setFilter] = useState<EpitopeFilter>(mine && route.tab === "step4" ? route.filter : "all");

  useEffect(() => {
    // 작업대를 떠나는 중(홈·관리자 화면 등)에는 주소를 되돌리지 않는다.
    if (isWorkspacePath(window.location.pathname)) goToWorkspace({ projectId: run.project_id, runId: run.id, tab, sub, filter, jobId }, "replace");
  }, [run.project_id, run.id, tab, sub, filter, jobId, location]);
  useEffect(() => {
    try { localStorage.setItem(storageKey, tab); } catch { /* 현재 선택은 저장소 없이도 주소로 유지한다. */ }
  }, [storageKey, tab]);

  const go = (change: Partial<WorkspaceTarget>, mode: "push" | "replace") =>
    goToWorkspace({ projectId: run.project_id, runId: run.id, tab, sub, filter, jobId, ...change }, mode);
  return {
    tab, sub, filter, jobId, setFilter,
    /** 방향키로 모듈을 훑을 때는 이력을 쌓지 않는다. */
    selectTab: (next: WorkspaceTab, keyboard = false) => {
      if (WORKSPACE_TAB_KEYS.has(next) && next !== tab) go({ tab: next, sub: null }, keyboard ? "replace" : "push");
    },
    selectSub: (next: string, keyboard = false) => { if (next !== sub) go({ sub: next }, keyboard ? "replace" : "push"); },
    open: (nextTab: WorkspaceTab, nextSub: string | null = null) => go({ tab: nextTab, sub: nextSub }, "push"),
    /** 작업 선택은 같은 화면 안의 상태이므로 이력을 늘리지 않는다. */
    selectJob: (next: string | null) => go({ jobId: next }, "replace"),
  };
}
