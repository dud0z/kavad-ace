import { useMemo, useState } from "react";
import { Cpu, Download, FileText, Play } from "lucide-react";
import { artifactDownloadUrl, getMdResult, getPredictedStructure, triggerStructurePrediction } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { useLoader } from "../../hooks/useLoader";
import { useResidueTable } from "../../hooks/useResidueTable";
import { useSharedResidueSelection } from "../../hooks/useSharedResidueSelection";
import { errorText } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { cn } from "../../lib/cn";
import { filterBarClass, inputClass, labelTextClass, tbl, textareaClass } from "../../lib/styles";
import { PLDDT_BANDS, plddtBand, type PlddtBand } from "../../lib/plddt";
import { matchesResidueQuery, residueLabel, residueRowKey, rowResidueId } from "../../lib/residue-selection";
import { ProteinViewer3D } from "../step2/ProteinViewer3D";
import { Badge, Button, Card, EmptyState, ExpandControl, HelpTooltip, LinkButton, Modal, ToggleChip } from "../ui";
import { LoadFeedback } from "../LoadFeedback";
import { ActiveJobNotice } from "../JobWaitNotice";
import { ResidueSelectionBar } from "../ResidueSelectionBar";
import { ExternalStructureIO } from "./ExternalStructureIO";

import { aminoAcidLabel, coordinateKey, mdCoordinateKey } from "../../lib/md";
import { RunSetupButton } from "../RunSetupButton";
import { DataBadge } from "../DataBadge";

const SOURCES = [
  { id: "representative_chain", label: "대표 체인" },
  { id: "profile_cvv", label: "기준 (CVV)" },
  { id: "consensus", label: "MSA 합의" },
  { id: "custom", label: "직접 입력" },
] as const;

type SourceId = (typeof SOURCES)[number]["id"];
type ScoreSort = "position" | "scoreDesc" | "scoreAsc" | "gradeDesc" | "gradeAsc";

