import { ChevronRight, Plus } from "lucide-react";
import { projectDisplayName, projectTargetLabel, runLabel } from "../lib/labels";
import { cn } from "../lib/cn";
import { inputClass } from "../lib/styles";
import { PLATFORM_NAME } from "../lib/brand";
import type { ApiConnection } from "../lib/apiConnection";
import type { AnalysisRun, Health, Project } from "../types";
import { Button, HelpTooltip } from "./ui";
import { AccountControls } from "./AccountControls";
import { BrandLogo } from "./BrandLogo";
import { PageLink } from "./PageLink";
import { PrimaryNav } from "./PrimaryNav";

interface NavbarProps {
  health: Health | null;
  backendError: string | null;
  connection?: ApiConnection | null;
  projects: Project[];
  project: Project | null;
  runs: AnalysisRun[];
  runsLoading?: boolean;
  runsError?: boolean;
  run: AnalysisRun | null;
  onSelectProject: (id: number) => void;
  onSelectRun: (id: number) => void;
  onNewProject: () => void;
  onNewRun: () => void;
}

const selectClass = cn(inputClass, "h-9 w-full min-w-0 px-2 text-label-xs");
const inlineLabel = "sr-only xl:not-sr-only shrink-0 text-label-xs font-medium text-fg-subtle";

/**
 * 작업 대상은 항상 표시하고 계정·시스템 상세는 필요할 때 펼친다.
 * 사이트명 왼쪽, 작업 대상(프로젝트·Run) 선택과 시스템 상태 오른쪽.
 */
export function Navbar(props: NavbarProps) {
  const { health, backendError, projects, project, runs, run } = props;
  const failed = Boolean(backendError) || props.connection?.state === "unavailable" || props.connection?.state === "error";
  const apiState = backendError || props.connection?.state === "unavailable" ? "연결 확인 실패"
    : props.connection?.state === "error" ? "응답 오류" : health ? "연결됨" : "연결 중";
  return (
    <header className="shrink-0 w-full border-b border-line bg-surface">
      <div className="px-4 py-2 md:px-6 lg:h-14 lg:py-0 flex flex-wrap lg:flex-nowrap items-center gap-x-3 gap-y-2">
        <div className="flex items-center gap-2.5 min-w-0 max-w-full">
          <PageLink href="/" aria-label="프로젝트 홈" className="shrink-0 rounded-md"><BrandLogo compact /></PageLink>
          <h1 className="sr-only">{PLATFORM_NAME} 작업대{health && ` v${health.version}`}</h1>
        </div>
        {/* 홈·관리자 화면과 같은 주요 메뉴를 같은 자리에 둔다. 좁은 화면에서는 헤더가 높아지지 않도록 계정 메뉴 안에서 제공한다. */}
        <PrimaryNav className="hidden shrink-0 flex-nowrap gap-x-3 md:flex" />

        <nav aria-label="분석 대상 선택" className="order-last lg:order-none flex gap-2 w-full min-w-0 lg:flex-1 lg:w-auto">
          <div className="flex items-center gap-1.5 min-w-0 flex-1">
            <label htmlFor="nav-project" className={inlineLabel}>프로젝트</label>
            <select id="nav-project" value={project?.id ?? ""} onChange={(e) => props.onSelectProject(Number(e.target.value))}
              className={selectClass} title={project ? projectDisplayName(project) : undefined} disabled={!projects.length}>
              {!projects.length && <option value="">프로젝트 없음</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{projectDisplayName(p)} ({projectTargetLabel(p)})</option>
              ))}
            </select>
            <Button variant="tertiary" size="xs" onClick={props.onNewProject} disabled={!health || failed} aria-label="새 프로젝트" title="새 프로젝트"
              className="h-9 w-9 shrink-0 px-0" icon={<Plus />} />
          </div>

          {/* 프로젝트 아래에 분석 회차가 있다는 위계를 표시한다. */}
          <ChevronRight aria-hidden className="hidden size-4 shrink-0 self-center text-fg-muted lg:block" />
          <div className="flex items-center gap-1.5 min-w-0 flex-1">
            <label htmlFor="nav-run" className={inlineLabel}>분석</label>
            <select id="nav-run" value={run?.id ?? ""} onChange={(e) => props.onSelectRun(Number(e.target.value))}
              className={selectClass} title={run ? runLabel(run) : undefined} disabled={!runs.length || props.runsLoading}>
              {!runs.length && <option value="">{props.runsLoading ? "분석 불러오는 중…" : props.runsError ? "분석 조회 실패" : "분석 없음"}</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>{runLabel(r)}</option>
              ))}
            </select>
            <Button size="xs" className="h-9 shrink-0" onClick={props.onNewRun} disabled={!project || !health || failed} icon={<Plus />}>새 분석</Button>
          </div>
        </nav>

        <div role="group" aria-label="시스템 상태" className="ml-auto lg:ml-0 flex shrink-0 items-center gap-1 lg:border-l lg:border-line lg:pl-2">
          <span className="inline-flex items-center gap-1.5 text-label-xs text-fg-subtle whitespace-nowrap">
            <span aria-hidden className={`size-2.5 rounded-full ${failed ? "bg-danger-50" : health ? "bg-success-50" : "bg-gray-40"}`} />
            <span className="sr-only xl:not-sr-only">서버 {apiState}</span>
          </span>
          <HelpTooltip label="시스템 상태" content={
            <>
              <span className="block">서버 {apiState}{health && ` · v${health.version}`}</span>
              {props.connection?.message && <span className="block mt-1 break-words">최근 요청 오류: {props.connection.message}</span>}
              {health && <>
                <span className="block mt-1">{health.adapter_mode === "mock"
                  ? "저장된 샘플 응답을 사용합니다. 연구 결과로 사용하지 마세요."
                  : "공개 데이터베이스(NCBI/RCSB)와 실시간 연동됩니다. 작업별 실행 상태는 작업 목록에서 확인하세요."}</span>
                <span className="block mt-1">{health.mafft.available
                  ? `정렬 도구: MAFFT ${health.mafft.version ?? ""}`
                  : "기본 정렬: 서버에 내장된 정렬 도구를 사용합니다."}</span>
              </>}
            </>
          } />
        </div>
        <AccountControls compact hideNavigation="md" />
      </div>
    </header>
  );
}
