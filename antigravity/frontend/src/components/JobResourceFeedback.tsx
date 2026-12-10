import type { JobLifecycleMetadata, JobResources } from "../types";
import { formatBytes, formatDuration, formatKoreanTime } from "../lib/format";
import { resourceReason, waitGuidance, waitKind, waitSeconds } from "../lib/jobResources";
import { Alert, Badge } from "./ui";

export type JobAudience = "user" | "admin";
type ReservationState = JobResources["reservation"]["state"];

// 반환은 성공·실패와 무관한 사실이므로 실패한 작업에서도 어색하지 않게 중립색으로 둔다.
const STATES = {
  WAITING: { label: "배정 대기", tone: "warning" },
  HELD: { label: "자원 사용 중", tone: "info" },
  RELEASED: { label: "자원 반환됨", tone: "gray" },
  UNRUNNABLE: { label: "배정 불가", tone: "danger" },
} as const;

/** 값이 없는 이유를 상태로 구분한다. 아직 배정 전인 것과 측정하지 못한 것은 다르다. */
function beforeAllocation(state: ReservationState): string | null {
  return state === "WAITING" ? "배정 전" : state === "UNRUNNABLE" ? "배정 불가" : null;
}

function measured(state: ReservationState, observation: JobResources["observation"], value: number | null): string {
  if (observation.state === "UNSUPPORTED") return "이 서버에서는 측정하지 않음";
  if (observation.state === "KNOWN" && value != null) return formatBytes(value);
  return beforeAllocation(state) ? "실행 전" : "측정값 없음";
}

const ADMIN_WAIT: Record<string, string> = {
  NO_WORKER_AVAILABLE: "작업 서버(워커)의 최근 상태 보고가 없습니다. 시스템 상태에서 워커 응답을 확인하세요.",
  WORKER_CONFIGURATION_MISMATCH: "배정 용량이 워커 컨테이너의 메모리 상한이나 동시 실행 수보다 큽니다. 시스템 상태의 자원 배정 정책을 조정하세요.",
  LEGACY_EXECUTION_UNACCOUNTED: "자원 장부에 없는 이전 실행이 남아 있습니다. 해당 실행의 종료를 확인해야 새 작업을 배정합니다.",
  UNSCHEDULABLE: "요청 메모리가 전체 배정 용량보다 큽니다. 배정 용량을 늘리거나 작업을 취소해야 합니다.",
  ADMIN_HOLD: "새 작업 배정이 일시 중지된 상태입니다. 시스템 상태에서 배정을 다시 허용하면 시작합니다.",
};

export function JobResourceFeedback({ job, audience = "user" }: { job: JobLifecycleMetadata & { queued_at?: string | null }; audience?: JobAudience }) {
  const data = job.resources;
  if (!data) return null;
  const { request, reservation, observation, queue } = data;
  const state = reservation.state;
  const pending = beforeAllocation(state);
  // 큐 전달 지연은 실행 안내에서 따로 알리므로 같은 사유를 두 번 보여 주지 않는다.
  const waiting = Boolean(queue.reason) && state !== "RELEASED" && job.delivery?.state !== "RETRY_WAIT";
  const kind = waitKind(queue.reason);
  const waited = waitSeconds(job);
  const gpuName = reservation.gpu_device_alias ?? reservation.gpu_uuid;
  const gpu = !request.gpu_required ? "사용 안 함"
    : pending ?? (state === "RELEASED" ? (gpuName ? `${gpuName} · 반환됨` : "반환됨") : gpuName ?? "미확인");
  const times = [
    reservation.reserved_at && `배정 ${formatKoreanTime(reservation.reserved_at)}`,
    reservation.released_at && `반환 ${formatKoreanTime(reservation.released_at)}`,
    observation.observed_at && `마지막 측정 ${formatKoreanTime(observation.observed_at)}`,
  ].filter(Boolean);
  return <section aria-label="작업 자원" className="@container space-y-3 rounded-lg border border-line p-3 text-body-xs">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h4 className="font-bold text-body-sm">작업 자원</h4>
      <Badge tone={STATES[state].tone}>{STATES[state].label}</Badge>
    </div>
    {waiting && <Alert tone={kind === "resource" || kind === "paused" ? "info" : "warning"} compact title={resourceReason(queue.reason)}>
      {(audience === "admin" && queue.reason && ADMIN_WAIT[queue.reason]) || waitGuidance(queue.reason)}
      {waited !== null && waited >= 1 && <span className="mt-1 block">이 사유로 {formatDuration(waited)}째 대기 중</span>}
    </Alert>}
    {job.execution?.state === "UNVERIFIED" && state === "HELD" && <p className="font-medium text-fg-warning">종료가 확인될 때까지 이 작업의 메모리{request.gpu_required ? "·GPU" : ""}를 계속 잡아 둡니다.</p>}
    {/* 화면 폭이 아니라 놓인 자리의 폭에 맞춘다. 좁은 작업 패널에서도 이름표가 겹치지 않는다. */}
    <dl className="grid grid-cols-1 gap-3 @xs:grid-cols-2 @lg:grid-cols-3">
      <div><dt className="text-fg-subtle">요청 메모리{request.ram_grade ? ` · ${request.ram_grade} 등급` : ""}</dt><dd className="mt-1 font-medium">{request.ram_bytes == null ? "미확인" : formatBytes(request.ram_bytes)}</dd></div>
      <div><dt className="text-fg-subtle">배정 메모리</dt><dd className="mt-1 font-medium">{pending ?? (state === "RELEASED" ? "반환됨" : reservation.ram_bytes == null ? "미확인" : formatBytes(reservation.ram_bytes))}</dd></div>
      {state === "HELD" && <div><dt className="text-fg-subtle">현재 사용 메모리</dt><dd className="mt-1 font-medium">{measured(state, observation, observation.rss_bytes)}</dd></div>}
      <div><dt className="text-fg-subtle">최대 사용 메모리</dt><dd className="mt-1">{measured(state, observation, observation.peak_rss_bytes)}</dd></div>
      <div><dt className="text-fg-subtle">GPU</dt><dd className="mt-1 break-all">{gpu}{audience === "admin" && reservation.gpu_device_alias && reservation.gpu_uuid && <span className="block font-mono text-fg-muted">{reservation.gpu_uuid}</span>}</dd></div>
      {request.resolved_platform && <div><dt className="text-fg-subtle">실행 플랫폼</dt><dd className="mt-1">{request.resolved_platform}</dd></div>}
    </dl>
    <p className="text-fg-subtle">배정 메모리는 이 작업 몫으로 잡아 둔 양입니다. 사용 메모리가 배정량을 넘으면 작업을 중단하며, 더 큰 등급으로 재시도할 수 있습니다.</p>
    {audience === "admin" && <p className="text-fg-subtle">사용 메모리는 실행 프로세스의 RSS를 주기적으로 측정한 값입니다. 워커 컨테이너의 강제 메모리 상한은 시스템 상태에서 확인하며, GPU는 장치당 한 작업만 사용합니다.</p>}
    {times.length > 0 && <p className="text-fg-muted">{times.join(" · ")}</p>}
  </section>;
}
