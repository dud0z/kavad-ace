import type { JobLifecycleMetadata } from "../types";
import { formatBytes, formatKoreanTime } from "../lib/format";
import { isExecutionPending } from "../lib/jobExecution";
import { Alert } from "./ui";
import { JobResourceFeedback, type JobAudience } from "./JobResourceFeedback";

type FeedbackJob = JobLifecycleMetadata & { id?: string; queued_at?: string | null };

/** 종료 미확인은 사용자가 풀 수 없는 상태다. 누가 무엇을 해야 하는지를 보는 사람에 맞춰 안내한다. */
function UnverifiedNotice({ job, audience }: { job: FeedbackJob; audience: JobAudience }) {
  const jobId = job.id ?? "<작업 ID>";
  if (audience === "user") return <Alert tone="warning" title="실행 프로세스 종료 미확인" compact>
    작업 프로세스가 실제로 끝났는지 서버가 확인하지 못했습니다. 확인될 때까지 재시도와 입력 삭제를 막고 자원을 계속 잡아 둡니다.
    <span className="mt-1 block">직접 해결할 수 없는 상태입니다. 관리자에게 작업 ID{job.id && <> <strong className="break-all font-mono">{job.id}</strong></>}를 알려 주세요.</span>
  </Alert>;
  return <Alert tone="warning" title="실행 프로세스 종료 미확인" compact className="items-start">
    작업 프로세스가 실제로 끝났는지 확인하지 못해 재시도·입력 삭제를 막고 자원 예약을 유지하고 있습니다. 자동으로 풀리지 않습니다.
    <ol className="mt-2 list-decimal space-y-1 pl-5">
      <li>워커가 그동안 재시작되지 않았다면 아래 ‘종료 상태 재확인’을 요청합니다. 재시작된 뒤에는 이 요청으로 확인할 수 없습니다.</li>
      <li>해소되지 않으면 시스템 상태에서 새 작업 배정을 일시 중지하고(GPU 작업이면 해당 장치도 새 배정에서 제외) 워커를 중지합니다.</li>
      <li>워커 호스트(Linux)에서 먼저 점검만 실행합니다.
        <code className="mt-1 block break-all rounded-sm bg-surface px-2 py-1 font-mono">sudo python3 scripts/reconcile_stopped_worker.py --project &lt;Compose 프로젝트&gt; --job-id {jobId}</code>
      </li>
      <li>출력이 DRY_RUN이면 같은 명령 끝에 <code className="font-mono">--apply</code>를 붙여 반영한 뒤 워커를 다시 시작하고 배정을 허용합니다.</li>
    </ol>
    <span className="mt-2 block">옛 워커 컨테이너를 삭제하거나 다시 만들기 전에 이 절차를 마쳐야 합니다. Windows·Docker Desktop 호스트에서는 점검 도구가 동작하지 않습니다.</span>
  </Alert>;
}

function terminationText(execution: NonNullable<JobLifecycleMetadata["execution"]>): string {
  if (execution.state === "EXITED" && execution.termination_confirmed) return formatKoreanTime(execution.ended_at);
  if (execution.state === "UNVERIFIED") return "확인하지 못함";
  if (execution.state === "STOPPING") return "중단 확인 중";
  return "아직 실행 중";
}

export function JobExecutionFeedback({ job, audience = "user" }: { job: FeedbackJob; audience?: JobAudience }) {
  const execution = job.execution;
  const pending = isExecutionPending(job);
  const unverified = execution?.state === "UNVERIFIED";
  const deliveryWaiting = job.delivery?.state === "RETRY_WAIT";
  const stopping = execution?.state === "STOPPING" ? execution.stop_reason : null;
  return <>
    {job.result_committed && pending && <Alert tone="info" title="결과 저장 완료 · 실행 프로세스 정리 확인 중" compact>
      결과는 이미 저장되었습니다. 실행 프로세스가 완전히 끝난 것을 확인할 때까지 자원을 유지하며, 저장된 결과는 취소로 되돌릴 수 없습니다.
    </Alert>}
    {unverified && <UnverifiedNotice job={job} audience={audience} />}
    {stopping === "RESOURCE_LIMIT_RAM" && <Alert tone="warning" title="메모리 한도 초과 · 중단 확인 중" compact>
      사용 메모리가 이 작업에 배정된 양을 넘어 중단을 요청했습니다. 실제 종료를 확인하고 있으며, 확인되면 더 큰 메모리 등급으로 재시도할 수 있습니다.
    </Alert>}
    {stopping === "RESOURCE_LIMIT_TIME" && <Alert tone="warning" title="실행 시간 한도 초과 · 중단 확인 중" compact>
      실행 시간이 서버에 설정된 한도를 넘어 중단을 요청했습니다. 실제 종료를 확인하고 있습니다.
    </Alert>}
    {deliveryWaiting && <Alert tone="warning" title="작업 큐 전달 지연 · 자동 재전달 대기" compact>
      {job.delivery?.error_code === "QUEUE_UNAVAILABLE" ? "작업 큐 연결을 확인할 수 없습니다. " : "작업 큐 전달을 확인하지 못했습니다. "}
      자동으로 다시 전달하며 대기 중인 작업은 취소할 수 있습니다.
      <span className="mt-1 block">전달 시도 {job.delivery?.attempts ?? 0}회{job.delivery?.next_attempt_at ? ` · 다음 시도 ${formatKoreanTime(job.delivery.next_attempt_at)}` : ""}</span>
    </Alert>}
    <JobResourceFeedback job={job} audience={audience} />
    {execution && <details className="rounded-lg border border-line px-3 py-2 text-body-xs">
      <summary className="w-fit cursor-pointer rounded-sm font-medium">실행 상세</summary>
      <dl className="mt-3 grid gap-2 sm:grid-cols-2">
        <div><dt className="text-fg-muted">메모리 한도</dt><dd>{execution.ram_limit_bytes == null ? "기록 없음" : formatBytes(execution.ram_limit_bytes)}</dd></div>
        {/* 자원 정보가 있으면 최대 사용 메모리를 위 표에서 이미 보여 준다. */}
        {!job.resources && <div><dt className="text-fg-muted">최대 사용 메모리</dt><dd>{execution.observed_peak_rss_bytes == null ? "측정값 없음" : formatBytes(execution.observed_peak_rss_bytes)}</dd></div>}
        <div><dt className="text-fg-muted">마지막 생존 확인</dt><dd>{execution.heartbeat_at ? formatKoreanTime(execution.heartbeat_at) : "기록 없음"}</dd></div>
        <div><dt className="text-fg-muted">종료 확인</dt><dd>{terminationText(execution)}</dd></div>
      </dl>
      <p className="mt-2 text-fg-subtle">메모리 사용량을 주기적으로 측정해 한도를 넘으면 작업을 중단합니다. 운영체제가 강제하는 메모리 상한이 아니므로 순간적인 초과는 놓칠 수 있습니다.</p>
    </details>}
  </>;
}
