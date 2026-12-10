import { useState } from "react";
import { usePolling } from "../../hooks/usePolling";
import { formatTime } from "../../lib/format";

export function MdTimingStatus({ estimate, updatedAt, mock }: { estimate: unknown; updatedAt: string | null; mock: boolean }) {
  const [now, setNow] = useState(Date.now);
  const value = estimate && typeof estimate === "object" ? estimate as Record<string, unknown> : null;
  const finish = typeof value?.estimated_finish_at === "string" ? value.estimated_finish_at : null;
  usePolling(() => setNow(Date.now()), 1000, Boolean(finish));
  const remaining = finish ? (Date.parse(finish) - now) / 1000 : NaN;
  const recent = updatedAt ? now - Date.parse(updatedAt) < 30_000 : false;
  const valid = !mock && value?.status === "estimated" && Number.isFinite(remaining) && remaining > 0 && recent;
  const message = mock || value?.status === "mock" ? "예상 종료 시각: 샘플 데이터는 추정하지 않습니다."
    : value?.status === "postprocessing" ? "분자동역학(MD) 계산 완료 · 궤적 분석·결과 저장 중입니다."
    : value?.status === "estimated" && !valid ? "예상 종료 시각: 진행 정보 갱신 후 다시 계산합니다."
    : "예상 종료 시각: 실제 처리 속도를 측정하는 중입니다.";
  return <div className="space-y-1 text-body-xs" aria-label="MD 예상 종료 시각">
    {valid && finish ? <>
      <p>예상 종료 시각 · 분자동역학(MD) 계산: <time dateTime={finish}>{formatTime(finish)}</time> · {remaining < 60 ? "1분 이내" : `약 ${Math.ceil(remaining / 60).toLocaleString()}분 남음`}</p>
      {typeof value?.steps_per_second === "number" && <p>실측 속도: {value.steps_per_second.toLocaleString(undefined, { maximumFractionDigits: 1 })} steps/s</p>}
      <p className="text-fg-subtle">최근 처리 속도를 기준으로 갱신합니다. 구조 준비·궤적 분석·결과 저장 시간은 제외합니다.</p>
    </> : <p className="text-fg-subtle">{message}</p>}
  </div>;
}
