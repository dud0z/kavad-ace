import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type MouseEvent, type ReactNode, type Ref } from "react";
import { createPortal } from "react-dom";
import { AlertCircle, AlertTriangle, Check, CheckCircle2, CircleHelp, Info, Maximize2, Minimize2, RefreshCw, X } from "lucide-react";
import { useExpanded } from "../hooks/useExpanded";
import { useRovingTabs } from "../hooks/useRovingTabs";
import { useActiveTabVisibility } from "../hooks/useActiveTabVisibility";
import { cn } from "../lib/cn";
import { filterBarClass } from "../lib/styles";
import type { Tone } from "../lib/format";
export { FileInput } from "./FileInput";

/* KRDS 공통 컴포넌트. 수치·색은 src/index.css 토큰과 docs/KRDS_UI_적용.md 매핑표를 따른다. */

type HeadingLevel = 2 | 3;
const ExpandControlContext = createContext<ReactNode>(null);

/** KRDS 도움말 아이콘: 마우스·키보드·터치에서 같은 설명을 제공한다. */
export function HelpTooltip({ content, label = "설명", compact = false }: { content: ReactNode; label?: string; compact?: boolean }) {
  const id = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const [portalHost, setPortalHost] = useState<HTMLElement>(document.body);
  const bindTrigger = useCallback((element: HTMLButtonElement | null) => {
    triggerRef.current = element;
    // 네이티브 모달의 상위 레이어와 포커스 범위 안에 설명을 표시한다.
    if (element) setPortalHost(element.closest("dialog") ?? document.body);
  }, []);
  const closeTimer = useRef<number | null>(null);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const open = !dismissed && (hovered || focused || pinned);
  const [position, setPosition] = useState<{ left: number; top: number; arrowLeft: number; above: boolean } | null>(null);

  const clearCloseTimer = () => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current);
    closeTimer.current = null;
  };
  const leave = () => {
    clearCloseTimer();
    // 포털로 표시된 설명으로 마우스를 옮길 시간을 준다.
    closeTimer.current = window.setTimeout(() => setHovered(false), 120);
  };
  useEffect(() => () => {
    if (closeTimer.current !== null) window.clearTimeout(closeTimer.current);
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    const update = () => {
      const trigger = triggerRef.current;
      const tooltip = tooltipRef.current;
      if (!trigger || !tooltip) return;
      const rect = trigger.getBoundingClientRect();
      const width = tooltip.offsetWidth;
      const height = tooltip.offsetHeight;
      const left = Math.max(16, Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 16));
      const above = window.innerHeight - rect.bottom < height + 16 && rect.top > height + 16;
      const top = Math.max(16, Math.min(above ? rect.top - height - 8 : rect.bottom + 8, window.innerHeight - height - 16));
      const arrowLeft = Math.max(12, Math.min(rect.left + rect.width / 2 - left - 5, width - 22));
      setPosition({ left, top, arrowLeft, above });
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, content]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setPinned(false);
        setDismissed(true);
      }
    };
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Node) || triggerRef.current?.contains(event.target) || tooltipRef.current?.contains(event.target)) return;
      setPinned(false);
      setDismissed(true);
    };
    document.addEventListener("keydown", onKeyDown, true);
    document.addEventListener("pointerdown", onPointerDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      document.removeEventListener("pointerdown", onPointerDown, true);
    };
  }, [open]);

  return (
    <>
      <button ref={bindTrigger} type="button" aria-label={`${label} 도움말`} aria-describedby={open ? id : undefined}
        aria-controls={id} aria-expanded={open}
        onPointerEnter={(event) => {
          if (event.pointerType !== "mouse") return;
          clearCloseTimer(); setHovered(true); setDismissed(false);
        }}
        onPointerLeave={(event) => { if (event.pointerType === "mouse") leave(); }}
        onFocus={() => { setFocused(true); setDismissed(false); }} onBlur={() => setFocused(false)}
        onClick={() => {
          setPinned(!pinned);
          setDismissed(pinned);
        }}
        className={cn("inline-flex size-8 shrink-0 items-center justify-center rounded-md text-primary-50 hover:bg-primary-5 hover:text-primary-60 focus-inset", compact && "size-6")}>
        <CircleHelp aria-hidden className={compact ? "size-4" : "size-5"} />
      </button>
      {open && createPortal(
        <div ref={tooltipRef} id={id} role="tooltip" style={{ left: position?.left ?? 0, top: position?.top ?? 0, visibility: position ? "visible" : "hidden" }}
          onPointerEnter={(event) => { if (event.pointerType === "mouse") { clearCloseTimer(); setHovered(true); } }}
          onPointerLeave={(event) => { if (event.pointerType === "mouse") leave(); }}
          className="fixed z-[200] w-[min(20rem,calc(100vw-2rem))] rounded-lg border border-line-strong bg-surface px-3 py-2.5 text-body-sm font-normal text-fg shadow-md">
          {content}
          {position && <span aria-hidden style={{ left: position.arrowLeft }}
            className={cn("absolute size-2.5 rotate-45 border-line-strong bg-surface",
              position.above ? "-bottom-1.5 border-r border-b" : "-top-1.5 border-l border-t")} />}
        </div>, portalHost,
      )}
    </>
  );
}

