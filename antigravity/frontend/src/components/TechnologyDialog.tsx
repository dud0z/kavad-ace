import { useContext, useState } from "react";
import { getPlatformVersions } from "../api";
import { AuthContext } from "../context/authContext";
import { useLoader } from "../hooks/useLoader";
import { formatTime } from "../lib/format";
import { tbl } from "../lib/styles";
import { LoadFeedback } from "./LoadFeedback";
import { Modal, TabPanel, Tabs } from "./ui";

const SERVER_TOOLS: Record<string, [string, string]> = {
  Python: ["Python", "API 실행 환경"],
  fastapi: ["FastAPI", "API 라우팅"],
  uvicorn: ["Uvicorn", "ASGI 서버"],
  sqlalchemy: ["SQLAlchemy", "데이터베이스 연결·ORM"],
  pydantic: ["Pydantic", "요청·응답 데이터 검증"],
  celery: ["Celery", "비동기 작업 큐"],
  psycopg: ["Psycopg", "PostgreSQL 드라이버"],
  redis: ["redis-py", "Redis 연결 클라이언트"],
  postgresql: ["PostgreSQL", "연결된 데이터베이스 서버"],
  sqlite: ["SQLite", "연결된 테스트 데이터베이스"],
  biopython: ["Biopython", "생물정보 파일 처리"],
  mhcflurry: ["MHCflurry", "결합 예측 라이브러리"],
  colabfold: ["ColabFold", "구조 예측 라이브러리"],
  openmm: ["OpenMM", "분자동역학(MD) 라이브러리"],
  pdbfixer: ["PDBFixer", "구조 파일 전처리"],
  mdtraj: ["MDTraj", "궤적 지표 계산"],
};

function VersionTable({ rows, label }: { rows: { name: string; purpose: string; version: string }[]; label: string }) {
  return <div className={`${tbl.wrap} max-h-[50dvh] focus-inset`} tabIndex={0} role="region" aria-label={label}>
    <table className={tbl.table}>
      <caption className="sr-only">{label}</caption>
      <thead className={`${tbl.thead} sticky top-0 bg-surface`}><tr>
        <th scope="col" className={tbl.th}>기술</th><th scope="col" className={tbl.th}>버전</th><th scope="col" className={tbl.th}>용도</th>
      </tr></thead>
      <tbody>{rows.map(row => <tr key={row.name} className={tbl.tr}>
        <th scope="row" className={`${tbl.td} font-medium`}>{row.name}</th>
        <td className={`${tbl.td} font-mono tabular-nums`}>{row.version}</td>
        <td className={`${tbl.td} text-body-xs`}>{row.purpose}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

/** 현재 화면의 빌드 정보와 현재 API 환경을 구분해 보여준다. */
export function TechnologyDialog({ onClose }: { onClose: () => void }) {
  const auth = useContext(AuthContext);
  const [tab, setTab] = useState<"frontend" | "server">("frontend");
  const server = useLoader(getPlatformVersions, [auth?.user.id], { autoLoad: Boolean(auth), keepPreviousData: false });
  return <Modal title={<span className="inline-flex flex-wrap items-baseline gap-x-3 gap-y-1">
    <span>기술 스택 · 버전</span>{" "}
    {server.data && <span className="whitespace-nowrap text-label-md font-medium text-fg-subtle">{`v${server.data.application_version}`}</span>}
  </span>} onClose={onClose}>
    <Tabs items={[{ key: "frontend", label: "화면 · 빌드" }, { key: "server", label: "서버 · 분석 도구" }]}
      value={tab} onChange={setTab} label="기술 스택 범위" idPrefix="technology" />
    <TabPanel idPrefix="technology" tabKey={tab}>
      {tab === "frontend" ? <>
        <p className="mb-3 text-body-xs text-fg-subtle">이 화면을 빌드할 때 설치된 버전 · {formatTime(__FRONTEND_VERSIONS__.built_at)}</p>
        <VersionTable label="프론트엔드 기술 스택 버전" rows={__FRONTEND_VERSIONS__.tools} />
      </> : auth ? <>
        <LoadFeedback resource={server} label="서버 기술 스택" />
        {server.data && <>
          <p className="mb-3 text-body-xs text-fg-subtle">현재 API 서버 설치 정보 · {formatTime(server.data.checked_at)}{server.data.adapter_mode === "mock" ? " · 샘플 환경" : ""}</p>
          <VersionTable label="서버 기술 스택 버전" rows={server.data.tools.map(tool => ({
            name: SERVER_TOOLS[tool.name]?.[0] ?? tool.name,
            purpose: SERVER_TOOLS[tool.name]?.[1] ?? "서버 구성 요소",
            version: tool.status === "NOT_INSTALLED" ? "미설치" : tool.version ?? "미확인",
          }))} />
          <p className="mt-3 text-body-xs text-fg-subtle">작업 당시 워커·외부 실행 도구의 버전은 각 분석의 산출물·이력에서 확인하세요. 별도 Redis 서버·nginx·Docker의 버전은 이 API에서 조회하지 않습니다.</p>
        </>}
      </> : <p className="py-5 text-body-sm text-fg-subtle">로그인하면 현재 API 서버의 설치 버전도 확인할 수 있습니다.</p>}
    </TabPanel>
  </Modal>;
}
