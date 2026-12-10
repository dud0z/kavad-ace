import { useMemo, useState } from "react";
import {
  Download, FileSpreadsheet, Filter, Flame, Play, ShieldAlert, Upload,
} from "lucide-react";
import {
  commitDiscoTope, getIntegratedEpitopes, getPredictedStructure, getRepresentativeStructure, triggerBCellPrediction, triggerTCellPrediction, uploadDiscoTope,
} from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { useLoader } from "../../hooks/useLoader";
import { useResidueTable } from "../../hooks/useResidueTable";
import { useSharedResidueSelection } from "../../hooks/useSharedResidueSelection";
import { errorText } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { cn } from "../../lib/cn";
import { inputClass, labelTextClass, tbl, textareaClass } from "../../lib/styles";
import { PLDDT_BANDS, plddtBand, type PlddtBand } from "../../lib/plddt";
import { matchesResidueQuery, residueLabel, residueRowKey, rowResidueId, type ResidueId } from "../../lib/residue-selection";
import type { DiscoTopeUploadReport, IntegratedEpitopeRow } from "../../types";
import { ProteinViewer3D } from "../step2/ProteinViewer3D";
import { Alert, Badge, Button, Card, EmptyState, ExpandControl, FileInput, HelpTooltip, Modal, SectionHeader, ToggleChip } from "../ui";
import { LoadFeedback } from "../LoadFeedback";
import { ActiveJobNotice } from "../JobWaitNotice";
import { ResidueSelectionBar } from "../ResidueSelectionBar";
import type { EpitopeFilter } from "../../lib/workspaceRoute";
import { downloadCsv } from "../../lib/csv";
import { RunSetupButton } from "../RunSetupButton";
import { DataBadge } from "../DataBadge";

const EPITOPE_COLUMN_GROUPS = [
  { key: "bcell", label: "B-cell 지표" }, { key: "tcell", label: "T-cell 상세" },
  { key: "structure", label: "구조·노출" }, { key: "dynamics", label: "분자동역학(MD)" },
] as const;
type ColumnGroup = (typeof EPITOPE_COLUMN_GROUPS)[number]["key"];

const DEFAULT_ALLELES = ["HLA-A*02:01", "HLA-A*24:02", "HLA-B*40:01", "HLA-A*01:01", "HLA-B*07:02"];

/**
 * DiscoTope 점수 판정 임계값의 초기값.
 * 적정 컷오프는 DiscoTope 출력 종류(raw/calibrated)와 분석 목적에 따라 달라지는
 * **연구자의 판단 사항**이다. 여기서는 기존 동작과 같은 초기값만 제공하고,
 * 업로드 결과(통과 잔기 수)를 바로 보여 주어 조정할 수 있게 한다.
 */
const DISCOTOPE_INITIAL_THRESHOLD = 0.25;

type BcellSource = "predicted" | "representative";
type TcellSource = "profile_cvv" | "representative_chain" | "custom";
type FilterMode = EpitopeFilter;
type EpitopeSort = "position" | "bcellDesc" | "rsaDesc" | "affinityAsc" | "plddtDesc" | "plddtAsc" | "rmsfAsc" | "rmsfDesc";

function compareOptionalNumber(a: number | null | undefined, b: number | null | undefined, descending = false) {
  if (a == null) return b == null ? 0 : 1;
  if (b == null) return -1;
  return descending ? b - a : a - b;
}

/** 표면 노출(RSA) 판정 기준 */
const SURFACE_RSA = 0.2;