/** 확장 영역 안의 기존 제목·작업 줄에 버튼을 배치한다. */
export function ExpandControl() {
  return useContext(ExpandControlContext);
}

/** 카드(KRDS structured list/card): 흰 배경 + gray-20 테두리 + radius 12px */
export function Card({ children, className = "", labelledBy, expandTitle }: { children: ReactNode; className?: string; labelledBy?: string; expandTitle?: string }) {
  const { expanded, setExpanded, ref, buttonRef } = useExpanded<HTMLElement>();
  useEffect(() => {
    if (!expandTitle && expanded) setExpanded(false);
  }, [expandTitle, expanded, setExpanded]);
  const control = expandTitle ? (
    <Button ref={buttonRef} variant="tertiary" size="xs" aria-label={`${expandTitle} ${expanded ? "축소" : "확장"}`}
      aria-expanded={expanded} onClick={() => setExpanded(!expanded)} icon={expanded ? <Minimize2 /> : <Maximize2 />}>
      {expanded ? "축소" : "확장"}
    </Button>
  ) : null;
  return (
    <ExpandControlContext.Provider value={control}>
    <section ref={ref} aria-labelledby={labelledBy} aria-label={expanded ? expandTitle : undefined}
      role={expanded ? "dialog" : undefined} aria-modal={expanded ? true : undefined}
      className={cn("relative rounded-2xl border border-line bg-surface p-4 md:p-5", className,
        expanded && "fixed inset-2 z-[100] !m-0 !h-[calc(100dvh-1rem)] !min-h-0 !max-h-none !w-auto overflow-auto shadow-lg")}>
      {children}
    </section>
    </ExpandControlContext.Provider>
  );
}

