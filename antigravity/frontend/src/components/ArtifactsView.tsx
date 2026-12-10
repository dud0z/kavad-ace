import { useState } from "react";
import { Copy, Download, FileArchive, History } from "lucide-react";
import { artifactDownloadUrl, getApprovals, getArtifacts } from "../api";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { useToast } from "../context/toastContext";
import { useLoader } from "../hooks/useLoader";
import { JOB_LABEL } from "../lib/labels";
import { FilterBar, Alert, Badge, Button, Card, EmptyState, ExpandControl, SectionHeader } from "./ui";
import { formatBytes, formatTime } from "../lib/format";
import { inputClass, tbl } from "../lib/styles";
import { LoadFeedback } from "./LoadFeedback";
import { ToolVersionsDialog, type VersionTarget } from "./ToolVersionsDialog";
import { DataBadge } from "./DataBadge";

const APPROVAL_LABEL: Record<string, string> = {
  REPRESENTATIVE_STRUCTURE: "대표구조 승인",
  HOST_MAPPING: "숙주 수동 보정",
  CVV_SELECTION: "CVV 선택",
};

export function ArtifactsView({ onCollect }: { onCollect?: () => void } = {}) {
  const { run, dataVersion } = useRunWorkspace();
  const toast = useToast();
  const artifacts = useLoader(() => getArtifacts(run.id), [run.id, dataVersion]);
  const approvals = useLoader(() => getApprovals(run.id), [run.id, dataVersion]);
  const [typeFilter, setTypeFilter] = useState("");
  const [versionTarget, setVersionTarget] = useState<VersionTarget | null>(null);
  const [filterOptions, setFilterOptions] = useState(artifacts.data);

  // 갱신 뒤 사라진 유형을 계속 적용해 빈 목록으로 보이지 않게 한다.
  if (artifacts.data !== filterOptions) {
    setFilterOptions(artifacts.data);
    if (typeFilter && artifacts.data && artifacts.data.every((a) => a.type !== typeFilter)) setTypeFilter("");
  }

  const list = (artifacts.data ?? []).filter((a) => !typeFilter || a.type === typeFilter);
  const types = [...new Set((artifacts.data ?? []).map((a) => a.type))];

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.info("SHA-256 복사됨", text.slice(0, 16) + "…");
    } catch {
      toast.error("클립보드 복사 실패");
    }
  };

  const snap = run.profile_snapshot_json;
  return (
    // lg 이상: 산출물 표(왼쪽 2/3) | 스냅샷·이력(오른쪽 1/3), 각 영역 내부 스크롤
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 lg:h-full">
      <Card className="lg:col-span-2 flex flex-col p-3 md:p-3 lg:min-h-[480px]" expandTitle="산출물 목록">
        <SectionHeader compact divided title={`산출물 (${artifacts.data ? list.length : "—"})`}
          subtitle="모든 산출물은 Job 단위 디렉터리에 저장되며 다운로드 시 SHA-256 무결성을 검증합니다. 내보내기 제한 산출물은 내려받을 수 없습니다."
          actions={<ExpandControl />} />
        {/* 산출물이 있을 때만 유형 필터를 보여 준다. */}
        {(artifacts.data?.length ?? 0) > 0 && <FilterBar label="산출물 필터" className="mb-3 items-center">
          <label htmlFor="artifact-type" className="text-label-xs font-medium text-fg-subtle">유형</label>
          <select id="artifact-type" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} className={`${inputClass} h-8 px-2 text-label-xs`}>
            <option value="">전체 유형</option>
            {types.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </FilterBar>}
        <LoadFeedback resource={artifacts} label="산출물" />
        {list.length === 0 ? (!artifacts.loading && !artifacts.error && <EmptyState>
          <span className="block">{typeFilter ? "선택한 유형의 산출물이 없습니다." : "아직 생성된 산출물이 없습니다."}</span>
          {typeFilter ? <span className="block mt-3"><Button variant="tertiary" size="xs" onClick={() => setTypeFilter("")}>전체 유형 보기</Button></span>
            : onCollect && <span className="block mt-3"><Button variant="tertiary" size="xs" onClick={onCollect}>데이터 수집 보기</Button></span>}
        </EmptyState>) : (
          <div className={`${tbl.wrap} lg:flex-1 lg:min-h-0`} tabIndex={0} role="region" aria-label="산출물 목록 (스크롤)">
            <table className={tbl.table}>
              <caption className="sr-only">산출물 목록: 파일, 유형, 생성 작업, 크기, SHA-256, 생성 시각, 다운로드</caption>
              <thead className={`${tbl.thead} sticky top-0 z-10`}>
                <tr>
                  <th scope="col" className={tbl.th}>파일</th>
                  <th scope="col" className={tbl.th}>유형</th>
                  <th scope="col" className={tbl.th}>생성 작업</th>
                  <th scope="col" className={`${tbl.th} text-right`}>크기</th>
                  <th scope="col" className={tbl.th}>SHA-256</th>
                  <th scope="col" className={tbl.th}>생성 시각</th>
                  <th scope="col" className={tbl.th}><span className="sr-only">다운로드</span></th>
                </tr>
              </thead>
              <tbody>
                {list.map((a) => (
                  <tr key={a.id} className={`${tbl.tr} hover:bg-gray-5`}>
                    <td className={`${tbl.td} font-mono text-fg break-all min-w-[9rem]`}>{a.name}</td>
                    <td className={tbl.td}><Badge>{a.type}</Badge></td>
                    <td className={`${tbl.td} text-body-xs whitespace-nowrap`}>
                      {JOB_LABEL[a.job_type ?? ""] ?? a.job_type}
                      <button type="button" onClick={() => setVersionTarget({ kind: "job", id: a.job_id })}
                        aria-label={`작업 ${a.job_id} 도구 버전`} className="block font-mono text-primary-60 underline underline-offset-2 focus-inset rounded-sm">
                        {a.job_id}
                      </button>
                    </td>
                    <td className={`${tbl.td} text-right font-mono tabular-nums whitespace-nowrap`}>{formatBytes(a.size_bytes)}</td>
                    <td className={tbl.td}>
                      <button type="button" onClick={() => copy(a.sha256)} title={a.sha256} aria-label={`SHA-256 복사: ${a.sha256}`}
                        className="inline-flex items-center gap-1 h-8 px-1.5 -mx-1.5 rounded-sm font-mono text-body-xs text-fg-subtle hover:bg-gray-10 hover:text-fg whitespace-nowrap focus-inset">
                        {a.sha256.slice(0, 12)}… <Copy aria-hidden className="size-3.5" />
                      </button>
                    </td>
                    <td className={`${tbl.td} text-body-xs whitespace-nowrap`}>{formatTime(a.created_at)}</td>
                    <td className={`${tbl.td} text-right`}>
                      {a.restricted ? (
                        <DataBadge kind="restricted" title="GISAID 유래 자료에서 나온 산출물은 내려받을 수 없습니다 (SEC-05)." />
                      ) : (
                        <a href={artifactDownloadUrl(a.id)} aria-label={`${a.name} 다운로드`}
                          className="inline-flex items-center gap-1 h-8 px-2 rounded-sm text-label-sm text-link hover:bg-primary-5 underline-offset-2 hover:underline whitespace-nowrap focus-inset">
                          <Download aria-hidden className="size-4" /> 다운로드
                        </a>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="flex flex-col gap-4 lg:min-h-0">
        <Card className="flex flex-col lg:max-h-[55%] lg:min-h-0">
          <SectionHeader level={3} icon={<FileArchive />} title="이 분석의 저장된 설정" subtitle="분석 생성 시점의 프로파일 설정을 따로 저장한 기록(스냅샷)입니다. 이 회차의 모든 작업은 아래 고정값을 사용합니다."
            actions={<Button variant="tertiary" size="xs" onClick={() => setVersionTarget({ kind: "run", id: run.id })} aria-haspopup="dialog">도구 버전</Button>} />
          {/* 스크롤 영역에 포커스할 요소가 없으므로 영역 자체를 키보드로 스크롤할 수 있게 한다 */}
          <div className="relative lg:min-h-0 lg:overflow-auto focus-inset rounded-sm" tabIndex={0} role="region" aria-label="이 분석의 저장된 설정 값">
          <dl className="text-body-xs divide-y divide-line border-y border-line">
            {[
              ["프로파일", `${snap.name} (${snap.code})`],
              ["타겟 단백질", snap.target_protein],
              ["CVV 참조", `${snap.cvv_config?.name ?? "-"}${snap.cvv_config?.accession ? ` · ${snap.cvv_config.accession}` : ""}`],
              ["CVV 길이", snap.cvv_config?.sequence ? `${snap.cvv_config.sequence.length} aa` : "-"],
              ["NCBI 수집 규칙", JSON.stringify(snap.collection_rules ?? {})],
              ["구조 검색 규칙", JSON.stringify(snap.structure_rules ?? {})],
              ["분석 생성", formatTime(run.started_at)],
            ].map(([k, v]) => (
              <div key={k} className="grid grid-cols-1 sm:grid-cols-[110px_1fr] gap-x-3 gap-y-0.5 py-1.5">
                <dt className="font-medium text-fg-subtle">{k}</dt><dd className="min-w-0 text-fg break-words">{v}</dd>
              </div>
            ))}
          </dl>
          </div>
          {snap.cvv_config?.note && (
            <Alert tone="warning" className="mt-4 p-3 text-body-xs">{snap.cvv_config.note}</Alert>
          )}
        </Card>
        <Card className="flex flex-col lg:flex-1 lg:min-h-0">
          <SectionHeader level={3} icon={<History />} title="승인 · 보정 이력" subtitle="연구자 도메인 판단 기록 (선택자 · 시각 · 근거)" />
          <LoadFeedback resource={approvals} label="승인·보정 이력" />
          {(approvals.data ?? []).length === 0 ? (!approvals.loading && !approvals.error && <EmptyState>기록이 없습니다.</EmptyState>) : (
            <ul className="relative space-y-2 max-h-80 lg:max-h-none lg:flex-1 lg:min-h-0 overflow-y-auto focus-inset rounded-lg" tabIndex={0} aria-label="승인 · 보정 이력 목록">
              {(approvals.data ?? []).map((a) => (
                <li key={a.id} className="p-3 rounded-lg border border-line bg-surface-subtle text-body-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-label-sm font-bold text-fg">{APPROVAL_LABEL[a.approval_type] ?? a.approval_type} · <span className="font-mono">{a.object_id}</span></span>
                    <Badge tone={a.decision === "APPROVED" ? "success" : "gray"}>{a.decision}</Badge>
                  </div>
                  {a.comment && <p className="text-fg-subtle mt-1">{a.comment}</p>}
                  <p className="text-fg-muted mt-1">{a.user_name} · {formatTime(a.created_at)}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>

      </div>
      {versionTarget && <ToolVersionsDialog target={versionTarget} onClose={() => setVersionTarget(null)} />}
    </div>
  );
}
