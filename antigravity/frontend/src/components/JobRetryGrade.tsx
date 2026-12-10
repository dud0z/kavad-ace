import type { JobLifecycleMetadata } from "../types";
import { formatBytes } from "../lib/format";
import { isRamLimitFailure } from "../lib/jobErrors";
import { suggestedRetryGrade } from "../lib/jobResources";
import { inputClass } from "../lib/styles";

export function JobRetryGrade({ job, value, onChange, disabled }: {
  job?: (JobLifecycleMetadata & { error_class?: string | null }) | null; value: string; onChange: (value: string) => void; disabled: boolean;
}) {
  const resources = job?.resources;
  if (!job || !resources) return null;
  const { request } = resources;
  const ramLimited = isRamLimitFailure(job);
  const suggested = suggestedRetryGrade(job);
  // 이전 등급은 첫 항목이 대신하므로 목록에서 다시 보여 주지 않는다.
  const others = resources.retry_grades.filter(grade => grade.available && grade.name !== request.ram_grade);
  return <div className="space-y-2 text-body-xs">
    <label className="block font-medium">재시도 메모리 등급<select className={`${inputClass} mt-1 w-full`} value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
      <option value="">이전과 같은 등급 · {request.ram_grade}{request.ram_bytes != null && ` (${formatBytes(request.ram_bytes)})`}</option>
      {others.map(grade => <option key={grade.name} value={grade.name}>{grade.name} ({formatBytes(grade.ram_bytes)}){grade.name === suggested ? " · 권장" : ""}</option>)}
    </select></label>
    {ramLimited && suggested && <p className="text-fg">메모리 한도 초과로 중단된 작업이어서 한 단계 큰 <strong>{suggested}</strong> 등급을 기본으로 선택했습니다. 같은 등급으로 재시도하면 다시 중단될 가능성이 큽니다.</p>}
    {ramLimited && !suggested && <p className="text-fg-warning">메모리 한도 초과로 중단되었지만 이 서버에서 선택할 수 있는 더 큰 등급이 없습니다. 입력 규모를 줄이거나 관리자에게 용량을 문의해 주세요.</p>}
    <p className="text-fg-subtle">재시도는 원본 이력을 남겨 둔 채 새 작업을 처음부터 실행합니다. 등급이 클수록 다른 작업과 함께 실행되기 어려워 대기가 길어질 수 있습니다.</p>
  </div>;
}
