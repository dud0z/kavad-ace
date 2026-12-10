import { Clock } from "lucide-react";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { cn } from "../lib/cn";
import { formatDuration } from "../lib/format";
import { jobWaitReason, resourceReason, waitGuidance, waitKind, waitSeconds } from "../lib/jobResources";
import type { Job } from "../types";

/**
 * 실행 버튼을 누른 자리에서 "왜 아직 시작하지 않았는지"를 알려 준다.
 * 자원 상세는 작업 목록에서 확인하고, 여기서는 사유·경과·다음 행동만 보여 준다.
 */
export function JobWaitNotice({ job, className = "" }: { job?: Job | null; className?: string }) {
  if (!job || job.status !== "QUEUED") return null;
  const reason = jobWaitReason(job);
  const kind = waitKind(reason);
  const waited = waitSeconds(job);
  const blocked = kind === "unrunnable" || kind === "environment";
  return (
    <p className={cn("flex items-start gap-1.5 text-body-xs", blocked ? "text-fg-warning" : "text-fg-subtle", className)}>
      <Clock aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <span>
        <strong className="font-medium text-fg">{reason ? resourceReason(reason) : "시작 준비 중"}</strong>
        {waited !== null && waited >= 1 && ` · 대기 ${formatDuration(waited)}`}
        <span className="block">{waitGuidance(reason)}</span>
      </span>
    </p>
  );
}

/** 해당 종류의 대기 중 작업이 있을 때만 사유를 표시한다. */
export function ActiveJobNotice({ jobType, className }: { jobType: string; className?: string }) {
  const { jobs } = useRunWorkspace();
  return <JobWaitNotice job={jobs.find(job => job.job_type === jobType && job.status === "QUEUED")} className={className} />;
}
