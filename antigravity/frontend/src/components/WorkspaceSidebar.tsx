import { useState, type ReactNode } from "react";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { WORKSPACE_MODULES, type WorkspaceTab } from "../lib/moduleRegistry";
import { countActiveJobs } from "../lib/jobStatus";
import { JOB_PANEL_ID } from "./JobPanel";
import { ModuleContextBar } from "./ModuleContextBar";
import { ModuleSearchDialog } from "./ModuleSearchDialog";
import { PipelineStepper } from "./PipelineStepper";
import { Modal } from "./ui";

interface Props {
  current: WorkspaceTab;
  onSelect: (tab: WorkspaceTab, keyboard?: boolean) => void;
  renderStatus: (openJobs: (jobId?: string) => void) => ReactNode;
  /** 작업 패널의 현재 상태. 고정 패널이면 버튼이 열고 닫는 토글로 동작한다. */
  jobs: { open: boolean; docked: boolean; show: (jobId?: string) => void; hide: () => void };
}

/** 왼쪽 끝의 96px 텍스트 메뉴. 검색·상세 현황은 본문 위의 대화상자로 표시한다. */
export function WorkspaceSidebar({ current, onSelect, renderStatus, jobs }: Props) {
  const { summary } = useRunWorkspace();
  const [dialog, setDialog] = useState<"modules" | "status" | null>(null);
  const module = WORKSPACE_MODULES.find(item => item.key === current)!;
  const activeJobs = countActiveJobs(summary?.jobs);
  const failedJobs = summary?.jobs.FAILED ?? 0;
  const jobsLabel = `작업 목록 · 진행·대기 ${activeJobs}건 · 실패 ${failedJobs}건`;
  const textButton = "flex min-h-11 items-center justify-center rounded-md px-2 py-2 text-label-sm font-medium text-fg-subtle hover:bg-gray-5 hover:text-fg focus-inset";
  const openModules = <button type="button" aria-haspopup="dialog" aria-expanded={dialog === "modules"}
    onClick={() => setDialog("modules")} className={`${textButton} text-fg-primary`}>전체 모듈</button>;
  // 고정 패널은 본문 옆에서 열고 닫는 영역이고, 그 밖의 화면에서는 대화상자로 열린다.
  const jobsControl = jobs.docked
    ? { "aria-expanded": jobs.open, "aria-controls": JOB_PANEL_ID } as const
    : { "aria-haspopup": "dialog" } as const;
  const toggleJobs = () => jobs.docked && jobs.open ? jobs.hide() : jobs.show();
  const jobsPinned = jobs.docked && jobs.open;

  return <>
    <div className="flex items-center gap-2 border-b border-line bg-surface px-3 py-1 lg:hidden">
      {openModules}
      <span className="min-w-0 flex-1 text-label-sm font-bold">{module.shortTitle}</span>
      <button type="button" aria-label={jobsLabel} {...jobsControl} onClick={toggleJobs} className={textButton}>작업 목록</button>
      <button type="button" aria-haspopup="dialog" onClick={() => setDialog("status")} className={textButton}>분석 현황</button>
    </div>
    <aside id="workspace-sidebar" aria-label="분석 사이드패널"
      className="hidden w-24 min-w-0 shrink-0 flex-col border-r border-line bg-surface lg:flex lg:h-full lg:overflow-y-auto">
      <div className="p-1 py-2"><PipelineStepper current={current} onSelect={onSelect} compact /></div>
      <div className="mt-auto flex shrink-0 flex-col gap-1 border-t border-line px-1 py-2">
        <button type="button" aria-label={jobsLabel} title={jobsPinned ? `${jobsLabel} · 패널 닫기` : jobsLabel} {...jobsControl} onClick={toggleJobs}
          className={`${textButton} flex-col gap-1 ${jobsPinned ? "bg-secondary-5 font-bold text-secondary-70" : ""}`}>
          <span>작업 목록</span>
          {(activeJobs > 0 || failedJobs > 0) && <span className={`text-label-xs ${failedJobs ? "text-fg-danger" : "text-fg-info"}`}>{failedJobs ? `실패 ${failedJobs}` : `진행·대기 ${activeJobs}`}</span>}
        </button>
        <button type="button" aria-haspopup="dialog" onClick={() => setDialog("status")} className={textButton}>분석 현황</button>
        {summary?.adapter_mode === "mock" && <span role="note" title="샘플 데이터 모드 · 연구 결과 사용 금지" className="mx-auto rounded-sm bg-warning-5 px-2 py-0.5 text-label-xs text-fg-warning">샘플 데이터<span className="sr-only"> 모드 · 연구 결과 사용 금지</span></span>}
      </div>
    </aside>
    {dialog === "modules" && <ModuleSearchDialog current={current} onSelect={next => onSelect(next)} onClose={() => setDialog(null)} />}
    {dialog === "status" && <Modal title="분석 현황 · 사용 안내" onClose={() => setDialog(null)}>
      <div className="space-y-3">
        {renderStatus(jobId => { setDialog(null); jobs.show(jobId); })}
        <ModuleContextBar current={current} onSelect={next => { setDialog(null); onSelect(next); }} />
      </div>
    </Modal>}
  </>;
}
