import { getMdRuntime } from "../../api";
import { useLoader } from "../../hooks/useLoader";
import { formatTime } from "../../lib/format";
import { inputClass, labelTextClass } from "../../lib/styles";
import type { MdComputePlatform } from "../../types";
import { LoadFeedback } from "../LoadFeedback";
import { Button } from "../ui";

const PLATFORM_LABELS: Record<MdComputePlatform, string> = {
  auto: "자동 선택 (OpenMM 기본값)", CPU: "CPU", CUDA: "NVIDIA GPU · CUDA", OpenCL: "OpenCL · 장치에 따라 CPU/GPU",
  HIP: "AMD GPU · HIP", Metal: "Apple GPU · Metal",
};

export function MdRuntimeControls({ runId, value, onChange, disabled, mock }: {
  runId: number; value: MdComputePlatform; onChange: (value: MdComputePlatform) => void; disabled: boolean; mock: boolean;
}) {
  const runtime = useLoader(() => getMdRuntime(runId), [runId], { keepPreviousData: false });
  return <section aria-label="MD 실행 환경" className="space-y-2 rounded-md border border-line p-3">
    <label className={`${labelTextClass} block`}>계산 장치
      <select className={`${inputClass} mt-1 w-full`} value={value} disabled={disabled || mock}
        onChange={event => onChange(event.target.value as MdComputePlatform)}>
        {Object.entries(PLATFORM_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </label>
    <p className="text-body-xs text-fg-subtle">{mock ? "현재 샘플 데이터 모드: CPU·GPU로 물리 계산을 수행하지 않습니다." : "지정한 플랫폼을 사용할 수 없으면 실패합니다. 자동 선택의 실제 플랫폼은 실행 시작 후 표시합니다."}</p>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-body-xs">실제 계산 워커의 설치 상태</span>
      <Button type="button" variant="tertiary" size="xs" busy={runtime.loading} onClick={() => void runtime.reload()}>실행 환경 다시 확인</Button>
    </div>
    <LoadFeedback resource={runtime} label="MD 실행 환경" />
    {runtime.data && <div className="space-y-1 text-body-xs">
      {runtime.data.error && <p role="status" className="text-fg-warning">{runtime.data.error}</p>}
      {runtime.data.workers.map((worker, index) => <div key={worker.worker}>
        <p>워커 {index + 1}{worker.adapter_mode === "mock" ? " · 샘플 환경" : ""} · 감지된 플랫폼: {worker.platforms.join(", ") || "없음"}</p>
        <p className="text-fg-subtle">{Object.entries(worker.libraries).map(([name, version]) => `${name}: ${version ?? "미설치"}`).join(" · ")}</p>
        {worker.error && <p className="text-fg-warning">{worker.error}</p>}
      </div>)}
      <p className="text-fg-subtle">{runtime.data.note}</p>
      <p className="text-fg-subtle">확인 시각: {formatTime(runtime.data.checked_at)}</p>
    </div>}
  </section>;
}
