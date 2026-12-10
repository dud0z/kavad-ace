import type { JobStatus } from "../types";

const ACTIVE_JOB_STATUSES: readonly JobStatus[] = ["QUEUED", "RUNNING", "CANCEL_REQUESTED"];

/** 취소 요청 뒤에도 실제 종료가 확인될 때까지 작업은 활성 상태다. */
export function isActiveJobStatus(status: string | null | undefined): boolean {
  return ACTIVE_JOB_STATUSES.some(active => active === status);
}

export function countActiveJobs(counts: Partial<Record<JobStatus, number>> | null | undefined): number {
  return ACTIVE_JOB_STATUSES.reduce((total, status) => total + (counts?.[status] ?? 0), 0);
}
