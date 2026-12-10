import { getJobToolVersions, getRunToolVersions } from "../api";
import { useLoader } from "../hooks/useLoader";
import { formatTime } from "../lib/format";
import { tbl } from "../lib/styles";
import type { ToolSnapshot } from "../types";
import { LoadFeedback } from "./LoadFeedback";
import { Badge, EmptyState, HelpTooltip, Modal } from "./ui";

export type VersionTarget = { kind: "run"; id: number } | { kind: "job"; id: string };
const CATEGORY: Record<ToolSnapshot["tools"][number]["category"], string> = {
  runtime: "실행 환경", source: "앱 소스", parser: "파일 파서", package: "설치 패키지", database: "DB", external: "외부 명령·출력",
};
const STATUS: Record<ToolSnapshot["tools"][number]["status"], string> = {
  KNOWN: "확인됨", UNKNOWN: "미확인", NOT_INSTALLED: "미설치", NOT_CAPTURED: "미기록",
};
const SOURCE: Record<string, string> = {
  "python-runtime": "실행 중인 Python", "source-sha256": "백엔드 코드 SHA-256", "parser-constant": "파서 버전 표기",
  "installed-package": "설치 메타데이터", "database-dialect": "연결된 DB 버전", "command-presence": "명령 파일 존재 여부", "outside-platform": "플랫폼 외부 출력",
};

export function ToolVersionsDialog({ target, onClose }: { target: VersionTarget; onClose: () => void }) {
  const versions = useLoader(() => target.kind === "run" ? getRunToolVersions(target.id) : getJobToolVersions(target.id), [target.kind, target.id]);
  const data = versions.data;
  return (
    <Modal title="도구 버전 기록" onClose={onClose} size="lg">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mb-3 text-body-sm">
        <strong>{target.kind === "run" ? `분석 #${target.id} · 생성 환경` : `작업 ${target.id} · 시작 환경`}</strong>
        <HelpTooltip label="도구 버전 기록" content="분석 생성 시점의 API 환경과 작업 시작 시점의 실제 워커 환경을 따로 보관합니다. 설치 버전·코드 해시 기록이며 모든 도구가 해당 작업에서 실행됐다는 의미는 아닙니다. 외부 명령은 실행하지 않고 존재 여부만 확인하므로 버전은 미확인일 수 있습니다. 과거 기록은 현재 환경으로 소급해서 채우지 않습니다." />
        {data?.captured_at && <span className="text-fg-subtle">{formatTime(data.captured_at)}{data.adapter_mode === "mock" ? " · 샘플 환경" : ""}</span>}
      </div>
      <LoadFeedback resource={versions} label="도구 버전" />
      {data && data.tools.length > 0 && (
        <div className={`${tbl.wrap} max-h-[60dvh] focus-inset`} tabIndex={0} role="region" aria-label="도구 버전 목록">
          <table className={tbl.table}>
            <caption className="sr-only">기록된 환경의 도구명·유형·버전·확인 상태·출처</caption>
            <thead className={`${tbl.thead} sticky top-0 z-10`}><tr>
              {['도구', '유형', '버전', '상태', '확인 근거'].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}
            </tr></thead>
            <tbody>{data.tools.map(tool => (
              <tr key={tool.id} className={tbl.tr}>
                <td className={`${tbl.td} font-medium`}>{tool.name}</td>
                <td className={`${tbl.td} text-body-xs`}>{CATEGORY[tool.category]}</td>
                <td className={`${tbl.td} font-mono text-body-xs break-all max-w-64`}>{tool.version ?? "미확인"}</td>
                <td className={tbl.td}><Badge tone={tool.status === "KNOWN" ? "success" : "gray"}>{STATUS[tool.status]}</Badge></td>
                <td className={`${tbl.td} text-body-xs`}>{SOURCE[tool.source] ?? tool.source}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {data && data.tools.length === 0 && <EmptyState>이 대상의 버전 기록이 없습니다.</EmptyState>}
    </Modal>
  );
}
