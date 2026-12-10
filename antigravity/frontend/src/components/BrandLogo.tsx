import { PLATFORM_FULL_NAME, PLATFORM_KOREAN_NAME, PLATFORM_NAME } from "../lib/brand";

/** 중립 프로젝트 심볼 마크와 플랫폼 이름을 일관된 비율로 표시한다. */
export function BrandLogo({ compact = false }: { compact?: boolean }) {
  return <span className="flex items-center gap-2.5" title={PLATFORM_FULL_NAME}>
    <img src="/brand/kavad-ace-mark.svg" alt="KAVAD-ACE 심볼" width={36} height={36}
      className={compact ? "h-8 w-8 shrink-0 object-contain" : "h-9 w-9 shrink-0 object-contain sm:h-10 sm:w-10"} />
    <span className="flex flex-col leading-tight">
      <span className={`whitespace-nowrap font-bold tracking-tight text-secondary-80 ${compact ? "text-label-sm" : "text-label-md sm:text-heading-xs"}`}>{PLATFORM_NAME}</span>
      {!compact && <span className="hidden whitespace-nowrap text-body-xs text-fg-subtle sm:block">{PLATFORM_KOREAN_NAME}</span>}
    </span>
  </span>;
}
