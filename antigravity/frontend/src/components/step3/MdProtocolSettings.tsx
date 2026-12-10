import type { MdProtocol, MdProtocolInfo } from "../../types";
import type { MdProtocolInputs } from "../../lib/md-protocol";
import { inputClass, labelTextClass } from "../../lib/styles";
import { Button } from "../ui";

export function MdProtocolSettings({ info, inputs, onChange, disabled }: {
  info: MdProtocolInfo; inputs: MdProtocolInputs; onChange: (values: MdProtocolInputs) => void; disabled: boolean;
}) {
  return <details className="rounded-lg border border-line p-3">
    <summary className="cursor-pointer rounded-sm text-label-sm font-semibold focus-inset">고급 프로토콜 설정 (접기/펼치기)</summary>
    <div className="mt-3 space-y-4">
      {[...new Set(Object.values(info.fields).map(field => field.group))].map(group => <fieldset key={group} disabled={disabled}>
        <legend className="mb-2 text-label-sm font-semibold">{group}</legend>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(Object.keys(info.fields) as (keyof MdProtocol)[]).filter(key => info.fields[key].group === group).map(key => {
            const spec = info.fields[key];
            return <label key={key} className={`${labelTextClass} block`}>{spec.label}
              <input type="number" required step={spec.integer ? 1 : "any"} min={spec.min ?? spec.exclusive_min} max={spec.max}
                className={`${inputClass} mt-1 w-full font-mono`} value={inputs[key] ?? String(info.defaults[key])}
                onChange={event => onChange({ ...inputs, [key]: event.target.value })} />
            </label>;
          })}
        </div>
      </fieldset>)}
      <p className="text-body-xs text-fg-subtle">pH는 전처리 시 수소 추가에 사용됩니다. 변이 비교에는 출처가 확인된 공개 변이 구조를 별도 입력하세요. 이 화면에서 변이를 생성하지 않습니다.</p>
      <p className="text-body-xs text-fg-subtle">평형화 시간 0은 해당 단계를 생략합니다. NPT 평형화를 사용하면 본 계산에서도 압력 조절을 유지합니다. 기본 시간만으로 평형화 완료를 보장하지 않습니다.</p>
      <Button type="button" size="xs" variant="tertiary" disabled={disabled} onClick={() => onChange({})}>프로토콜 기본값 복원</Button>
    </div>
  </details>;
}

export function MdProtocolRecord({ protocol, fields, mock, ensemble }: {
  protocol: MdProtocol | null | undefined; fields?: MdProtocolInfo["fields"]; mock: boolean; ensemble?: string | null;
}) {
  if (!protocol) return <p className="text-body-xs text-fg-subtle">이전 결과에는 고급 프로토콜 설정이 기록되어 있지 않습니다.</p>;
  return <details className="rounded-lg border border-line p-3 text-body-xs">
    <summary className="cursor-pointer rounded-sm font-semibold focus-inset">결과에 기록된 프로토콜{mock ? " · Mock 요청값" : ""}</summary>
    <dl className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
      {(Object.keys(protocol) as (keyof MdProtocol)[]).map(key => <div key={key}><dt className="text-fg-subtle">{fields?.[key]?.label ?? key}</dt><dd className="font-mono">{protocol[key]}</dd></div>)}
    </dl>
    <p className="mt-2">{mock ? "합성 데이터이며 실제 평형화·MD 계산은 수행하지 않았습니다." : `본 계산 ${ensemble ?? "—"} · RMSD/RMSF와 로그는 평형화 후 본 계산 구간을 사용합니다.`}</p>
  </details>;
}
