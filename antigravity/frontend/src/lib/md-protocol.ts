import type { MdProtocol, MdProtocolInfo } from "../types";

export type MdProtocolInputs = Partial<Record<keyof MdProtocol, string>>;

export function mdProtocolValues(info: MdProtocolInfo | null, inputs: MdProtocolInputs): MdProtocol | null {
  if (!info) return null;
  return Object.fromEntries(Object.keys(info.defaults).map(key => [key, Number(inputs[key as keyof MdProtocol] ?? info.defaults[key as keyof MdProtocol])])) as unknown as MdProtocol;
}

export function mdProtocolError(info: MdProtocolInfo | null, inputs: MdProtocolInputs, duration: number): string | null {
  const values = mdProtocolValues(info, inputs);
  if (!info || !values) return "고급 프로토콜 기본값을 불러오세요.";
  for (const key of Object.keys(info.fields) as (keyof MdProtocol)[]) {
    const spec = info.fields[key], value = values[key];
    if (inputs[key]?.trim() === "" || !Number.isFinite(value) || (spec.integer && !Number.isInteger(value))
      || (spec.min !== undefined && value < spec.min) || (spec.max !== undefined && value > spec.max)
      || (spec.exclusive_min !== undefined && value <= spec.exclusive_min)) return `${spec.label}: 유효한 ${spec.integer ? "정수" : "숫자"}를 입력하세요.`;
  }
  const steps = Math.round(duration * 1_000_000 / values.timestep_fs);
  const stages = [steps, ...[values.nvt_equilibration_ps, values.npt_equilibration_ps].map(ps => Math.round(ps * 1000 / values.timestep_fs))];
  if (stages.some(count => !Number.isSafeInteger(count)) || steps < 1
    || (values.nvt_equilibration_ps > 0 && stages[1] < 1) || (values.npt_equilibration_ps > 0 && stages[2] < 1)) return "실행 구간과 타임스텝으로 표현 가능한 스텝 수를 입력하세요.";
  const frames = Math.ceil(steps / values.report_interval) + 1;
  if (frames > info.max_frames) return `예상 ${frames.toLocaleString()} 프레임이 처리 한도 ${info.max_frames.toLocaleString()}개를 초과합니다. 리포트 간격을 늘리세요.`;
  return null;
}