/** 한 카드 안의 차트·표를 각각 넓히는 영역. 내부 상태는 재생성하지 않는다. */
export function ExpandableSection({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  const { expanded, setExpanded, ref, buttonRef } = useExpanded<HTMLDivElement>();
  const control = (
    <Button ref={buttonRef} variant="tertiary" size="xs" aria-label={`${title} ${expanded ? "축소" : "확장"}`}
      aria-expanded={expanded} onClick={() => setExpanded(!expanded)} icon={expanded ? <Minimize2 /> : <Maximize2 />}>
      {expanded ? "축소" : "확장"}
    </Button>
  );
  return (
    <ExpandControlContext.Provider value={control}>
    <div ref={ref} role={expanded ? "dialog" : undefined} aria-modal={expanded ? true : undefined}
      aria-label={expanded ? title : undefined}
      className={cn(className, expanded && "fixed inset-2 z-[100] !m-0 !h-[calc(100dvh-1rem)] !min-h-0 !max-h-none !w-auto overflow-auto rounded-2xl border border-line bg-surface p-4 shadow-lg")}>
      {children}
    </div>
    </ExpandControlContext.Provider>
  );
}

/** 섹션 제목. 페이지 h1(헤더) 아래 카드 제목은 h2, 카드 안 소제목은 h3 */
export function SectionHeader({ icon, title, subtitle, subtitleInline = false, actions, level = 2, id, compact = false, divided = false }: {
  icon?: ReactNode; title: ReactNode; subtitle?: ReactNode; subtitleInline?: boolean; actions?: ReactNode; level?: HeadingLevel; id?: string; compact?: boolean;
  /** 패널 머리로 쓸 때 아래 내용(필터·표)과 선으로 나눈다. */
  divided?: boolean;
}) {
  const H = level === 2 ? "h2" : "h3";
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-3 mb-4", compact && "gap-2 mb-2", divided && "border-b border-line pb-2")}>
      <div className="min-w-0">
        <H id={id} className={cn("flex items-center gap-2 font-bold text-fg-bolder", level === 2 && !compact ? "text-heading-sm" : "text-heading-xs")}>
          {level === 3 && icon && <span aria-hidden className="text-primary-50 shrink-0 [&_svg]:size-5">{icon}</span>}
          {title}
          {subtitle && !subtitleInline && <HelpTooltip compact={compact} content={subtitle} label={typeof title === "string" ? title : "섹션"} />}
        </H>
        {subtitle && subtitleInline && <div className="text-body-sm text-fg-subtle mt-1">{subtitle}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/**
 * 필터·검색·정렬 영역. 제목이나 동작 버튼과 섞이지 않도록 옅은 바탕의 띠 하나로 묶는다.
 * 걸러 낼 대상이 없을 때는 그리지 않는 것을 원칙으로 한다.
 */
export function FilterBar({ label, role = "group", children, summary, className }: {
  label: string; role?: "group" | "search"; children: ReactNode; summary?: ReactNode; className?: string;
}) {
  return <div role={role} aria-label={label} className={cn(filterBarClass, className)}>
    {children}
    {summary && <span className="ml-auto self-center text-body-xs text-fg-subtle" aria-live="polite">{summary}</span>}
  </div>;
}

const TONES: Record<Tone, string> = {
  gray: "bg-gray-10 text-gray-70 border-gray-20",
  primary: "bg-primary-5 text-primary-60 border-primary-10",
  secondary: "bg-secondary-5 text-secondary-70 border-secondary-10",
  info: "bg-info-5 text-info-60 border-info-10",
  success: "bg-success-5 text-success-60 border-success-10",
  warning: "bg-warning-5 text-warning-60 border-warning-10",
  danger: "bg-danger-5 text-danger-60 border-danger-10",
};

/** 배지(KRDS badge, lighter 채움형). 상태는 반드시 텍스트로도 표기한다 */
export function Badge({ tone = "gray", children, title, className = "" }: { tone?: Tone; children: ReactNode; title?: string; className?: string }) {
  return (
    <span title={title}
      className={cn("inline-flex items-center gap-1 h-6 px-1.5 rounded-sm border text-label-xs font-medium tabular-nums whitespace-nowrap [&_svg]:size-3.5 [&_svg]:shrink-0", TONES[tone], className)}>
      {children}
    </span>
  );
}

const PROGRESS_TONES = { primary: "bg-primary-50", success: "bg-success-50", warning: "bg-warning-50", danger: "bg-danger-50" };

/**
 * 진행 막대. value가 없으면 측정할 수 없는 진행(불확정)으로 표시하고 수치를 만들어 내지 않는다.
 * 수치와 단위는 valueText로 함께 전달한다.
 */
export function ProgressBar({ label, value, max = 100, valueText, tone = "primary", className = "" }: {
  label: string; value?: number | null; max?: number; valueText?: string; tone?: keyof typeof PROGRESS_TONES; className?: string;
}) {
  const known = typeof value === "number" && Number.isFinite(value) && max > 0;
  const ratio = known ? Math.max(0, Math.min(1, value / max)) : 0;
  return (
    <span role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={known ? Math.round(ratio * 100) : undefined} aria-valuetext={valueText ?? (known ? `${Math.round(ratio * 100)}%` : "진행률 미확인")}
      className={cn("block h-2 w-full overflow-hidden rounded-full bg-gray-10", className)}>
      {known
        ? <span className={cn("block h-full transition-all duration-300", PROGRESS_TONES[tone])} style={{ width: `${ratio * 100}%` }} />
        : <span className={cn("progress-indeterminate block h-full w-1/3 rounded-full", PROGRESS_TONES[tone])} />}
    </span>
  );
}

type Variant = "primary" | "secondary" | "tertiary" | "text" | "danger";
const VARIANTS: Record<Variant, string> = {
  // KRDS button-primary-fill → hover primary-60 → pressed primary-70
  primary: "bg-primary-50 border-primary-50 text-white hover:bg-primary-60 hover:border-primary-60 active:bg-primary-70",
  // button-secondary: primary-5 채움 + primary-50 테두리
  secondary: "bg-primary-5 border-primary-50 text-primary-60 hover:bg-primary-10 active:bg-primary-20",
  // button-tertiary: 투명 + gray-60 테두리
  tertiary: "bg-surface border-line-dark text-fg hover:bg-gray-5 active:bg-gray-10",
  // text 버튼
  text: "bg-transparent border-transparent text-fg hover:bg-secondary-5 active:bg-secondary-10",
  // 파괴적 동작: tertiary 형태에 danger 글자색 (KRDS에 별도 변형이 없어 확장)
  danger: "bg-surface border-danger-50 text-danger-60 hover:bg-danger-5 active:bg-danger-10",
};

type Size = "xs" | "sm" | "md";
const SIZES: Record<Size, string> = {
  xs: "h-8 px-2.5 gap-1 rounded-sm text-label-sm [&_svg]:size-4",   // KRDS xsmall 32px
  sm: "h-10 px-3 gap-1.5 rounded-md text-label-sm [&_svg]:size-4",  // KRDS small 40px
  md: "h-12 px-4 gap-2 rounded-md text-label-md [&_svg]:size-5",    // KRDS medium 48px
};

const DISABLED = "disabled:cursor-not-allowed disabled:bg-surface-disabled disabled:border-gray-30 disabled:text-fg-disabled";

export function Button({ variant = "primary", size = "sm", busy = false, icon, children, className = "", ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { ref?: Ref<HTMLButtonElement>; variant?: Variant; size?: Size; busy?: boolean; icon?: ReactNode }) {
  return (
    <button
      type="button"
      {...rest}
      disabled={rest.disabled || busy}
      aria-busy={busy || undefined}
      className={cn("inline-flex items-center justify-center shrink-0 border font-medium whitespace-nowrap transition-colors",
        SIZES[size], VARIANTS[variant], DISABLED, className)}
    >
      {busy ? <RefreshCw aria-hidden className="animate-spin" /> : icon && <span aria-hidden className="contents">{icon}</span>}
      {children}
    </button>
  );
}

/** 링크를 버튼 모양으로 (다운로드 등 이동 동작) */
export function LinkButton({ href, variant = "tertiary", size = "sm", icon, children, className = "", download }: {
  href: string; variant?: Variant; size?: Size; icon?: ReactNode; children: ReactNode; className?: string; download?: boolean;
}) {
  return (
    <a href={href} download={download}
      className={cn("inline-flex items-center justify-center shrink-0 border font-medium whitespace-nowrap transition-colors",
        SIZES[size], VARIANTS[variant], className)}>
      {icon && <span aria-hidden className="contents">{icon}</span>}
      {children}
    </a>
  );
}

/** 선택형 칩(토글 버튼). 선택 상태는 aria-pressed + 체크 아이콘 + 굵기로 표시 (색만으로 구분하지 않음) */
export function ToggleChip({ pressed, onClick, children, className = "", disabled = false }: {
  pressed: boolean; onClick: () => void; children: ReactNode; className?: string; disabled?: boolean;
}) {
  return (
    <button type="button" aria-pressed={pressed} onClick={onClick} disabled={disabled}
      className={cn("inline-flex items-center gap-1 h-8 px-2.5 rounded-sm border text-label-sm transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
        pressed
          ? "border-primary-50 bg-primary-5 text-primary-60 font-bold"
          : "border-line-strong bg-surface text-fg-subtle hover:bg-gray-5 hover:text-fg",
        className)}>
      {pressed && <Check aria-hidden className="size-3.5" />}
      {children}
    </button>
  );
}

const ALERT: Record<"info" | "success" | "warning" | "danger", { icon: typeof Info; box: string; iconColor: string; label: string }> = {
  info: { icon: Info, box: "bg-info-5 border-info-20", iconColor: "text-info-50", label: "안내" },
  success: { icon: CheckCircle2, box: "bg-success-5 border-success-20", iconColor: "text-success-50", label: "완료" },
  warning: { icon: AlertTriangle, box: "bg-warning-5 border-warning-20", iconColor: "text-warning-50", label: "주의" },
  danger: { icon: AlertCircle, box: "bg-danger-5 border-danger-20", iconColor: "text-danger-50", label: "오류" },
};

/** 알림 배너. 아이콘 모양 + 스크린리더용 유형 라벨로 상태를 전달한다 */
export function Alert({ tone = "info", title, children, action, live, compact = false, className = "" }: {
  tone?: keyof typeof ALERT; title?: ReactNode; children?: ReactNode; action?: ReactNode;
  /** 동적으로 나타나는 경우 알림 영역으로 선언 */
  live?: "polite" | "assertive";
  /** 한 줄 배너(세로 공간 절약) */
  compact?: boolean; className?: string;
}) {
  const s = ALERT[tone];
  const Icon = s.icon;
  return (
    <div role={live === "assertive" ? "alert" : live === "polite" ? "status" : undefined}
      className={cn("flex flex-wrap items-start gap-3 rounded-lg border text-fg", compact ? "items-center gap-2 px-3 py-2 text-body-xs" : "p-4 text-body-sm", s.box, className)}>
      <Icon aria-hidden className={cn("shrink-0", compact ? "size-4" : "size-5 mt-0.5", s.iconColor)} />
      <div className="min-w-0 flex-1 break-words">
        <span className="sr-only">{s.label}: </span>
        {title && <p className="font-bold text-fg-bolder">{title}</p>}
        {children && <div className={title ? "mt-1" : undefined}>{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="text-center py-10 px-4 text-body-sm text-fg-subtle">{children}</div>;
}

/** 로딩 표시. 회전 아이콘은 장식이고 상태는 텍스트로 전달 */
export function Spinner({ label, className = "" }: { label: string; className?: string }) {
  return (
    <div role="status" className={cn("flex flex-col items-center justify-center gap-3", className)}>
      <span aria-hidden className="size-8 rounded-full border-[3px] border-primary-50 border-t-transparent animate-spin" />
      <span className="text-body-sm text-fg-subtle">{label}</span>
    </div>
  );
}

/**
 * 모달(KRDS modal): 네이티브 <dialog>로 포커스 가둠·Esc 닫기·배경 비활성(inert)을 처리하고,
 * 닫힐 때 열기 전 포커스 위치로 되돌린다.
 */
const MODAL_SIZE = { sm: "max-w-md", md: "max-w-xl", lg: "max-w-6xl", full: "max-w-none" };

export function Modal({ title, onClose, children, size = "md" }: {
  title: ReactNode; onClose: () => void; children: ReactNode; size?: keyof typeof MODAL_SIZE;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    opener.current ??= document.activeElement;
    if (dialog && !dialog.open) {
      dialog.showModal();
      // React의 autoFocus는 dialog가 열리기 전에 실행되어 무시되므로 data-autofocus 요소로 직접 옮긴다
      dialog.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    }
    return () => {
      if (opener.current instanceof HTMLElement) opener.current.focus();
    };
  }, []);

  // 어두운 바깥 영역(::backdrop)을 누르면 닫는다. 바깥 영역의 이벤트는 dialog 자신을 대상으로 온다.
  // 대화상자 자체의 스크롤바·테두리도 대상이 dialog이므로 좌표가 상자 밖일 때만 바깥으로 본다.
  const outside = (event: MouseEvent<HTMLDialogElement>) => {
    if (event.target !== event.currentTarget) return false;
    const box = event.currentTarget.getBoundingClientRect();
    return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
  };
  // 안에서 누른 채 바깥으로 끌어 놓는 동작(글자 선택 등)으로는 닫히지 않게, 누른 자리도 바깥이었는지 확인한다.
  const pressedOutside = useRef(false);

  return (
    <dialog ref={ref} aria-labelledby={titleId}
      onCancel={(e) => { e.preventDefault(); onClose(); }}
      onMouseDown={(e) => { pressedOutside.current = outside(e); }}
      onClick={(e) => {
        const dismiss = pressedOutside.current && outside(e);
        pressedOutside.current = false;
        if (dismiss) onClose();
      }}
      className={cn("m-auto w-[calc(100%-2rem)] max-h-[calc(100dvh-2rem)] overflow-auto rounded-2xl border border-line-strong bg-surface p-0 text-fg shadow-lg backdrop:bg-dim",
        MODAL_SIZE[size])}>
      <div className={cn("sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-line bg-surface", size === "full" ? "px-4 py-3" : "px-6 py-5 md:px-8 md:py-6")}>
        <h2 id={titleId} className="min-w-0 text-heading-md font-bold text-fg-bolder">{title}</h2>
        <button type="button" onClick={onClose} aria-label="닫기"
          className="-mt-1 -mr-1 inline-flex size-10 shrink-0 items-center justify-center rounded-md text-fg-subtle hover:bg-gray-5 hover:text-fg">
          <X aria-hidden className="size-6" />
        </button>
      </div>
      <div className={size === "full" ? "p-4" : "p-6 md:p-8"}>
        {children}
      </div>
    </dialog>
  );
}

/** 모달 하단 버튼 영역 (오른쪽 정렬, 최소 너비 78px) */
export function ModalActions({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap justify-end gap-2 pt-6 [&>button]:min-w-[78px]">{children}</div>;
}

/**
 * 탭(KRDS tab, line 형). 패널은 TabPanel로 같은 idPrefix·key를 써서 연결한다.
 * 키보드: 좌우 화살표·Home·End 이동 (useRovingTabs)
 */
export function Tabs<K extends string>({ items, value, onChange, label, idPrefix, mobileGrid = false, compact = false, className = "" }: {
  items: { key: K; label: ReactNode; badge?: ReactNode }[]; value: K; onChange: (k: K, keyboard?: boolean) => void;
  label: string; idPrefix: string; mobileGrid?: boolean; compact?: boolean; className?: string;
}) {
  const { onKeyDown, setRef } = useRovingTabs(items.map((i) => i.key), key => onChange(key, true));
  const stripRef = useActiveTabVisibility(value);
  return (
    <div ref={stripRef} role="tablist" aria-label={label} className={cn("border-b border-line",
      mobileGrid ? "grid grid-cols-2 sm:flex sm:overflow-x-auto" : "flex overflow-x-auto", className)}>
      {items.map((it, idx) => {
        const active = it.key === value;
        return (
          <button key={it.key} type="button" role="tab" ref={setRef(idx)}
            id={`${idPrefix}-tab-${it.key}`} aria-controls={`${idPrefix}-panel-${it.key}`} aria-selected={active} tabIndex={active ? 0 : -1}
            onClick={() => onChange(it.key)} onKeyDown={(e) => onKeyDown(e, idx)}
            className={cn("relative inline-flex items-center gap-1.5 h-12 px-4 shrink-0 text-heading-xxs transition-colors focus-inset",
              compact && "h-9 px-3 text-label-sm",
              mobileGrid ? "min-w-0 flex-wrap justify-center px-2 py-1 text-center sm:flex-nowrap sm:justify-start sm:px-4 sm:py-0 sm:whitespace-nowrap" : "whitespace-nowrap",
              "after:absolute after:inset-x-0 after:bottom-0 after:h-1 after:rounded-t-xs",
              active ? "font-bold text-secondary-70 after:bg-secondary-70" : "text-fg-subtle hover:bg-secondary-5 hover:text-fg after:bg-transparent")}>
            {it.label}{it.badge}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({ idPrefix, tabKey, children, className = "" }: {
  idPrefix: string; tabKey: string; children: ReactNode; className?: string;
}) {
  return (
    <div role="tabpanel" id={`${idPrefix}-panel-${tabKey}`} aria-labelledby={`${idPrefix}-tab-${tabKey}`} tabIndex={0}
      className={cn("focus-visible:shadow-none focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2 rounded-lg", className)}>
      {children}
    </div>
  );
}
