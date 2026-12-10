import type { JobLifecycleMetadata } from "../types";
import { formatBytes, secondsBetween } from "./format";
import { isRamLimitFailure } from "./jobErrors";

export const resourceQueueReasons: Record<string, string> = {
  ADMIN_HOLD: "관리자 일시 중지로 대기", WAITING_RAM: "메모리 확보 대기", WAITING_EXECUTION_SLOT: "실행 슬롯 대기",
  WAITING_GPU_SLOT: "GPU 사용 대기", WAITING_FIFO: "먼저 등록된 작업 대기", NO_WORKER_AVAILABLE: "작업 서버 확인 대기",
  WORKER_CONFIGURATION_MISMATCH: "작업 서버 설정 확인 필요", LEGACY_EXECUTION_UNACCOUNTED: "이전 실행의 자원 확인 필요",
  UNSCHEDULABLE: "현재 용량으로 배정 불가", BROKER_UNAVAILABLE: "작업 큐 연결 대기", UNKNOWN: "대기 사유 미확인",
};

export function resourceReason(reason: string | null): string {
  return reason ? resourceQueueReasons[reason] ?? "대기 사유 미확인" : "대기 사유 없음";
}

export function observedBytes(value: number | null | undefined): string {
  return value == null ? "미확인" : formatBytes(value);
}

/**
 * 메모리 한도 초과로 끝난 작업은 한 단계 큰 등급을 재시도 기본값으로 제안한다.
 * 그 밖의 실패는 등급을 바꿀 근거가 없으므로 이전 등급("")을 유지한다.
 */
export function suggestedRetryGrade(job: JobLifecycleMetadata & { error_class?: string | null }): string {
  const resources = job.resources;
  if (!resources || !isRamLimitFailure(job)) return "";
  const current = resources.request.ram_bytes ?? 0;
  return resources.retry_grades.filter(grade => grade.available && grade.ram_bytes > current)
    .sort((a, b) => a.ram_bytes - b.ram_bytes)[0]?.name ?? "";
}

/** 사용자가 기다리면 풀리는 대기인지, 관리자 조치가 필요한 대기인지 구분한다. */
export type WaitKind = "resource" | "paused" | "environment" | "unrunnable" | "starting";

const WAIT_KINDS: Record<string, WaitKind> = {
  WAITING_RAM: "resource", WAITING_EXECUTION_SLOT: "resource", WAITING_GPU_SLOT: "resource", WAITING_FIFO: "resource",
  ADMIN_HOLD: "paused", UNSCHEDULABLE: "unrunnable",
};

export function waitKind(reason: string | null | undefined): WaitKind {
  return reason ? WAIT_KINDS[reason] ?? "environment" : "starting";
}

const WAIT_GUIDANCE: Record<WaitKind, string> = {
  resource: "앞선 작업이 끝나 자원이 확보되면 자동으로 시작합니다. 대기 중에는 취소할 수 있습니다.",
  paused: "관리자가 새 작업 시작을 일시 중지했습니다. 재개되면 자동으로 시작합니다. 대기 중에는 취소할 수 있습니다.",
  environment: "서버 실행 환경을 확인하고 있습니다. 확인되면 자동으로 시작하며, 오래 계속되면 관리자에게 작업 ID를 알려 주세요.",
  unrunnable: "현재 서버 용량으로는 이 작업을 실행할 수 없습니다. 작업을 취소하고 관리자에게 문의해 주세요.",
  starting: "자원 배정을 마쳤습니다. 곧 시작합니다.",
};

export function waitGuidance(reason: string | null | undefined): string {
  return WAIT_GUIDANCE[waitKind(reason)];
}

/** 대기 중인 작업의 사유. 큐 전달 지연은 자원 사유보다 먼저 안내한다. */
export function jobWaitReason(job: JobLifecycleMetadata): string | null {
  if (job.delivery?.state === "RETRY_WAIT") return "BROKER_UNAVAILABLE";
  return job.resources?.queue.reason ?? null;
}

/** 현재 사유로 기다린 시간(초). 서버가 확인한 시각을 기준으로 하며 알 수 없으면 null이다. */
export function waitSeconds(job: JobLifecycleMetadata & { queued_at?: string | null }): number | null {
  const queue = job.resources?.queue;
  return secondsBetween(queue?.reason_since ?? job.queued_at, queue?.checked_at ?? Date.now());
}
