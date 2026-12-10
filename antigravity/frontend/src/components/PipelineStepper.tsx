import { CheckCircle2, Circle, Clock, UserCheck } from "lucide-react";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { useRovingTabs } from "../hooks/useRovingTabs";
import type { Tone } from "../lib/format";
import { STEP_STATE_LABEL as STATE_LABEL, WORKSPACE_MODULES, type StepState, type WorkspaceTab } from "../lib/moduleRegistry";
export type { WorkspaceTab } from "../lib/moduleRegistry";
import { Badge, HelpTooltip } from "./ui";

// 상태는 배지 색 + 아이콘 + 텍스트로 함께 표시한다 (색만으로 구분하지 않음)
const STATE_STYLE: Record<StepState, { tone: Tone; icon: typeof Circle }> = {
  DONE: { tone: "success", icon: CheckCircle2 },
  IN_PROGRESS: { tone: "info", icon: Clock },
  APPROVAL: { tone: "warning", icon: UserCheck },
  WAIT: { tone: "gray", icon: Circle },
};

export function PipelineStepper({
  current,
  onSelect,
  compact = false,
}: {
  current: WorkspaceTab;
  onSelect: (t: WorkspaceTab, keyboardNavigation?: boolean) => void;
  compact?: boolean;
}) {
  const { summary } = useRunWorkspace();
  const items = WORKSPACE_MODULES.map(module => ({ ...module, state: module.getState(summary), detail: module.getDetail(summary) }));

  // 세로 모듈 목록: 상하 화살표·Home·End로 이동하며 기존 좌우 키도 호환한다.
  const { onKeyDown, setRef } = useRovingTabs(items.map((i) => i.key), key => onSelect(key, true));

  return (
    // id 규칙(ws-tab-*, ws-panel-*)은 Workspace의 tabpanel과 짝을 이룬다
    <div
      role="tablist"
      aria-label="분석 모듈"
      aria-orientation="vertical"
      className="flex min-w-0 flex-col gap-1"
    >
      {items.map((it, idx) => {
        const active = current === it.key;
        const st = it.state ? STATE_STYLE[it.state] : null;
        const StIcon = st?.icon;
        const attention = it.state === "IN_PROGRESS" || it.state === "APPROVAL";

        return (
          <div
            key={it.key}
            role="presentation"
            className={`flex min-w-0 shrink-0 items-center rounded-md transition-colors ${
              active
                ? "bg-secondary-5 shadow-[inset_3px_0_0_var(--color-secondary-70)]"
                : "hover:bg-gray-5"
            }`}
          >
            <button
              type="button"
              role="tab"
              id={`ws-tab-${it.key}`}
              aria-selected={active}
              aria-controls={`ws-panel-${it.key}`}
              aria-label={compact ? `${it.title}${it.state ? ` · ${STATE_LABEL[it.state]}` : ""}` : undefined}
              title={compact ? `${it.title}${it.state ? ` · ${STATE_LABEL[it.state]}` : ""}\n${it.detail}` : undefined}
              tabIndex={active ? 0 : -1}
              ref={setRef(idx)}
              onClick={() => onSelect(it.key)}
              onKeyDown={(e) => onKeyDown(e, idx)}
              className={`relative flex min-w-0 flex-1 items-center rounded-md text-left text-label-sm focus-inset ${compact ? "min-h-12 flex-col justify-center gap-1 px-1 py-2" : "min-h-12 gap-2 px-2 py-2"} ${
                active ? "font-bold text-secondary-70" : "font-medium text-fg"
              }`}
            >
              <span className={compact ? "whitespace-nowrap" : "flex min-w-0 flex-col items-start gap-1"}>
              <span>{compact && it.state === "DONE" && StIcon && <StIcon aria-hidden className="mr-0.5 inline size-3 -translate-y-px text-success-50" />}{compact && it.key === "md" ? <>분자동역학<span className="block">(MD)</span></> : compact ? it.shortTitle : it.title}</span>
              {!compact && st && StIcon && it.state && (
                <Badge tone={st.tone} className="shrink-0">
                  <StIcon aria-hidden className="size-3" />
                  <span>{STATE_LABEL[it.state]}</span>
                </Badge>
              )}
              </span>
              {compact && attention && it.state && <span className={`text-label-xs ${it.state === "APPROVAL" ? "text-fg-warning" : "text-fg-info"}`}>{STATE_LABEL[it.state]}</span>}
            </button>
            {!compact && <HelpTooltip label={it.title} content={
              <>
                <strong className="block">{it.title} · {it.sub}</strong>
                <span className="block mt-1">{it.detail}</span>
                {it.state && <span className="block mt-1">상태: {STATE_LABEL[it.state]}</span>}
              </>
            } />}
          </div>
        );
      })}
    </div>
  );
}
