import type { JobLifecycleMetadata } from "../types";
import { resourceReason } from "./jobResources";

/** 결과 저장과 실제 프로세스 종료는 별개다. 새 메타데이터가 없는 과거 작업은 기존 상태를 따른다. */
export function isExecutionPending(job: JobLifecycleMetadata): boolean {
  return Boolean(job.execution && (job.execution.state !== "EXITED" || !job.execution.termination_confirmed));
}

export function jobExecutionLabel(job: JobLifecycleMetadata): string | null {
  if (job.execution?.state === "UNVERIFIED") return "종료 미확인";
  if (job.result_committed && isExecutionPending(job)) return "정리 확인 중";
  if (job.execution?.state === "STOPPING") return "중단 확인 중";
  if (job.delivery?.state === "RETRY_WAIT") return "전달 재시도 대기";
  if (job.resources?.queue.reason && ["WAITING", "UNRUNNABLE"].includes(job.resources.reservation.state)) return resourceReason(job.resources.queue.reason);
  return null;
}