export function Step3PredictView() {
  const { run, summary, dataVersion, jobs, refresh } = useRunWorkspace();
  const toast = useToast();

  const pred = useLoader(() => getPredictedStructure(run.id), [run.id, dataVersion]);
  const md = useLoader(() => getMdResult(run.id), [run.id, dataVersion]);
  const [chosenSource, setSource] = useState<SourceId | null>(null);
  const [customSeq, setCustomSeq] = useState("");
  const [numModels, setNumModels] = useState(3);
  const [numRecycles, setNumRecycles] = useState(3);
  const [submitting, setSubmitting] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const [exchangeOpen, setExchangeOpen] = useState(false);
  const [bandFilter, setBandFilter] = useState<"all" | PlddtBand["key"]>("all");
  const [residueQuery, setResidueQuery] = useState("");
  const [scoreSort, setScoreSort] = useState<ScoreSort>("position");

  const running = jobs.some(
    (j) => j.job_type === "STRUCTURE_PREDICT" && isActiveJobStatus(j.status),
  );
  const queued = jobs.some((j) => j.job_type === "STRUCTURE_PREDICT" && j.status === "QUEUED");
  const hasReference = Boolean(run.profile_snapshot_json.cvv_config?.sequence?.trim());
  const hasRepresentative = Boolean(summary?.structures.representative?.extracted);
  const source = chosenSource ?? (hasRepresentative || hasReference ? "representative_chain" : "custom");
  const sourceNotice = source === "representative_chain" && !hasRepresentative
    ? hasReference ? "대표 체인이 없어 기준(CVV)이 사용됩니다." : "대표 체인 또는 기준(CVV)이 필요합니다."
    : source === "profile_cvv" && !hasReference ? "이 분석에는 기준(CVV)이 등록되어 있지 않습니다." : null;
  const sourceUnavailable = (source === "representative_chain" && !hasRepresentative && !hasReference)
    || (source === "profile_cvv" && !hasReference)
    || (source === "custom" && customSeq.trim().length < 10);

  const handleSubmit = async () => {
    setSubmitting(true);
    try {
      const res = await triggerStructurePrediction(run.id, {
        sequence_source: source,
        custom_sequence: source === "custom" ? customSeq : undefined,
        num_models: numModels,
        num_recycles: numRecycles,
      });
      toast.info("구조 예측 작업이 등록되었습니다", res.job_id);
      await refresh();
      await pred.reload();
      setSetupOpen(false);
    } catch (err) {
      toast.error("구조 예측 요청 실패", errorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  const pData = pred.data;
  const scores = useMemo(() => pData?.plddt_scores ?? [], [pData]);
  const scoreRows = useMemo(() => {
    const coords = pData?.plddt_coordinates;
    if (coords && coords.length > 0) {
      return coords.map((item) => ({
        pos: item.residue_number,
        chain_id: item.chain,
        insertion_code: item.insertion_code ?? "",
        residue: item.residue ?? null,
        score: item.plddt,
        band: plddtBand(item.plddt),
      }));
    }
    return scores.map((score, idx) => ({
      pos: idx + 1,
      chain_id: null,
      insertion_code: "",
      residue: null,
      score,
      band: plddtBand(score),
    }));
  }, [pData, scores]);

  // 신뢰도 구간별 잔기 수 (표 전체를 훑지 않고도 품질을 한눈에 보도록)
  const bandCounts = useMemo(() => {
    const counts = new Map(PLDDT_BANDS.map((b) => [b.key, 0]));
    for (const row of scoreRows) {
      counts.set(row.band.key, (counts.get(row.band.key) ?? 0) + 1);
    }
    return PLDDT_BANDS.map((b) => ({ ...b, count: counts.get(b.key) ?? 0 }));
  }, [scoreRows]);

  const visibleScores = useMemo(() => {
    const rows = scoreRows.filter((row) =>
      (bandFilter === "all" || row.band.key === bandFilter) && matchesResidueQuery(row, residueQuery),
    );
    const gradeIndex = (key: PlddtBand["key"]) => PLDDT_BANDS.findIndex((band) => band.key === key);
    if (scoreSort === "scoreDesc") rows.sort((a, b) => b.score - a.score || a.pos - b.pos);
    if (scoreSort === "scoreAsc") rows.sort((a, b) => a.score - b.score || a.pos - b.pos);
    if (scoreSort === "gradeDesc") rows.sort((a, b) => gradeIndex(a.band.key) - gradeIndex(b.band.key) || a.pos - b.pos);
    if (scoreSort === "gradeAsc") rows.sort((a, b) => gradeIndex(b.band.key) - gradeIndex(a.band.key) || a.pos - b.pos);
    return rows;
  }, [scoreRows, bandFilter, residueQuery, scoreSort]);

  const shared = useSharedResidueSelection(pData?.structure_id);
  const table = useResidueTable(scoreRows, visibleScores, `${run.id}:${pData?.structure_id ?? "none"}`, shared);
  const { tableRef, selectedButtonRef } = table;
  const linkedMd = md.data?.job_id === summary?.md?.result_job_id && md.data?.structure_source === "predicted"
    && md.data.structure_id === pData?.structure_id ? md.data : null;
  const rmsf = new Map(linkedMd?.rmsf_per_residue.map(row => [mdCoordinateKey(row), row.rmsf_angstrom]));


  const predictionControls = (
    <section aria-labelledby="step3-title" className={cn("flex flex-wrap items-center justify-between gap-2 bg-surface px-3 py-2", pData ? "rounded-lg border border-line" : "border-b border-line")}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="step3-title" className="text-heading-xs font-bold text-fg-bolder">{pData?.prediction_method ?? "ColabFold"} 구조 예측</h2>
        {pData?.is_mock && <span className="inline-flex items-center gap-1">
          <DataBadge kind="sample" />
          <HelpTooltip compact label="예측 구조 데이터 출처" content={pData.source_url ? "이 구조는 공개 예측 결과 fixture입니다. 이 환경에서 예측 도구를 실행한 결과가 아닙니다." : "이 구조는 녹화된 fixture에서 가져온 예시입니다. 실제 ColabFold 실행 결과가 아닙니다."} />
        </span>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="tertiary" size="xs" aria-haspopup="dialog" onClick={() => setExchangeOpen(true)}>Colab 입력·결과</Button>
        {pData?.source_url && <a href={pData.source_url} target="_blank" rel="noopener noreferrer" className="text-label-xs text-link underline">공개 결과 출처<span className="sr-only"> (새 창)</span></a>}
        {pData?.pdb_artifact_id && <LinkButton href={artifactDownloadUrl(pData.pdb_artifact_id)} size="xs" icon={<Download />}>구조 PDB</LinkButton>}
        {pData?.scores_artifact_id && <LinkButton href={artifactDownloadUrl(pData.scores_artifact_id)} size="xs" icon={<FileText />}>점수 JSON</LinkButton>}
        <RunSetupButton label="예측 설정·실행" onClick={() => setSetupOpen(true)}
          activeLabel={queued ? "예측 대기 중" : running ? "예측 실행 중" : null}
          emphasized={!pData && !pred.loading && !pred.error} />
      </div>
    </section>
  );
  const predictionMetrics = (
    pData && <Card className="min-w-0 p-3 md:p-3">
      <h3 className="sr-only">신뢰도 지표 요약</h3>
      <dl className="grid grid-cols-3 gap-2">
        {[
          { label: "평균 pLDDT", value: pData.mean_plddt?.toFixed(1) ?? "-", hint: "0~100, 높을수록 신뢰" },
          { label: "pTM 점수", value: pData.ptm?.toFixed(2) ?? "미확인", hint: "0~1, 전체 접힘 정확도" },
          { label: "총 잔기 수", value: String(pData.num_residues ?? "-"), hint: "아미노산 개수" },
        ].map((t) => <div key={t.label} className="flex flex-wrap items-center justify-between gap-1 border-r border-line pr-2 last:border-0 last:pr-0">
          <dt className="flex items-center gap-1 text-label-xs text-fg-subtle">{t.label}<HelpTooltip compact label={t.label} content={t.hint} /></dt>
          <dd className="text-heading-xs font-mono font-bold text-fg-bolder tabular-nums">{t.value}</dd>
        </div>)}
      </dl>
    </Card>
  );

  return (
    <div className="flex flex-col gap-3 lg:h-full lg:min-h-0">
      {exchangeOpen && <ExternalStructureIO runId={run.id} onClose={() => setExchangeOpen(false)} onImported={async () => { await refresh(); await pred.reload(); }} />}
      {setupOpen && <Modal title="구조 예측 설정·실행" size="lg" onClose={() => setSetupOpen(false)}>
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
          <fieldset className="min-w-0">
            <legend className="flex items-center gap-1 text-label-sm font-medium text-fg">
              대상 서열
              <HelpTooltip label="대상 서열" content="선택한 입력의 저장된 레코드를 사용합니다. 대표 체인이나 MSA 합의 결과를 사용할 수 없으면 서버는 등록된 기준(CVV)으로 대체합니다. 직접 입력은 10자 이상이어야 합니다." />
            </legend>
            <div className="flex flex-wrap items-center gap-1.5 min-h-10">
              {SOURCES.map((opt) => (
                <ToggleChip key={opt.id} pressed={source === opt.id} onClick={() => setSource(opt.id)}>
                  {opt.label}
                </ToggleChip>
              ))}
            </div>
            {sourceNotice && <p id="s3-source-notice" role="status" className="mt-1 text-body-xs text-fg-warning">{sourceNotice}</p>}
          </fieldset>

          <div className="w-28">
            <label htmlFor="s3-models" className={labelTextClass}>
              모델 수 <span className="font-normal text-fg-muted">(1~5)</span>
            </label>
            <input id="s3-models" type="number" min={1} max={5} value={numModels}
              onChange={(e) => setNumModels(Math.max(1, Math.min(5, Number(e.target.value) || 1)))}
              className={`${inputClass} w-full font-mono`} />
          </div>

          <div className="w-28">
            <label htmlFor="s3-recycles" className={labelTextClass}>
              Recycles <span className="font-normal text-fg-muted">(1~6)</span>
            </label>
            <input id="s3-recycles" type="number" min={1} max={6} value={numRecycles}
              onChange={(e) => setNumRecycles(Math.max(1, Math.min(6, Number(e.target.value) || 1)))}
              className={`${inputClass} w-full font-mono`} />
          </div>

          <Button onClick={handleSubmit} busy={submitting || running} icon={<Play />}
            disabled={sourceUnavailable} aria-describedby={sourceNotice ? "s3-source-notice" : undefined} className="ml-auto">
            {queued ? "예측 대기 중…" : running ? "예측 실행 중…" : "ColabFold 예측 실행"}
          </Button>
          <ActiveJobNotice jobType="STRUCTURE_PREDICT" className="basis-full" />

          {source === "custom" && (
            <div className="basis-full">
              <label htmlFor="s3-custom-seq" className={labelTextClass}>
                아미노산 서열 직접 입력 <span className="font-normal text-fg-muted">(공백·줄바꿈 자동 제거, 10자 이상)</span>
              </label>
              <textarea id="s3-custom-seq" rows={2} value={customSeq}
                onChange={(e) => setCustomSeq(e.target.value.toUpperCase().replace(/\s+/g, ""))}
                placeholder="공개 단백질의 아미노산 서열을 입력하세요."
                className={`${textareaClass} w-full font-mono resize-y`} />
            </div>
          )}
        </div>
      </Modal>}

      {pData ? (
        <>
          <LoadFeedback resource={pred} label="저장된 구조 결과" />
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 lg:flex-1 lg:min-h-[540px]">
            {/* 3D 뷰어 (pLDDT 컬러링) */}
            <div className="lg:col-span-7 flex flex-col gap-2 min-w-0 lg:min-h-0">
              {predictionControls}
              <div className="flex-1 min-h-[360px]">
                {pData.structure_id ? (
                  <ProteinViewer3D structureId={pData.structure_id} pdbId={`PRED-${run.id}`} format="pdb"
                    colorByPlddt selectedResidueId={table.id} hoveredResidueId={table.hoveredId}
                    highlightResidueIds={table.id ? [table.id] : []} onResidueSelect={table.selectFromViewer}
                    height="100%" />
                ) : (
                  <div className="h-full rounded-xl border border-dashed border-line-strong bg-surface flex items-center justify-center text-body-sm text-fg-subtle">
                    구조 파일을 불러오는 중입니다…
                  </div>
                )}
              </div>

              <ResidueSelectionBar
                id={table.id}
                hasRow={Boolean(table.row)}
                hidden={Boolean(table.row && !table.isVisible)}
                notice={table.notice}
                onReveal={() => table.revealRow(() => { setBandFilter("all"); setResidueQuery(""); })}
                onClear={table.clear}
              />

              {/* pLDDT 범례 겸 구간별 분포 — 색은 3D 뷰어와 같은 값(lib/plddt)을 쓴다 */}
              <Card className="shrink-0 rounded-lg px-3 py-2 md:px-3 md:py-2">
                <h3 className="text-label-xs font-bold text-fg-bolder mb-1.5">
                  신뢰도(pLDDT) 구간 {scoreRows.length > 0 && <span className="font-normal text-fg-muted">· 잔기 {scoreRows.length.toLocaleString()}개 기준</span>}
                </h3>
                <ul className="grid grid-cols-2 xl:grid-cols-4 gap-x-4 gap-y-1.5 text-body-xs">
                  {bandCounts.map((b) => {
                    const pct = scoreRows.length ? (b.count / scoreRows.length) * 100 : 0;
                    return (
                      <li key={b.key} className="min-w-0">
                        <span className="flex items-center gap-1.5">
                          <span aria-hidden className="size-3 shrink-0 rounded-xs border border-line-strong" style={{ backgroundColor: b.color }} />
                          <span className="text-fg truncate">{b.label}</span>
                          <span className="text-fg-muted font-mono shrink-0">{b.range}</span>
                        </span>
                        {scoreRows.length > 0 && (
                          <span className="flex items-center gap-1.5 mt-0.5">
                            <span aria-hidden className="h-1.5 flex-1 rounded-xs bg-gray-10 overflow-hidden">
                              <span className="block h-full rounded-xs" style={{ width: `${pct}%`, backgroundColor: b.color }} />
                            </span>
                            <span className="font-mono tabular-nums text-fg whitespace-nowrap">
                              {b.count}<span className="text-fg-muted"> ({pct.toFixed(0)}%)</span>
                            </span>
                          </span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </Card>
            </div>

            {/* 우측 지표와 표를 위에서부터 쌓아 왼쪽 설정 옆의 공간을 채운다. */}
            <div className="lg:col-span-5 flex flex-col gap-3 min-w-0 lg:min-h-0">
              {predictionMetrics}
              <Card className="flex flex-col flex-1 min-h-[420px] p-3 md:p-3" expandTitle="잔기별 pLDDT 표">
                <div className="shrink-0 flex items-center justify-between gap-2 border-b border-line pb-2">
                  <div className="flex items-center gap-1">
                    <h3 className="text-heading-xs font-bold text-fg-bolder">잔기별 pLDDT</h3>
                    <HelpTooltip compact label="잔기별 pLDDT 표 조작" content="위치 버튼·3D 잔기를 선택해 연결합니다. 표에서는 ↑↓·Home·End로 이동하며, 선택 부위 보기로 시점을 이동합니다. 등급 필터와 위치 검색은 선택을 유지합니다." />
                  </div>
                  <div className="flex items-center gap-2">
                    <ExpandControl />
                  </div>
                </div>

                {scoreRows.length > 0 ? (
                  <>
                  <div role="group" aria-label="pLDDT 표 필터·정렬" className={cn(filterBarClass, "my-2 items-center")}>
                    <div className="flex items-center gap-2">
                      <label htmlFor="s3-grade-filter" className="text-label-xs font-medium text-fg-subtle">신뢰도 등급</label>
                      <select id="s3-grade-filter" value={bandFilter}
                        onChange={(e) => setBandFilter(e.target.value as "all" | PlddtBand["key"])}
                        className={cn(inputClass, "h-8 px-2 text-label-xs")}>
                        <option value="all">전체 등급</option>
                        {bandCounts.map((band) => (
                          <option key={band.key} value={band.key}>{band.label} ({band.count})</option>
                        ))}
                      </select>
                    </div>
                    <div className="flex items-center gap-2">
                      <label htmlFor="s3-residue-search" className="text-label-xs font-medium text-fg-subtle">위치 검색</label>
                      <input id="s3-residue-search" type="search" value={residueQuery}
                        onChange={(e) => setResidueQuery(e.target.value)}
                        placeholder="예: A:42"
                        className={cn(inputClass, "h-8 w-28 px-2 text-label-xs font-mono")} />
                    </div>
                    <div className="flex items-center gap-2">
                      <label htmlFor="s3-score-sort" className="text-label-xs font-medium text-fg-subtle">정렬</label>
                      <select id="s3-score-sort" value={scoreSort} onChange={(e) => setScoreSort(e.target.value as ScoreSort)}
                        className={cn(inputClass, "h-8 px-2 text-label-xs")}>
                        <option value="position">잔기 위치순</option>
                        <option value="scoreDesc">점수 높은순</option>
                        <option value="scoreAsc">점수 낮은순</option>
                        <option value="gradeDesc">등급 높은순</option>
                        <option value="gradeAsc">등급 낮은순</option>
                      </select>
                    </div>
                    <span className="ml-auto text-body-xs text-fg-subtle" aria-live="polite">{visibleScores.length.toLocaleString()} / {scoreRows.length.toLocaleString()}개 표시</span>
                  </div>
                  {linkedMd && (linkedMd.is_mock || linkedMd.is_placeholder) && <p className="mb-2 text-body-xs text-fg-warning">RMSF: {linkedMd.is_placeholder ? "자리표시자" : "Mock"} 합성 데이터 · 안정성 판단에 사용하지 마세요.</p>}
                  <div ref={tableRef} className={`${tbl.wrap} flex-1 min-h-0 max-h-[55vh] lg:max-h-none`} tabIndex={0} role="region" aria-label="잔기별 pLDDT 점수 (스크롤)">
                    <table className={tbl.table}>
                      <caption className="sr-only">잔기 위치별 pLDDT 점수, 신뢰도 등급과 신뢰도 구간</caption>
                      <thead className={`${tbl.thead} sticky top-0 z-10`}>
                        <tr>
                          <th scope="col" className={`${tbl.th} w-24`}>위치</th>
                          <th scope="col" className={tbl.th}>잔기</th>
                          <th scope="col" className={`${tbl.th} text-right w-24`}>pLDDT</th>
                          {linkedMd && <th scope="col" className={`${tbl.th} text-right`}>RMSF (Å)</th>}
                          <th scope="col" className={tbl.th}>등급</th>
                          <th scope="col" className={tbl.th}>신뢰도 구간</th>
                        </tr>
                      </thead>
                      <tbody>
                        {visibleScores.map((row) => {
                          const key = residueRowKey(row);
                          const isSelected = table.key === key;
                          const id = rowResidueId(row);
                          return (
                            <tr key={key}
                              onClick={event => { if (!(event.target as HTMLElement).closest("button, a")) table.selectRow(row, false); }}
                              onMouseEnter={() => table.setHovered(id)}
                              onMouseLeave={() => table.setHovered(null)}
                              className={`cursor-pointer ${tbl.tr} ${isSelected ? "bg-primary-5" : "hover:bg-gray-5"}`}>
                              <td className={`${tbl.td} py-1.5`}>
                                <button type="button" aria-pressed={isSelected}
                                  ref={isSelected ? selectedButtonRef : undefined}
                                  tabIndex={table.tabIndex(row)}
                                  onClick={() => table.selectRow(row)}
                                  onKeyDown={(e) => table.onKeyDown(e, row)}
                                  aria-label={`${id ? residueLabel(id) : `체인 미상 · 잔기 ${row.pos}`}${isSelected ? " 선택 해제" : " 선택"}`}
                                  className={`inline-flex h-7 min-w-9 items-center justify-center rounded-sm px-1.5 font-mono font-bold tabular-nums focus-inset ${
                                    isSelected ? "bg-primary-50 text-white" : "text-fg hover:bg-gray-10"}`}>
                                  {row.chain_id == null ? `?` : row.chain_id || "∅"}:{row.pos}{row.insertion_code ?? ""}
                                </button>
                              </td>
                              <td className={`${tbl.td} whitespace-nowrap font-mono`}>{aminoAcidLabel(row.residue)}</td>
                              <td className={`${tbl.td} py-1.5 font-mono tabular-nums text-right`}>{row.score.toFixed(1)}</td>
                              {linkedMd && <td className={`${tbl.td} text-right font-mono`}>{row.chain_id != null ? rmsf.get(coordinateKey(row.chain_id, row.pos, row.insertion_code))?.toFixed(2) ?? "—" : "—"}</td>}
                              <td className={`${tbl.td} py-1.5`}><Badge tone={row.band.tone}>{row.band.label}</Badge></td>
                              <td className={`${tbl.td} py-1.5 text-body-xs whitespace-nowrap`}>{row.band.range}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    {visibleScores.length === 0 && <EmptyState>선택한 등급에 해당하는 잔기가 없습니다.</EmptyState>}
                  </div>
                  </>
                ) : (
                  <EmptyState>잔기별 점수 파일이 없어 표를 표시할 수 없습니다.</EmptyState>
                )}
              </Card>
            </div>
          </div>
        </>
      ) : (
        <Card className="!p-0 overflow-hidden">
          {predictionControls}
          <div className="p-4">
            <LoadFeedback resource={pred} label="저장된 구조 결과" />
            {!pred.loading && !pred.error && <div className="flex min-h-[240px] flex-col items-center justify-center gap-3 px-3 py-8 text-center">
              <Cpu aria-hidden className="size-10 text-fg-muted" />
              <div className="flex flex-wrap justify-center items-center gap-1">
                <h3 className="text-heading-sm font-bold text-fg-bolder">아직 예측된 3D 구조가 없습니다</h3>
                <HelpTooltip label="예측 결과 표시" content="결과가 저장되면 3D 구조와 점수를 표시합니다. 작업의 실행 상태와 오류는 모듈 메뉴의 작업 목록에서 확인할 수 있습니다. 이 화면을 여는 것만으로 작업이 실행되지는 않습니다." />
              </div>
              <p className="text-body-sm text-fg-subtle">저장된 결과가 생기면 구조와 신뢰도 지표를 이곳에서 확인할 수 있습니다.</p>
              {running && <ActiveJobNotice jobType="STRUCTURE_PREDICT" />}
            </div>}
          </div>
        </Card>
      )}
    </div>
  );
}
