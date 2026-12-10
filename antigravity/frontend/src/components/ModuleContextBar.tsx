import { useRunWorkspace } from "../context/runWorkspaceContext";
import { WORKSPACE_MODULES, type WorkspaceTab } from "../lib/moduleRegistry";
import { Badge, Button } from "./ui";

export function ModuleContextBar({ current, onSelect }: { current: WorkspaceTab; onSelect: (tab: WorkspaceTab) => void }) {
  const { summary } = useRunWorkspace();
  const module = WORKSPACE_MODULES.find(item => item.key === current)!;
  return <aside aria-label={`${module.title} 사용 안내`} className="rounded-lg border border-line bg-surface px-3 py-2 text-body-xs">
    <details key={current}>
    <summary className="cursor-pointer rounded-sm py-1 font-bold focus-inset">사용 안내 · 연관 모듈</summary>
    <div className="mt-2 flex min-w-0 flex-col items-start gap-2">
    <Badge tone="info">{module.domainLabel}</Badge>
    <p className="leading-relaxed">{module.standaloneGuide}</p>
    {current === "step3" && summary?.prediction && module.getState(summary) === "DONE" && <Button size="xs" variant="text" onClick={() => onSelect("md")}>이 구조로 분자동역학(MD) 분석 →</Button>}
    {current === "step2" && summary?.structures.representative?.extracted && <Button size="xs" variant="text" onClick={() => onSelect("md")}>분자동역학(MD) 분석 →</Button>}
    {current === "md" && summary?.md?.result_job_id && <Button size="xs" variant="text" onClick={() => onSelect("step4")}>에피토프 통합 표에서 비교 →</Button>}
    {current === "md" && !summary?.prediction && !summary?.structures.representative?.extracted && <Button size="xs" variant="text" onClick={() => onSelect("step3")}>입력 구조 준비 →</Button>}
    </div>
    </details>
  </aside>;
}
