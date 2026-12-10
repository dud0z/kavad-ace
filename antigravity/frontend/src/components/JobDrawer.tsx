import { useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle, RefreshCw, Terminal } from "lucide-react";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { JOB_LABEL } from "../lib/labels";
import { isActiveJobStatus } from "../lib/jobStatus";
import { isExecutionPending } from "../lib/jobExecution";
import { Badge, HelpTooltip } from "./ui";
import { JobPanel } from "./JobPanel";

/**
 * 여는 버튼과 작업 대화상자를 함께 제공하는 독립형 작업 목록.
 * 작업대는 주소와 연결된 JobPanel을 직접 배치하고, 이 컴포넌트는 작업대 밖(검토 화면·단독 배치)에서 쓴다.
 */
export function JobDrawer({ renderTrigger }: {
  renderTrigger?: (open: (jobId?: string) => void) => ReactNode;
} = {}) {
  const { jobs } = useRunWorkspace();
  const [expanded, setExpanded] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const active = jobs.filter((j) => isActiveJobStatus(j.status) || isExecutionPending(j)).length;
  const failed = jobs.filter((j) => j.status === "FAILED").length;
  const succeeded = jobs.filter((j) => j.status === "SUCCEEDED" && !isExecutionPending(j)).length;
  const running = jobs.find((j) => isActiveJobStatus(j.status) || isExecutionPending(j));

  // 세로 공간을 쓰지 않도록 툴바 버튼으로 요약하고, 목록·상세·로그는 대화상자에서 본다.
  return (
    <>
      {renderTrigger ? renderTrigger((jobId) => {
        if (jobId) setSelectedId(jobId);
        setExpanded(true);
      }) : <div className="shrink-0 flex h-10 items-center rounded-lg border border-line-dark bg-surface transition-colors hover:bg-gray-5">
        <button type="button" onClick={() => setExpanded(true)} aria-haspopup="dialog"
          className="flex h-full min-w-0 flex-1 items-center gap-1.5 rounded-l-lg pl-2.5 pr-1 text-left focus-inset">
          <Terminal aria-hidden className="size-4 shrink-0 text-primary-50" />
          <span className="text-label-sm font-bold text-fg whitespace-nowrap">작업 목록 ({jobs.length})</span>
          <span className="flex items-center gap-1">
            {active > 0 && <Badge tone="info"><RefreshCw aria-hidden className="animate-spin" />실행 {active}</Badge>}
            {failed > 0 && <Badge tone="danger"><AlertTriangle aria-hidden />실패 {failed}</Badge>}
            {!active && !failed && succeeded > 0 && <Badge tone="success"><CheckCircle aria-hidden />완료 {succeeded}</Badge>}
          </span>
        </button>
        <HelpTooltip label="작업 목록" content={
          <>
            <span className="block">{running ? `${JOB_LABEL[running.job_type] ?? running.job_type} · ${running.progress}%`
              : jobs.length ? "로그와 재시도 기록을 확인할 수 있습니다." : "실행된 작업이 없습니다."}</span>
            {failed > 0 && <span className="block mt-1">실패한 작업 {failed}건</span>}
          </>
        } />
      </div>}
      <JobPanel open={expanded} selectedId={selectedId} onSelect={setSelectedId} onClose={() => setExpanded(false)} />
    </>
  );
}
