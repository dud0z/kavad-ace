/** KRDS 상태 색 계열 (badge·alert 공통) */
export type Tone = "gray" | "primary" | "secondary" | "info" | "success" | "warning" | "danger";


export function formatBytes(n?: number | null): string {
  if (n === undefined || n === null) return "-";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** 경과·남은 시간을 짧은 한국어로 표시한다. 계산할 수 없는 값은 추정하지 않는다. */
export function formatDuration(seconds?: number | null): string {
  if (seconds === undefined || seconds === null || !Number.isFinite(seconds) || seconds < 0) return "미확인";
  const total = Math.round(seconds);
  if (total < 60) return `${total}초`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes}분`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours}시간 ${minutes % 60}분` : `${hours}시간`;
}

/** 두 시각 사이의 초. 어느 한쪽이라도 해석할 수 없으면 null이다. */
export function secondsBetween(from?: string | null, to?: string | number | null): number | null {
  if (!from || to === undefined || to === null) return null;
  const start = Date.parse(from);
  const end = typeof to === "number" ? to : Date.parse(to);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  return (end - start) / 1000;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** 로컬 시각 'YYYY-MM-DD HH:mm:ss' */
export function formatTime(iso?: string | null): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${formatClock(iso)}`;
}

/** 관리자 기록·검색 기간과 같은 한국 표준시로 표시한다. */
export function formatKoreanTime(iso?: string | null): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "미확인";
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(date);
}

/** 로컬 시각 'HH:mm:ss' */
export function formatClock(iso?: string | null): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function identityTone(identity?: number | null): Tone {
  if (identity === undefined || identity === null) return "gray";
  if (identity >= 98) return "success";
  if (identity >= 90) return "info";
  if (identity >= 75) return "warning";
  return "danger";
}

export const errorText = (err: unknown) => (err instanceof Error ? err.message : String(err));