export function Step4EpitopeView({ onNavigate, initialFilter = "all", onFilterChange }: { onNavigate?: (tab: "step2" | "step3") => void; initialFilter?: EpitopeFilter; onFilterChange?: (filter: EpitopeFilter) => void } = {}) {
  const { run, summary, dataVersion, jobs, refresh, maxUploadMb } = useRunWorkspace();
  const toast = useToast();
  const [columns, setColumns] = useState(() => Object.fromEntries(EPITOPE_COLUMN_GROUPS.map(group => [group.key, true])) as Record<ColumnGroup, boolean>);

  const epitopes = useLoader(() => getIntegratedEpitopes(run.id), [run.id, dataVersion]);
  const repStruct = useLoader(() => getRepresentativeStructure(run.id), [run.id, dataVersion]);
  const predStruct = useLoader(() => getPredictedStructure(run.id), [run.id, dataVersion]);

  // B-cell(DiscoTope) 내장 예측 및 예비 CSV 업로드 상태
  const [chosenBcellSource, setBcellSource] = useState<BcellSource | null>(null);
  const [bcellSubmitting, setBcellSubmitting] = useState(false);
  const [bcellFile, setBcellFile] = useState<File | null>(null);
  const [bcellThresholdInput, setBcellThreshold] = useState(String(DISCOTOPE_INITIAL_THRESHOLD));
  const bcellThreshold = bcellThresholdInput.trim() ? Number(bcellThresholdInput) : NaN;
  const [bcellReport, setBcellReport] = useState<DiscoTopeUploadReport | null>(null);
  const [replaceBcell, setReplaceBcell] = useState(false);
  const [bcellUploading, setBcellUploading] = useState(false);

  // T-cell 예측 파라미터
  const [chosenTcellSource, setTcellSource] = useState<TcellSource | null>(null);
  const hasCvv = Boolean(run.profile_snapshot_json.cvv_config?.sequence?.trim());
  const hasPredicted = Boolean(predStruct.data?.structure_id || summary?.prediction?.status === "SUCCEEDED");
  const hasRepresentative = Boolean(summary?.structures.representative?.extracted);
  const bcellSource: BcellSource = chosenBcellSource ?? (hasPredicted ? "predicted" : hasRepresentative ? "representative" : "predicted");
  const tcellSource = chosenTcellSource ?? (hasCvv ? "profile_cvv" : hasRepresentative ? "representative_chain" : "custom");
  const [customSeq, setCustomSeq] = useState("");
  const [selectedAlleles, setSelectedAlleles] = useState<string[]>(DEFAULT_ALLELES.slice(0, 3));
  const [peptideLength, setPeptideLength] = useState(9);
  const [affinityInput, setAffinityThreshold] = useState("500");
  const affinityThreshold = affinityInput.trim() ? Number(affinityInput) : NaN;
  const [customAlleles, setCustomAlleles] = useState<string[]>([]);
  const [alleleInput, setAlleleInput] = useState("");
  const [alleleError, setAlleleError] = useState("");
  const [surfaceInput, setSurfaceInput] = useState(String(SURFACE_RSA));
  const surfaceRsa = surfaceInput.trim() ? Number(surfaceInput) : NaN;
  const [rmsfMin, setRmsfMin] = useState("");
  const [rmsfMax, setRmsfMax] = useState("");
  const validRmsf = [rmsfMin, rmsfMax].every(value => value === "" || Number.isFinite(Number(value)) && Number(value) >= 0)
    && (!rmsfMin || !rmsfMax || Number(rmsfMin) <= Number(rmsfMax));
  const validSurface = Number.isFinite(surfaceRsa) && surfaceRsa >= 0 && surfaceRsa <= 1;
  const [tcellSubmitting, setTcellSubmitting] = useState(false);

  // 표 필터·선택
  const [filterMode, setFilterState] = useState<FilterMode>(initialFilter);
  const setFilterMode = (filter: FilterMode) => { setFilterState(filter); onFilterChange?.(filter); };
  const [confidenceFilter, setConfidenceFilter] = useState<"all" | PlddtBand["key"]>("all");
  const [residueQuery, setResidueQuery] = useState("");
  const [sortBy, setSortBy] = useState<EpitopeSort>("position");

  const rows: IntegratedEpitopeRow[] = useMemo(() => epitopes.data ?? [], [epitopes.data]);
  const hasData = rows.length > 0;

  const [setupOpen, setSetupOpen] = useState(false);
  const closeSetup = () => {
    setBcellFile(null);
    setSetupOpen(false);
  };

  const bcellRunning = jobs.some(
    (j) => j.job_type === "BCELL_PREDICT" && isActiveJobStatus(j.status),
  );
  const bcellQueued = jobs.some((j) => j.job_type === "BCELL_PREDICT" && j.status === "QUEUED");
  const tcellRunning = jobs.some(
    (j) => j.job_type === "TCELL_PREDICT" && isActiveJobStatus(j.status),
  );
  const tcellQueued = jobs.some((j) => j.job_type === "TCELL_PREDICT" && j.status === "QUEUED");

  const handleBCellSubmit = async () => {
    if (!Number.isFinite(bcellThreshold)) return;
    setBcellSubmitting(true);
    try {
      const res = await triggerBCellPrediction(run.id, {
        structure_source: bcellSource,
        threshold: bcellThreshold,
      });
      toast.info("B-cell 에피토프 예측 작업이 등록되었습니다", res.job_id);
      await refresh();
      await epitopes.reload();
    } catch (err) {
      toast.error("B-cell 예측 요청 실패", errorText(err));
    } finally {
      setBcellSubmitting(false);
    }
  };

  const handleDiscoTopeUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!Number.isFinite(bcellThreshold)) return;
    if (!bcellFile) {
      toast.info("업로드할 DiscoTope-3.0 CSV 파일을 선택하세요");
      return;
    }
    setBcellUploading(true);
    try {
      const rep = await uploadDiscoTope(run.id, bcellFile, bcellThreshold);
      setBcellReport(rep);
      setReplaceBcell(false);
      toast.info("파일 검증 완료", "미리보기를 확인한 뒤 적재를 확정하세요.");
    } catch (err) {
      toast.error("DiscoTope 업로드 실패", errorText(err));
    } finally {
      setBcellUploading(false);
    }
  };

  const handleDiscoTopeCommit = async () => {
    if (!bcellReport || bcellReport.validation_status !== "VALIDATED") return;
    setBcellUploading(true);
    try {
      const result = await commitDiscoTope(run.id, bcellReport.upload_id, replaceBcell);
      setBcellReport(result);
      setBcellFile(null);
      toast.success("DiscoTope 결과 적재 완료", `${result.total_residues}개 행을 확정했습니다.`);
      await refresh();
      await epitopes.reload();
    } catch (err) {
      toast.error("결과 적재 실패", errorText(err));
    } finally {
      setBcellUploading(false);
    }
  };

  const handleTCellSubmit = async () => {
    if (!Number.isFinite(affinityThreshold) || affinityThreshold <= 0) return;
    if (selectedAlleles.length === 0) {
      toast.info("HLA 대립유전자를 하나 이상 선택하세요");
      return;
    }
    setTcellSubmitting(true);
    try {
      const res = await triggerTCellPrediction(run.id, {
        sequence_source: tcellSource,
        custom_sequence: tcellSource === "custom" ? customSeq : undefined,
        alleles: selectedAlleles,
        peptide_length: peptideLength,
        threshold_nm: affinityThreshold,
      });
      toast.info("T-cell 결합 예측 작업이 등록되었습니다", res.job_id);
      await refresh();
      await epitopes.reload();
    } catch (err) {
      toast.error("T-cell 예측 요청 실패", errorText(err));
    } finally {
      setTcellSubmitting(false);
    }
  };

  const toggleAllele = (allele: string) =>
    setSelectedAlleles((prev) =>
      prev.includes(allele) ? prev.filter((a) => a !== allele) : [...prev, allele],
    );
  const addAlleles = () => {
    const values = [...new Set(alleleInput.toUpperCase().split(/[,\s]+/).filter(Boolean))];
    if (!values.length || values.some(value => !/^HLA-[ABC]\*\d{2,3}:\d{2,3}$/.test(value))) {
      setAlleleError("HLA-A*11:01 형식의 class I 대립유전자를 쉼표로 구분해 입력하세요."); return;
    }
    setCustomAlleles(previous => [...new Set([...previous, ...values.filter(value => !DEFAULT_ALLELES.includes(value))])]);
    setSelectedAlleles(previous => [...new Set([...previous, ...values])]);
    setAlleleInput(""); setAlleleError("");
  };

  const bcellCount = useMemo(() => rows.filter((r) => r.is_bcell_epitope).length, [rows]);
  const tcellCount = useMemo(() => rows.filter((r) => r.is_tcell_epitope).length, [rows]);
  const bothCount = useMemo(
    () => rows.filter((r) => r.is_bcell_epitope && r.is_tcell_epitope).length, [rows],
  );
  const hasPlaceholder = useMemo(() => rows.some((r) => r.tcell_is_placeholder), [rows]);

  const filteredRows = useMemo(() => rows.filter((r) => {
    if (!validRmsf || ((rmsfMin !== "" || rmsfMax !== "") && (r.rmsf == null
      || (rmsfMin !== "" && r.rmsf < Number(rmsfMin)) || (rmsfMax !== "" && r.rmsf > Number(rmsfMax))))) return false;
    if (!matchesResidueQuery(r, residueQuery)) return false;
    if (confidenceFilter !== "all" && (r.plddt == null || plddtBand(r.plddt).key !== confidenceFilter)) return false;
    if (filterMode === "bcell") return r.is_bcell_epitope;
    if (filterMode === "tcell") return r.is_tcell_epitope;
    if (filterMode === "both") return r.is_bcell_epitope && r.is_tcell_epitope;
    if (filterMode === "surface") return validSurface && r.rsa != null && r.rsa >= surfaceRsa;
    return true;
  }), [rows, filterMode, confidenceFilter, residueQuery, validRmsf, rmsfMin, rmsfMax, validSurface, surfaceRsa]);

  const sortedRows = useMemo(() => [...filteredRows].sort((a, b) => {
    let compared = 0;
    if (sortBy === "bcellDesc") compared = compareOptionalNumber(a.bcell_score, b.bcell_score, true);
    if (sortBy === "rsaDesc") compared = compareOptionalNumber(a.rsa, b.rsa, true);
    if (sortBy === "affinityAsc") compared = compareOptionalNumber(
      a.tcell_is_placeholder ? null : a.tcell_best_affinity,
      b.tcell_is_placeholder ? null : b.tcell_best_affinity,
    );
    if (sortBy === "plddtDesc") compared = compareOptionalNumber(a.plddt, b.plddt, true);
    if (sortBy === "plddtAsc") compared = compareOptionalNumber(a.plddt, b.plddt);
    if (sortBy === "rmsfAsc") compared = compareOptionalNumber(a.rmsf, b.rmsf);
    if (sortBy === "rmsfDesc") compared = compareOptionalNumber(a.rmsf, b.rmsf, true);
    return compared || a.pos - b.pos;
  }), [filteredRows, sortBy]);

  const activeStructureId = predStruct.data?.structure_id ?? repStruct.data?.structure?.id;
  const activePdbId = predStruct.data ? `PRED-${run.id}` : repStruct.data?.structure?.pdb_id ?? "STRUCT";
  const shared = useSharedResidueSelection(activeStructureId);
  const table = useResidueTable(rows, sortedRows, `${run.id}:${activeStructureId ?? "none"}`, shared);
  const { tableRef, selectedButtonRef } = table;

  // 체인을 알 수 있는 원본 번호만 3D와 연결한다.
  const highlightedResidues = useMemo(() => {
    if (table.row) return table.id ? [table.id] : [];
    const targets = filterMode === "all" && confidenceFilter === "all" && !residueQuery.trim() && !rmsfMin && !rmsfMax
      ? rows.filter((r) => r.is_bcell_epitope || r.is_tcell_epitope) : filteredRows;
    return targets.map(rowResidueId).filter((id): id is ResidueId => id !== null);
  }, [rows, filteredRows, filterMode, confidenceFilter, residueQuery, rmsfMin, rmsfMax, table.row, table.id]);

  // 강조 비율이 너무 높으면 3D에서 구분이 되지 않으므로 안내에 쓴다
  const highlightRatio = rows.length ? highlightedResidues.length / rows.length : 0;

  // 통합 표 CSV 내보내기 (Blob — data: URI는 쉼표·# 때문에 깨질 수 있다)
  const handleDownloadCsv = () => {
    if (!hasData) return;
    const header = [
      "Chain", "Position", "Insertion_Code", "Residue", "DiscoTope_Score", "Is_BCell_Epitope", "RSA",
      "MHC_Best_Affinity_nM", "MHC_Best_Allele", "Is_TCell_Epitope", "TCell_Is_Placeholder", "pLDDT", "RMSF_Angstrom",
      "TCell_Peptide", "TCell_Percentile_Rank", "TCell_Chain_Inferred",
    ];
    const body = rows.map((r) => [
      r.chain_id ?? "", r.pos, r.insertion_code ?? "", r.residue, r.bcell_score ?? "", r.is_bcell_epitope ? "Y" : "N", r.rsa ?? "",
      r.tcell_best_affinity ?? "", r.tcell_best_allele ?? "", r.is_tcell_epitope ? "Y" : "N",
      r.tcell_is_placeholder ? "Y" : "N", r.plddt ?? "", r.rmsf ?? "",
      r.tcell_peptide ?? "", r.tcell_percentile_rank ?? "", r.tcell_chain_inferred ? "Y" : "N",
    ]);
    downloadCsv(`run_${run.id}_epitope_integrated.csv`, [header, ...body]);
  };

  const FILTERS: { id: FilterMode; label: string }[] = [
    { id: "all", label: "전체" },
    { id: "bcell", label: `B-cell ${bcellCount}` },
    { id: "tcell", label: `T-cell ${tcellCount}` },
    { id: "both", label: `이중 ${bothCount}` },
    { id: "surface", label: `표면 노출 RSA ≥ ${validSurface ? surfaceRsa : "—"}` },
  ];

  return (
    <div className="flex flex-col gap-3 lg:h-full lg:min-h-0">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 lg:flex-1 lg:min-h-[600px]">
        <div className="lg:col-span-5 flex min-w-0 flex-col gap-3 lg:min-h-0">
          {/* 분석 설정은 왼쪽 좁은 카드에서 대화상자로 연다. */}
      <Card className="shrink-0 w-full px-3 py-2 md:px-3 md:py-2">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="flex items-center gap-2 text-heading-xs font-bold text-fg-bolder">
            에피토프 · 통합 분석
          </h2>
          {hasPlaceholder && <span className="inline-flex items-center gap-1">
            <DataBadge kind="placeholder" detail="포함 · 연구 판단 사용 금지" />
            <HelpTooltip compact label="T-cell 자리표시자" content="T-cell 결과 일부가 자리표시자 값입니다. 녹화된 fixture가 이 서열·대립유전자 조합을 덮지 못해 재현 가능한 임의값으로 채워졌습니다. 연구 판단 근거로 사용하지 마세요." />
          </span>}
          {predStruct.data?.source_url && <span className="inline-flex items-center gap-1">
            <DataBadge kind="sample" detail="· 공개 결과" />
            <HelpTooltip compact label="에피토프 구조 데이터 출처" content={`공개 예측 결과 fixture입니다. 표의 체인·잔기 번호는 화면에 표시된 예측 구조 기준이며 원본 좌표는 산출물의 매핑 파일에서 확인할 수 있습니다.${!rows.some(row => row.tcell_best_affinity != null) ? " T-cell 공개 결과는 포함되어 있지 않습니다." : ""}`} />
          </span>}
          <RunSetupButton label="분석 설정·실행" className="ml-auto" onClick={() => setSetupOpen(true)}
            activeLabel={tcellQueued ? "T-cell 예측 대기 중" : tcellRunning ? "T-cell 예측 실행 중" : bcellQueued ? "B-cell 예측 대기 중" : bcellRunning ? "B-cell 예측 실행 중" : null}
            emphasized={Boolean(epitopes.data) && !hasData} />
        </div>
      </Card>

      {setupOpen && (
        <Modal title="에피토프 · 통합 분석 실행" size="lg" onClose={closeSetup}>
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-x-6 gap-y-5">
          {/* B-cell: 내장 DiscoTope-3.0 자동 예측 및 예비용 CSV 업로드 */}
          <form aria-label="출력 CSV 검증" onSubmit={handleDiscoTopeUpload} className="flex flex-col gap-3 min-w-0">
            <SectionHeader level={3} icon={<FileSpreadsheet />}
              title="B-cell (DiscoTope-3.0)"
              subtitle="내장 DiscoTope-3.0으로 3D 구조 기반 B-cell 에피토프를 직접 예측하거나, 예비용으로 외부 표준 출력 CSV를 가져올 수 있습니다." />

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="sm:col-span-2">
                <label htmlFor="s4-bcell-source" className={labelTextClass}>대상 3D 구조</label>
                <select id="s4-bcell-source" value={bcellSource}
                  onChange={(e) => setBcellSource(e.target.value as BcellSource)}
                  className={`${inputClass} w-full`}>
                  <option value="predicted" disabled={!hasPredicted}>예측 구조 (ColabFold){!hasPredicted && " · 미준비"}</option>
                  <option value="representative" disabled={!hasRepresentative}>실험 대표구조 (RCSB){!hasRepresentative && " · 추출 필요"}</option>
                </select>
              </div>
              <div className="sm:col-span-2">
                <div className="flex items-center gap-1">
                <label htmlFor="s4-bcell-threshold" className="text-label-sm font-medium text-fg">
                  에피토프 판정 임계값
                  <output htmlFor="s4-bcell-threshold" className="ml-2 font-mono font-bold text-fg-bolder">
                    {Number.isFinite(bcellThreshold) ? bcellThreshold.toFixed(2) : "—"}
                  </output>
                </label>
                <HelpTooltip label="에피토프 판정 임계값" content="DiscoTope-3.0 점수를 에피토프 양성으로 분류하는 컷오프 기준입니다. 내장 예측 실행과 예비 CSV 검증에 공통 적용됩니다." />
                </div>
                <input id="s4-bcell-threshold" type="range" min={0} max={1.5} step={0.01}
                  disabled={bcellUploading || bcellSubmitting}
                  value={Number.isFinite(bcellThreshold) ? bcellThreshold : 0} onChange={(e) => { setBcellThreshold(e.target.value); setBcellReport(null); }}
                  className="w-full h-10 accent-primary-50 cursor-pointer" />
                <label className={labelTextClass}>B-cell 임계값 직접 입력
                  <input type="number" step="0.01" required value={bcellThresholdInput} disabled={bcellUploading || bcellSubmitting} className={`${inputClass} w-full`}
                    onChange={event => { setBcellThreshold(event.target.value); setBcellReport(null); setReplaceBcell(false); }} />
                </label>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button type="button" onClick={handleBCellSubmit} busy={bcellSubmitting || bcellRunning}
                disabled={(!hasPredicted && !hasRepresentative) || !Number.isFinite(bcellThreshold)}
                icon={<Play />}>
                {bcellQueued ? "B-cell 예측 대기 중…" : bcellRunning ? "B-cell 예측 실행 중…" : "B-cell 예측 실행"}
              </Button>
              {!hasPredicted && !hasRepresentative && (
                <span className="text-body-xs text-fg-subtle">예측 구조(Step 3) 또는 대표구조 체인 추출(Step 2)이 필요합니다.</span>
              )}
            </div>
            <ActiveJobNotice jobType="BCELL_PREDICT" />

            <div className="border-t border-line pt-3 mt-1 flex flex-col gap-2.5">
              <div>
                <p className="text-label-sm font-semibold text-fg-bolder">예비용 · 외부 출력 CSV 파일 가져오기</p>
                <p className="text-body-xs text-fg-subtle">내장 예측기에 문제가 발생했거나 외부에서 계산한 DiscoTope-3.0 CSV 파일이 있는 경우 직접 검증·적재할 수 있습니다.</p>
              </div>
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex-1 min-w-[12rem]">
                  <div className="flex items-baseline gap-1"><label htmlFor="s4-bcell-file" className={labelTextClass}>출력 CSV 파일</label><span className="text-label-sm text-fg-muted">(예비용)</span></div>
                  <FileInput id="s4-bcell-file" accept=".csv"
                    aria-describedby="s4-bcell-file-hint"
                    disabled={bcellUploading}
                    file={bcellFile} onFileChange={file => { setBcellFile(file); setBcellReport(null); setReplaceBcell(false); }} />
                  <p id="s4-bcell-file-hint" className="mt-1.5 text-body-xs text-fg-subtle">CSV(.csv) · {maxUploadMb !== undefined && Number.isFinite(maxUploadMb) && maxUploadMb > 0 ? `파일당 최대 ${maxUploadMb}MB` : "파일당 최대 용량 미확인"}</p>
                </div>
                <Button type="submit" variant="secondary" busy={bcellUploading} disabled={!bcellFile || !Number.isFinite(bcellThreshold)} icon={<Upload />}>
                  검증·미리보기
                </Button>
              </div>
            </div>

            {bcellReport && (
              <div className="flex flex-col gap-2">
                <Alert tone={bcellReport.validation_status === "COMMITTED" ? "success" : "info"} compact>
                  {bcellReport.validation_status === "COMMITTED" ? "적재 완료" : "미리보기 · 아직 적재하지 않음"}
                  {" · "}{bcellReport.filename}: {bcellReport.total_residues}개 행 / 양성 표시 {bcellReport.predicted_epitopes}개
                  {" · "}임계값 {bcellReport.threshold.toFixed(2)}
                </Alert>
                <p className="text-body-xs text-fg-subtle break-all">원본 SHA-256: {bcellReport.sha256}</p>
                <div className="max-h-48 overflow-auto border border-line rounded-sm" tabIndex={0} role="region" aria-label="업로드 미리보기 최대 20행">
                  <table className={tbl.table}>
                    <caption className="sr-only">적재 전 원본 CSV 미리보기 (최대 20행)</caption>
                    <thead className={tbl.thead}><tr>{["체인", "잔기번호", "잔기", "점수"].map((h) => <th scope="col" key={h} className={tbl.th}>{h}</th>)}</tr></thead>
                    <tbody>{bcellReport.preview_items.map((item, index) => <tr key={index}>
                      <td className={tbl.td}>{String(item.chain || "미확인")}</td>
                      <td className={tbl.td}>{String(item.residue_number)}{String(item.insertion_code ?? "")}</td>
                      <td className={tbl.td}>{String(item.residue_code_1)}</td>
                      <td className={tbl.td}>{String(item.score)}</td>
                    </tr>)}</tbody>
                  </table>
                </div>
                {bcellReport.validation_status === "VALIDATED" && <>
                  {bcellReport.existing_residues > 0 && <label className="flex items-start gap-2 text-body-xs text-fg">
                    <input type="checkbox" checked={replaceBcell} disabled={bcellUploading} onChange={(e) => setReplaceBcell(e.target.checked)} />
                    기존 B-cell 결과 {bcellReport.existing_residues}개를 이 파일로 교체합니다. 이전 원본 파일과 체크섬은 보존됩니다.
                  </label>}
                  <Button type="button" onClick={handleDiscoTopeCommit} busy={bcellUploading}
                    disabled={bcellReport.existing_residues > 0 && !replaceBcell}>
                    결과 적재 확정
                  </Button>
                </>}
              </div>
            )}

            {!bcellFile && <p className="text-body-xs text-fg-subtle">CSV 파일을 선택하면 등록할 수 있습니다.</p>}
          </form>

          {/* T-cell: MHC class I 결합 예측 */}
          <div className="flex flex-col gap-3 min-w-0 xl:border-l xl:border-line xl:pl-6">
            <SectionHeader level={3} icon={<Flame />}
              title="T-cell (MHC class I)"
              subtitle="대상 서열의 펩타이드별 결합 친화도(IC50 nM)를 예측합니다." />

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="s4-tcell-source" className={labelTextClass}>대상 서열</label>
                <select id="s4-tcell-source" value={tcellSource}
                  onChange={(e) => setTcellSource(e.target.value as TcellSource)}
                  className={`${inputClass} w-full`}>
                  <option value="profile_cvv" disabled={!hasCvv}>기준 서열 (CVV){!hasCvv && " · 미등록"}</option>
                  <option value="representative_chain" disabled={!hasRepresentative}>대표구조 체인{!hasRepresentative && " · 추출 필요"}</option>
                  <option value="custom">직접 입력</option>
                </select>
              </div>
              <div>
                <label htmlFor="s4-peptide-len" className={labelTextClass}>펩타이드 길이</label>
                <select id="s4-peptide-len" value={peptideLength}
                  onChange={(e) => setPeptideLength(Number(e.target.value))}
                  className={`${inputClass} w-full`}>
                  <option value={8}>8-mer</option>
                  <option value={9}>9-mer (표준)</option>
                  <option value={10}>10-mer</option>
                  <option value={11}>11-mer</option>
                </select>
              </div>
              <div className="sm:col-span-2">
                <label htmlFor="s4-affinity" className={labelTextClass}>결합 양성 판정 기준</label>
                <input id="s4-affinity" type="number" min={0} step="any" value={affinityInput}
                  onChange={event => setAffinityThreshold(event.target.value)} className={`${inputClass} w-full`} />
                <div className="mt-2 flex flex-wrap gap-2">{[50, 500, 1000].map(value => <Button key={value} size="xs" variant="tertiary" onClick={() => setAffinityThreshold(String(value))}>{value} nM</Button>)}</div>
                <p className="mt-1 text-body-xs text-fg-subtle">IC50 기준 (nM) · 0보다 큰 유한한 수를 입력하세요.</p>
              </div>
            </div>

            {tcellSource === "custom" && (
              <div>
                <label htmlFor="s4-custom-seq" className={labelTextClass}>
                  아미노산 서열 직접 입력 <span className="font-normal text-fg-muted">(공백·줄바꿈 자동 제거)</span>
                </label>
                <textarea id="s4-custom-seq" rows={2} value={customSeq}
                  onChange={(e) => setCustomSeq(e.target.value.toUpperCase().replace(/\s+/g, ""))}
                  placeholder="공개 단백질의 아미노산 서열을 입력하세요."
                  className={`${textareaClass} w-full font-mono resize-y`} />
              </div>
            )}

            <fieldset className="min-w-0">
              <legend className={labelTextClass}>
                대상 HLA 대립유전자 <span className="font-normal text-fg-muted">({selectedAlleles.length}종 선택됨)</span>
              </legend>
              <div className="flex flex-wrap gap-1.5">
                {[...DEFAULT_ALLELES, ...customAlleles].map((allele) => (
                  <ToggleChip key={allele} pressed={selectedAlleles.includes(allele)}
                    onClick={() => toggleAllele(allele)} className="font-mono">
                    {allele}
                  </ToggleChip>
                ))}
              </div>
              <label className={`${labelTextClass} mt-3 block`}>사용자 정의 HLA
                <input value={alleleInput} onChange={event => setAlleleInput(event.target.value)} placeholder="HLA-A*11:01, HLA-A*33:03" className={`${inputClass} w-full`} />
              </label>
              <Button variant="secondary" size="sm" onClick={addAlleles}>HLA 추가</Button>
              {customAlleles.map(allele => <Button key={allele} variant="text" size="xs" onClick={() => { setCustomAlleles(previous => previous.filter(item => item !== allele)); setSelectedAlleles(previous => previous.filter(item => item !== allele)); }}>{allele} 제거</Button>)}
              {alleleError && <Alert tone="danger" live="assertive" compact>{alleleError}</Alert>}
              <p className="mt-1 text-body-xs text-fg-subtle">입력 형식을 검사합니다. 실제 도구의 대립유전자 지원 여부는 실행 결과에서 확인하세요.</p>
            </fieldset>

            <Button onClick={handleTCellSubmit} busy={tcellSubmitting || tcellRunning}
              disabled={selectedAlleles.length === 0 || !Number.isFinite(affinityThreshold) || affinityThreshold <= 0 || (tcellSource === "custom" && customSeq.trim().length < 10)}
              icon={<Play />} className="self-start">
              {tcellQueued ? "예측 대기 중…" : tcellRunning ? "예측 실행 중…" : "T-cell 예측 실행"}
            </Button>
            <ActiveJobNotice jobType="TCELL_PREDICT" />
          </div>
          </div>
        </Modal>
      )}

        {/* 좌측: 3D 구조 상의 에피토프 강조 */}
        <Card className="flex flex-1 flex-col p-3 md:p-3 min-h-[480px]" labelledBy="s4-viewer-title">
          <SectionHeader compact id="s4-viewer-title" title="3D 구조 에피토프 강조"
            subtitleInline
            subtitle={
              predStruct.data ? "예측 구조 (ColabFold) 기준"
                : repStruct.data?.structure ? `실험 대표구조 ${repStruct.data.structure.pdb_id} 기준`
                  : repStruct.error || predStruct.error ? "구조 조회에 실패했습니다."
                    : repStruct.loading || predStruct.loading ? "구조를 불러오는 중…" : "표시할 구조가 없습니다."
            } />

          <LoadFeedback resource={repStruct} label="대표구조" />
          <LoadFeedback resource={predStruct} label="저장된 구조" />
          <div className="flex-1 min-h-[360px]">
            {activeStructureId ? (
              <ProteinViewer3D structureId={activeStructureId} pdbId={activePdbId}
                format={predStruct.data ? "pdb" : repStruct.data?.structure?.file_format ?? "pdb"}
                highlightResidueIds={highlightedResidues} selectedResidueId={table.id}
                hoveredResidueId={table.hoveredId}
                onResidueSelect={table.selectFromViewer} colorByPlddt={Boolean(predStruct.data)} height="100%" />
            ) : repStruct.error || predStruct.error || repStruct.loading || predStruct.loading ? null : (
              <div className="h-full rounded-xl border border-dashed border-line-strong bg-surface flex flex-col items-center justify-center p-6 text-center">
                <ShieldAlert aria-hidden className="size-10 text-fg-muted mb-2" />
                <div className="flex items-center gap-1 text-body-sm text-fg-subtle">
                  <span>표시할 3D 구조가 없습니다.</span>
                  <HelpTooltip label="3D 구조 표시" content="선택된 구조 파일이 있어야 3D 강조 화면을 표시할 수 있습니다. 구조 조회 또는 저장된 구조 화면에서 파일 상태를 확인하세요." />
                </div>
                {onNavigate && <div className="mt-3 flex flex-wrap justify-center gap-2">
                  <Button variant="tertiary" size="xs" onClick={() => onNavigate("step2")}>실험 구조 보기</Button>
                  <Button variant="tertiary" size="xs" onClick={() => onNavigate("step3")}>구조 예측 보기</Button>
                </div>}
              </div>
            )}
          </div>

          <ResidueSelectionBar
            id={table.id}
            hasRow={Boolean(table.row)}
            hidden={Boolean(table.row && !table.isVisible)}
            notice={table.notice}
            onReveal={() => table.revealRow(() => { setFilterMode("all"); setConfidenceFilter("all"); setResidueQuery(""); setRmsfMin(""); setRmsfMax(""); })}
            onClear={table.clear}
          />

          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 mt-2 pt-2 border-t border-line text-body-xs">
            <div className="flex flex-wrap items-center gap-1 text-fg-subtle">
              <p>
              강조 잔기 <strong className="text-fg font-mono tabular-nums">{highlightedResidues.length}</strong>개
              {table.row && (
                <span className="text-fg-primary font-medium"> · {table.id ? residueLabel(table.id) : `체인 미상 · 잔기 ${table.row.pos}`} 단일 선택</span>
              )}
              </p>
              <HelpTooltip compact label="표와 3D 연결 기준" content="체인·원본 잔기 번호·삽입 코드 기준 연결입니다. 구조 간 서열·좌표 변환은 수행하지 않으며, 체인 미상 행은 3D에 연결하지 않습니다." />
              {table.key === null && highlightRatio >= 0.7 && (
                <span className="inline-flex items-center gap-1">
                  <Badge tone="warning">{Math.round(highlightRatio * 100)}% 강조</Badge>
                  <HelpTooltip compact label="강조 범위" content="전체 잔기 중 강조된 비율이 높아 구분이 어렵습니다. 위 필터나 표의 위치 버튼으로 범위를 좁혀 보세요." />
                </span>
              )}
            </div>
          </div>
        </Card>
        </div>

        {/* 우측: 통합 에피토프 표 */}
        <Card className="lg:col-span-7 flex min-w-0 flex-col p-3 md:p-3 min-h-[520px]" labelledBy="s4-table-title"
          expandTitle="통합 에피토프 잔기 매핑 표">
          <div className="shrink-0 flex flex-wrap items-start justify-between gap-2 pb-2 border-b border-line">
            <div className="min-w-0">
              <h2 id="s4-table-title" className="flex items-center gap-2 text-heading-xs font-bold text-fg-bolder">
                통합 에피토프 잔기 매핑
                <HelpTooltip label="통합 에피토프 잔기 매핑" content="B-cell 점수, T-cell 친화도, 구조 신뢰도와 RMSF를 잔기 단위로 비교합니다. RMSF는 해당 MD 궤적의 변동 크기이며 낮은 값만으로 안정성을 확정하지 않습니다. 위치 버튼·3D 잔기를 선택해 연결합니다. 표에서는 ↑↓·Home·End로 이동합니다." />
              </h2>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="xs" variant="tertiary" disabled={!hasData} busy={epitopes.loading && !hasData} onClick={handleDownloadCsv} icon={<Download />}>
                CSV 내보내기
              </Button>
              <ExpandControl />
            </div>
          </div>

          {/* 요약 타일: 결과가 없으면 0만 늘어놓게 되므로 그리지 않는다. */}
          {hasData && <dl className="shrink-0 grid grid-cols-2 sm:grid-cols-4 gap-2 py-2 border-b border-line">
            {[
              { label: "분석 잔기", value: rows.length, cls: "border-line bg-surface-subtle", fg: "text-fg-bolder" },
              { label: "B-cell", value: bcellCount, cls: "border-primary-10 bg-primary-5", fg: "text-primary-60" },
              { label: "T-cell", value: tcellCount, cls: "border-info-10 bg-info-5", fg: "text-info-60" },
              { label: "이중 (B+T)", value: bothCount, cls: "border-warning-10 bg-warning-5", fg: "text-warning-60" },
            ].map((t) => (
              <div key={t.label} className={`flex flex-wrap items-center justify-between gap-x-1 rounded-lg border px-2 py-1 ${t.cls}`}>
                <dt className={`text-label-xs font-medium ${t.fg}`}>{t.label}</dt>
                <dd className={`text-heading-xs font-mono font-bold tabular-nums ${t.fg}`}>
                  {t.value.toLocaleString()}
                  {t.label !== "분석 잔기" && rows.length > 0 && (
                    <span className="text-body-xs font-normal text-fg-subtle ml-1">
                      ({((t.value / rows.length) * 100).toFixed(0)}%)
                    </span>
                  )}
                </dd>
              </div>
            ))}
          </dl>}

          {/* 필터·정렬·표시 열: 제목·내보내기와 섞이지 않게 한 띠로 묶고, 결과가 있을 때만 보여 준다. */}
          {hasData && <div role="group" aria-label="잔기 표 필터·정렬" className="shrink-0 my-2 space-y-2 rounded-lg border border-line bg-surface-subtle px-3 py-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div role="group" aria-label="잔기 필터" className="flex flex-wrap items-center gap-1.5">
              <Filter aria-hidden className="size-4 text-fg-subtle" />
              {FILTERS.map((f) => (
                <ToggleChip key={f.id} pressed={filterMode === f.id}
                  onClick={() => setFilterMode(f.id)}>
                  {f.label}
                </ToggleChip>
              ))}
            </div>
          <div role="group" aria-label="표시 열 그룹" className="flex flex-wrap items-center gap-2">
            <span className="text-label-xs font-medium text-fg-subtle">표시 열</span>
            {EPITOPE_COLUMN_GROUPS.map(group => <ToggleChip key={group.key} pressed={columns[group.key]}
              onClick={() => setColumns(previous => ({ ...previous, [group.key]: !previous[group.key] }))}>{group.label}</ToggleChip>)}
            <HelpTooltip compact label="표시 열" content="열 숨김은 표시만 변경합니다. CSV에는 모든 지표가 포함됩니다." />
          </div>
            <span className="ml-auto text-body-xs text-fg-subtle" aria-live="polite">{filteredRows.length} / {rows.length}개 표시</span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <div className="flex items-center gap-2">
              <label htmlFor="s4-confidence-filter" className="text-label-xs font-medium text-fg-subtle">pLDDT 등급</label>
              <select id="s4-confidence-filter" value={confidenceFilter}
                onChange={(e) => setConfidenceFilter(e.target.value as "all" | PlddtBand["key"])}
                className={cn(inputClass, "h-8 px-2 text-label-xs")}>
                <option value="all">전체 등급</option>
                {PLDDT_BANDS.map((band) => <option key={band.key} value={band.key}>{band.label} ({band.range})</option>)}
              </select>
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="s4-residue-search" className="text-label-xs font-medium text-fg-subtle">위치 검색</label>
              <input id="s4-residue-search" type="search" value={residueQuery}
                onChange={(e) => setResidueQuery(e.target.value)}
                placeholder="예: A:42"
                className={cn(inputClass, "h-8 w-28 px-2 text-label-xs font-mono")} />
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="s4-table-sort" className="text-label-xs font-medium text-fg-subtle">정렬</label>
              <select id="s4-table-sort" value={sortBy} onChange={(e) => setSortBy(e.target.value as EpitopeSort)}
                className={cn(inputClass, "h-8 px-2 text-label-xs")}>
                <option value="position">잔기 위치순</option>
                <option value="bcellDesc">B-cell 점수 높은순</option>
                <option value="rsaDesc">RSA 높은순</option>
                <option value="affinityAsc">T-cell 친화도 낮은 nM순</option>
                <option value="plddtDesc">pLDDT 높은순</option>
                <option value="plddtAsc">pLDDT 낮은순</option>
                <option value="rmsfAsc">RMSF 낮은순</option>
                <option value="rmsfDesc">RMSF 높은순</option>
              </select>
            </div>
            <span className="flex items-center gap-1"><label className="flex items-center gap-2 text-label-xs font-medium text-fg-subtle">RSA 최소값 <input type="number" min={0} max={1} step="0.01" value={surfaceInput} className={cn(inputClass, "h-8 w-20 px-2 text-label-xs")}
              onChange={event => setSurfaceInput(event.target.value)} /></label>
              <HelpTooltip compact label="RSA 최소값" content="‘표면 노출’ 필터를 선택했을 때 적용하는 기준입니다." /></span>
            {rows.some(row => row.rmsf != null) && <>
              <label className="flex items-center gap-2 text-label-xs font-medium text-fg-subtle">RMSF 하한 (Å) <input type="number" min={0} step="any" value={rmsfMin} className={cn(inputClass, "h-8 w-20 px-2 text-label-xs")} onChange={event => setRmsfMin(event.target.value)} /></label>
              <label className="flex items-center gap-2 text-label-xs font-medium text-fg-subtle">RMSF 상한 (Å) <input type="number" min={0} step="any" value={rmsfMax} className={cn(inputClass, "h-8 w-20 px-2 text-label-xs")} onChange={event => setRmsfMax(event.target.value)} /></label>
              <Button size="xs" variant="tertiary" onClick={() => { setRmsfMin(""); setRmsfMax(""); }}>RMSF 전체</Button>
            </>}
          </div>
          </div>}
          {/* 표 — 로딩·오류·빈 상태를 구분한다 (불러오는 중에 '데이터 없음'을 보여 주지 않는다) */}
          {filterMode === "surface" && !validSurface && <Alert tone="danger" live="polite" compact>RSA 최소값은 0~1 사이여야 합니다.</Alert>}
          {!validRmsf && <Alert tone="danger" live="polite" compact>RMSF 범위는 0 이상의 숫자이며 하한이 상한 이하여야 합니다.</Alert>}
          {rows.some(row => row.tcell_chain_inferred) && <p className="mb-2 text-body-xs text-fg-warning">T-cell 체인 추정: 같은 번호의 유일한 체인에 대응시킨 표시입니다. 서열 정렬로 검증된 대응은 아닙니다.</p>}
          <LoadFeedback resource={epitopes} label="등록된 결과" />
          {rows.some(row => row.rmsf != null) && (summary?.md?.is_mock || summary?.md?.is_placeholder) && <p className="mb-2 text-body-xs text-fg-warning">RMSF: {summary.md.is_placeholder ? "자리표시자" : "Mock"} 합성 데이터 · 안정성 판단에 사용하지 마세요.</p>}
          {(epitopes.error || epitopes.loading) && !hasData ? null : !hasData ? (
            <EmptyState>
              <span className="flex items-center justify-center gap-1">
                <span>등록된 결과가 없습니다.</span>
                <HelpTooltip label="등록된 결과" content="설정 대화상자에서 공개 도구의 출력 CSV를 등록할 수 있습니다. 등록된 결과가 생기면 목록과 내보내기를 사용할 수 있습니다. 화면을 여는 것만으로 작업은 실행되지 않습니다." />
              </span>
            </EmptyState>
          ) : filteredRows.length === 0 ? (
            <EmptyState>선택한 필터 조건에 맞는 잔기가 없습니다.</EmptyState>
          ) : (
            <div ref={tableRef} className={`${tbl.wrap} flex-1 min-h-0 max-h-[65vh] lg:max-h-none`} tabIndex={0} role="region" aria-label="통합 에피토프 표 (스크롤)">
              <table className={tbl.table}>
                <caption className="sr-only">
                  잔기별 B-cell 점수, 표면 노출도, T-cell 결합 친화도, 구조 신뢰도. 위치 버튼 또는 3D 잔기를 선택하면 체인과 원본 번호가 일치하는 항목을 연결합니다.
                </caption>
                <thead className={`${tbl.thead} sticky top-0 z-10`}>
                  <tr>
                    <th scope="col" className={tbl.th}>위치</th>
                    <th scope="col" className={tbl.th}>잔기</th>
                    {columns.bcell && <th scope="col" className={tbl.th}>B-cell 점수</th>}
                    {columns.structure && <th scope="col" className={`${tbl.th} text-right`}>RSA</th>}
                    {columns.tcell && <th scope="col" className={tbl.th}>T-cell 친화도</th>}
                    {columns.tcell && <th scope="col" className={tbl.th}>최적 펩타이드</th>}
                    {columns.tcell && <th scope="col" className={tbl.th}>%Rank</th>}
                    {columns.tcell && <th scope="col" className={tbl.th}>최적 HLA</th>}
                    {columns.structure && <th scope="col" className={`${tbl.th} text-right`}>pLDDT</th>}
                    {columns.dynamics && <th scope="col" className={`${tbl.th} text-right whitespace-nowrap`}>RMSF (Å)</th>}
                  </tr>
                </thead>
                <tbody>
                  {sortedRows.map((r) => {
                    const key = residueRowKey(r);
                    const isSelected = table.key === key;
                    const id = rowResidueId(r);
                    const isBoth = r.is_bcell_epitope && r.is_tcell_epitope;
                    return (
                      <tr key={key}
                        onClick={event => { if (!(event.target as HTMLElement).closest("button, a")) table.selectRow(r, false); }}
                              onMouseEnter={() => table.setHovered(id)}
                        onMouseLeave={() => table.setHovered(null)}
                        className={`cursor-pointer ${tbl.tr} ${isSelected ? "bg-primary-5" : isBoth ? "bg-warning-5" : "hover:bg-gray-5"}`}>
                        <td className={`${tbl.td} py-1.5`}>
                          <button type="button" aria-pressed={isSelected}
                            ref={isSelected ? selectedButtonRef : undefined}
                            tabIndex={table.tabIndex(r)}
                            onClick={() => table.selectRow(r)}
                            onKeyDown={(e) => table.onKeyDown(e, r)}
                            aria-label={`${id ? residueLabel(id) : `체인 미상 · 잔기 ${r.pos}`}${isSelected ? " 선택 해제" : " 선택"}`}
                            className={`inline-flex h-7 min-w-9 items-center justify-center rounded-sm px-1.5 font-mono font-bold tabular-nums focus-inset ${
                              isSelected ? "bg-primary-50 text-white" : "text-fg hover:bg-gray-10"}`}>
                            {r.chain_id == null ? "?" : r.chain_id || "∅"}:{r.pos}{r.insertion_code ?? ""}
                          </button>
                        </td>
                        <td className={`${tbl.td} py-1.5 font-mono font-medium text-fg`}>{r.residue}</td>
                        {columns.bcell && <td className={`${tbl.td} py-1.5`}>
                          {r.bcell_score != null ? (
                            <span className="flex items-center gap-1.5">
                              <span className="font-mono tabular-nums">{r.bcell_score.toFixed(3)}</span>
                              {r.is_bcell_epitope && <Badge tone="primary">B-cell</Badge>}
                            </span>
                          ) : <span className="text-fg-muted">—</span>}
                        </td>}
                        {columns.structure && <td className={`${tbl.td} py-1.5 text-right font-mono tabular-nums`}>
                          {r.rsa != null ? r.rsa.toFixed(2) : "—"}
                        </td>}
                        {columns.tcell && <td className={`${tbl.td} py-1.5`}>
                          {r.tcell_best_affinity != null ? (
                            <span className="flex items-center gap-1.5 whitespace-nowrap">
                              <span className="font-mono tabular-nums">{r.tcell_best_affinity.toFixed(1)} nM</span>
                              {r.is_tcell_epitope && <Badge tone="info">T-cell</Badge>}
                              {r.tcell_is_placeholder && <Badge tone="warning" title="녹화본이 없어 자리표시자로 채운 값">임시</Badge>}
                            </span>
                          ) : <span className="text-fg-muted">—</span>}
                        </td>}
                        {columns.tcell && <td className={`${tbl.td} py-1.5 font-mono`}>{r.tcell_peptide ?? "—"}</td>}
                        {columns.tcell && <td className={`${tbl.td} py-1.5 font-mono`}>{r.tcell_percentile_rank != null ? `${r.tcell_percentile_rank.toFixed(2)}%` : "—"}</td>}
                        {columns.tcell && <td className={`${tbl.td} py-1.5 font-mono`}>{r.tcell_best_allele ?? "—"}{r.tcell_chain_inferred && <Badge tone="warning">체인 추정</Badge>}</td>}
                        {columns.structure && <td className={`${tbl.td} py-1.5 text-right`}>
                          {r.plddt != null ? (
                            <span className="flex items-center justify-end gap-1 whitespace-nowrap">
                              <span className="font-mono tabular-nums font-bold">{r.plddt.toFixed(1)}</span>
                              <Badge tone={plddtBand(r.plddt).tone} title={plddtBand(r.plddt).range}>{plddtBand(r.plddt).label}</Badge>
                            </span>
                          ) : <span className="text-fg-muted">—</span>}
                        </td>}
                        {columns.dynamics && <td className={`${tbl.td} py-1.5 text-right font-mono tabular-nums`}>{r.rmsf != null ? r.rmsf.toFixed(2) : "—"}</td>}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

      </div>
    </div>
  );
}
