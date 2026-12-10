import { ProgressBar } from "./ui";

/** 사용률 막대. 거의 찬 상태와 가득 찬 상태를 색만이 아니라 문구로도 구분하고, 모르는 값은 0%로 그리지 않는다. */
export function UsageMeter({ label, used, total }: { label: string; used: number | null | undefined; total: number | null | undefined }) {
  if (used == null || total == null || total <= 0) return <span className="text-fg-muted">사용률 미확인</span>;
  const percent = Math.round(Math.min(Math.max(used, 0) / total, 1) * 100);
  const state = used >= total ? "가득 참" : percent >= 90 ? "거의 참" : null;
  return <span className="flex min-w-32 items-center gap-2">
    <ProgressBar label={label} value={used} max={total} valueText={`${percent}%${state ? ` · ${state}` : ""}`}
      tone={used >= total ? "danger" : percent >= 90 ? "warning" : "primary"} className="flex-1" />
    <span className={`shrink-0 tabular-nums ${state ? "font-medium text-fg-warning" : ""}`}>{percent}%{state && ` · ${state}`}</span>
  </span>;
}
