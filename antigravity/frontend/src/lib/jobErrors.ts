/** 실행 계층이 남긴 오류 코드를 읽을 수 있는 제목과 다음 행동으로 옮긴다. 모르는 코드는 추정하지 않는다. */
export interface JobErrorGuide { title: string; action: string }

const GUIDES: Record<string, JobErrorGuide> = {
  RESOURCE_LIMIT_RAM: {
    title: "메모리 한도 초과로 중단",
    action: "더 큰 메모리 등급을 선택해 재시도하세요. 더 큰 등급이 없으면 입력 규모를 줄이거나 관리자에게 문의해 주세요.",
  },
  RESOURCE_LIMIT_TIME: {
    title: "실행 시간 한도 초과로 중단",
    action: "같은 조건으로 재시도하면 다시 중단될 수 있습니다. 입력 규모나 계산 길이를 줄이거나 관리자에게 시간 한도를 문의해 주세요.",
  },
  WORKER_LOST: {
    title: "작업 서버가 멈춰 실행이 끝남",
    action: "입력 문제가 아닙니다. 재시도하면 처음부터 다시 실행합니다.",
  },
  CONTROL_UNAVAILABLE: {
    title: "작업 제어 연결이 끊겨 중단",
    action: "일시적인 서버 문제일 수 있습니다. 잠시 뒤 재시도하고, 반복되면 관리자에게 작업 ID를 알려 주세요.",
  },
  START_FAILED: {
    title: "작업을 시작하지 못함",
    action: "재시도해 보고, 반복되면 관리자에게 작업 ID를 알려 주세요.",
  },
  RUNTIME_UNSUPPORTED: {
    title: "이 서버에서는 실행할 수 없음",
    action: "재시도로 해결되지 않습니다. 관리자에게 실행 환경을 문의해 주세요.",
  },
  EXECUTION_CHECK_REQUIRED: {
    title: "실행 상태를 확인하지 못해 중단",
    action: "관리자가 종료를 확인한 뒤에 재시도할 수 있습니다. 관리자에게 작업 ID를 알려 주세요.",
  },
  PROCESS_EXIT: {
    title: "결과를 저장하기 전에 실행이 끝남",
    action: "실행 로그에서 원인을 확인한 뒤 재시도하세요.",
  },
};

export function jobErrorGuide(code: string | null | undefined): JobErrorGuide | null {
  return code ? GUIDES[code] ?? null : null;
}

/** 목록·알림처럼 한 줄만 쓸 수 있는 자리의 실패 제목. */
export function jobErrorTitle(code: string | null | undefined): string {
  return jobErrorGuide(code)?.title ?? (code ? `오류 코드 ${code}` : "작업 실패");
}

export function isRamLimitFailure(job: { error_class?: string | null; execution?: { stop_reason: string | null } | null }): boolean {
  return job.error_class === "RESOURCE_LIMIT_RAM" || job.execution?.stop_reason === "RESOURCE_LIMIT_RAM";
}
