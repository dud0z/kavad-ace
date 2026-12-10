import { useMemo, useState, type FormEvent } from "react";
import { Download, Play, Upload } from "lucide-react";
import { artifactDownloadUrl, exportExternalMdInput, getExternalMdInfo, getMdResult, getMdProtocol, getPredictedStructure, importExternalMdResult, triggerMdSimulation } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { useLoader } from "../../hooks/useLoader";
import { useSharedResidueSelection } from "../../hooks/useSharedResidueSelection";
import { ProteinViewer3D } from "../step2/ProteinViewer3D";
import { errorText, formatTime } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { type ResidueId } from "../../lib/residue-selection";
import { inputClass, labelTextClass } from "../../lib/styles";
import type { ExternalMdExportResponse, MdResultResponse, MdStructureSource, MdComputePlatform } from "../../types";
import { LoadFeedback } from "../LoadFeedback";
import { Alert, Badge, Button, Card, EmptyState, FileInput, LinkButton } from "../ui";
import { RmsdChart } from "./MdCharts";
import { coordinateKey, descriptiveStats } from "../../lib/md";
import { MdResidueExplorer, type MdStructureRenderer } from "./MdResidueExplorer";
import { MdJobStatus } from "./MdJobStatus";
import { MdRuntimeControls } from "./MdRuntimeControls";
import { DataBadge } from "../DataBadge";
import { MdProtocolRecord, MdProtocolSettings } from "./MdProtocolSettings";
import { mdProtocolError, mdProtocolValues, type MdProtocolInputs } from "../../lib/md-protocol";

const MD_SOURCE_LABEL: Record<MdStructureSource, string> = {
  predicted: "예측 구조 (ColabFold)", representative: "실험 대표구조 (RCSB)",
};
const MAX_FILE_BYTES = 20 * 1024 * 1024;

interface Props {
  onResidueSelect?: (id: ResidueId | null, result: MdResultResponse) => void;
  selectedResidueId?: ResidueId | null;
  confidence?: { structureId: number; scores: ReadonlyMap<string, number> };
  resource?: ReturnType<typeof useLoader<MdResultResponse | null>>;
  renderStructure?: MdStructureRenderer;
}

export function MdSimulationPanel({ onResidueSelect, selectedResidueId, confidence, resource, renderStructure }: Props) {
  const { run, summary, dataVersion, jobs, refresh } = useRunWorkspace();
  const toast = useToast();
  const ownResult = useLoader(() => getMdResult(run.id), [run.id, dataVersion], { autoLoad: !resource });
  const result = resource ?? ownResult;
  const pred = useLoader(() => getPredictedStructure(run.id), [run.id, dataVersion], { autoLoad: !confidence });
  const info = useLoader(() => getExternalMdInfo(run.id), [run.id, dataVersion], { keepPreviousData: false });
  const protocolInfo = useLoader(() => getMdProtocol(run.id), [run.id], { keepPreviousData: false });
  const [protocolInputs, setProtocolInputs] = useState<MdProtocolInputs>({});
  const protocol = mdProtocolValues(protocolInfo.data, protocolInputs);
  const [source, setSource] = useState<MdStructureSource | null>(null);
  const [settingsOpen, setSettingsOpen] = useState<boolean | null>(null);
  const [duration, setDuration] = useState("1");
  const [temperature, setTemperature] = useState("300");
  const protocolError = mdProtocolError(protocolInfo.data, protocolInputs, Number(duration));
  const [computePlatform, setComputePlatform] = useState<MdComputePlatform>("auto");
  const [busy, setBusy] = useState<"simulate" | "export" | "import" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submittedJobId, setSubmittedJobId] = useState<string | null>(null);
  const [exported, setExported] = useState<ExternalMdExportResponse | null>(null);
  const [exchangeId, setExchangeId] = useState<string | null>(null);
  const [summaryFile, setSummaryFile] = useState<File | null>(null);
  const [logFile, setLogFile] = useState<File | null>(null);
  const [selection, setSelection] = useState<{ jobId: string; id: ResidueId | null } | null>(null);

  const activeSource = source ?? info.data?.default_source ?? "predicted";
  const option = info.data?.sources.find(item => item.id === activeSource);
  const validParameters = duration.trim() !== "" && Number.isFinite(Number(duration)) && Number(duration) >= 0.01 && Number(duration) <= 100
    && temperature.trim() !== "" && Number.isFinite(Number(temperature)) && Number(temperature) > 0;
  const parameters = { structure_source: activeSource, duration_ns: Number(duration), temperature_k: Number(temperature),
    ...(protocol && Object.keys(protocolInputs).length ? { protocol } : {}),
    ...(computePlatform !== "auto" ? { compute_platform: computePlatform } : {}) };
  const pending = submittedJobId !== null && !jobs.some(job => job.id === submittedJobId);
  const activeJob = jobs.find(job => isActiveJobStatus(job.status));
  const blocked = Boolean(busy || activeJob || pending);
  const canExecute = option?.available && !info.loading && !info.error && !protocolInfo.loading && !protocolInfo.error && !protocolError && validParameters && !blocked;
  const mdJob = [...jobs].filter(job => job.job_type === "MD_SIMULATION").sort((a, b) => b.queued_at.localeCompare(a.queued_at))[0];

  const history = useMemo(() => {
    const previous = info.data?.exports ?? [];
    return exported ? [exported, ...previous.filter(item => item.exchange_id !== exported.exchange_id)] : previous;
  }, [info.data, exported]);
  const activeExchangeId = exchangeId ?? history[0]?.exchange_id ?? "";
  const matchedExport = history.find(item => item.exchange_id === activeExchangeId);

  const simulate = async (event: FormEvent) => {
    event.preventDefault();
    if (!canExecute) return;
    setBusy("simulate"); setError(null);
    try {
      const accepted = await triggerMdSimulation(run.id, parameters);
      setSubmittedJobId(accepted.job_id);
      toast.info("MD 작업이 등록되었습니다.", accepted.job_id);
      await refresh();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };
  const createExport = async () => {
    if (!canExecute) return;
    setBusy("export"); setError(null);
    try {
      const created = await exportExternalMdInput(run.id, parameters);
      setExported(created); setExchangeId(created.exchange_id);
      toast.success("OpenMM 실행 패키지를 준비했습니다.");
      await refresh();
      await info.reload();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };
  const importResult = async (event: FormEvent) => {
    event.preventDefault();
    if (blocked || !summaryFile || !activeExchangeId.trim()) return;
    if (!summaryFile.name.toLowerCase().endsWith(".json") || (logFile && !logFile.name.toLowerCase().endsWith(".csv"))) {
      setError("MD 요약 JSON과 선택적 상태 로그 CSV를 선택하세요."); return;
    }
    if ([summaryFile, logFile].some(file => file && file.size > MAX_FILE_BYTES)) {
      setError("MD 파일은 각각 20MB 이하여야 합니다."); return;
    }
    setBusy("import"); setError(null);
    try {
      const imported = await importExternalMdResult(run.id, activeExchangeId.trim(), summaryFile, logFile);
      await refresh();
      await result.reload();
      toast.success(imported.already_imported ? "이미 가져온 MD 파일입니다. 현재 결과와 이력을 유지했습니다." : "외부 MD 결과를 검증하고 저장했습니다.");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };

  // 진행률만 바뀔 때 3D 뷰어를 재생성하지 않는다. 해제·교체된 포인터의 결과는 즉시 숨긴다.
  const pointerKnown = summary?.md !== undefined;
  const data = pointerKnown && summary?.md?.result_job_id !== result.data?.job_id ? null : result.data;
  // 저장된 결과를 먼저 보여 주되 사용자가 직접 바꾼 설정 열림 상태는 유지한다.
  const settingsExpanded = settingsOpen ?? !data;
  const shared = useSharedResidueSelection(data?.structure_id);
  const selected = selectedResidueId !== undefined ? selectedResidueId : shared ? shared.id : selection?.jobId === data?.job_id ? selection?.id ?? null : null;
  const select = (id: ResidueId | null) => {
    if (!data) return;
    setSelection({ jobId: data.job_id, id });
    shared?.onChange(id);
    onResidueSelect?.(id, data);
  };
  const currentConfidence = confidence ?? (pred.data?.structure_id ? { structureId: pred.data.structure_id,
    scores: new Map(pred.data.plddt_coordinates?.map(row => [coordinateKey(row.chain, row.residue_number, row.insertion_code), row.plddt])) } : undefined);
  const confidenceScores = data?.structure_source === "predicted" && data.structure_id === currentConfidence?.structureId
    && summary?.md?.result_job_id === data.job_id ? currentConfidence.scores : new Map<string, number>();
  const structureRenderer: MdStructureRenderer = renderStructure ?? ((value, id, onSelect, highlights, hovered) => value.structure_id
    ? <ProteinViewer3D structureId={value.structure_id} pdbId={`MD-${value.structure_id}`} format="pdb"
        colorByPlddt={value.structure_source === "predicted"} selectedResidueId={id} hoveredResidueId={hovered} highlightResidueIds={highlights} onResidueSelect={onSelect} height={320} />
    : <EmptyState>이 MD 결과의 입력 구조를 확인할 수 없습니다.</EmptyState>);
  const tail = data ? descriptiveStats(data.rmsd_series.slice(Math.floor(data.rmsd_series.length / 2)).map(row => row.rmsd_angstrom)) : null;
  const estimatedSteps = validParameters && protocol && !protocolError ? Math.round(Number(duration) * 1_000_000 / protocol.timestep_fs) : null;
  const currentSource = info.data?.sources.find(item => item.id === data?.structure_source);
  const previousStructure = data && currentSource && (currentSource.structure_id !== data.structure_id || currentSource.pdb_sha256 !== data.pdb_sha256);

  return <div className="min-w-0 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-heading-sm font-bold text-fg-bolder">분자동역학(MD)</h2>
        {!data && summary?.adapter_mode === "mock" && <DataBadge kind="sample" detail="모드 · 화면 검증용" />}
      </div>
      <Button variant="tertiary" size="sm" aria-expanded={settingsExpanded} aria-controls="md-settings" onClick={() => setSettingsOpen(!settingsExpanded)}>
        실행 · 파일 교환 설정 {settingsExpanded ? "접기" : "펼치기"}
      </Button>
    </div>
    <MdJobStatus job={mdJob} pendingJobId={pending ? submittedJobId : null} />
    <LoadFeedback resource={info} label="MD 구조·내보내기 정보" />
    <div id="md-settings" hidden={!settingsExpanded}>
    <div className="grid min-w-0 gap-4 xl:grid-cols-2">
      <Card>
        <form aria-label="MD 실행 설정" onSubmit={event => void simulate(event)} className="space-y-3">
          <h3 className="text-heading-xs font-bold">MD 실행</h3>
          <label className={`${labelTextClass} block`}>대상 구조
            <select className={`${inputClass} mt-1 w-full`} value={activeSource} disabled={blocked}
              onChange={event => setSource(event.target.value as MdStructureSource)}>
              {Object.entries(MD_SOURCE_LABEL).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
          </label>
          {option && <p role="status" className="text-body-xs text-fg-subtle">{option.available ? `${option.num_residues}개 잔기 · 체인 ${(option.chain_ids ?? []).map(id => id || "∅").join(", ")}` : option.reason}</p>}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="min-w-0 space-y-2">
              <label className={`${labelTextClass} block`}>시뮬레이션 시간 (ns)
                <input type="number" min={0.01} max={100} step="any" required value={duration} disabled={blocked}
                  className={`${inputClass} mt-1 w-full font-mono`} onChange={event => setDuration(event.target.value)} />
              </label>
              <div className="flex flex-wrap gap-2" role="group" aria-label="시뮬레이션 시간 빠른 선택">
                {[["0.1", "0.1 ns 빠른 확인"], ["1", "1.0 ns 기본"], ["10", "10 ns 긴 실행"]].map(([value, label]) =>
                  <Button key={value} type="button" size="xs" variant="tertiary" disabled={blocked} onClick={() => setDuration(value)}>{label}</Button>)}
              </div>
            </div>
            <div className="min-w-0 space-y-2">
              <label className={`${labelTextClass} block`}>온도 (K)
                <input type="number" min={0} step="any" required value={temperature} disabled={blocked}
                  className={`${inputClass} mt-1 w-full font-mono`} onChange={event => setTemperature(event.target.value)} />
              </label>
              <div className="flex flex-wrap gap-2" role="group" aria-label="온도 빠른 선택">
                {[["300", "300 K 기본"], ["310", "310 K"]].map(([value, label]) =>
                  <Button key={value} type="button" size="xs" variant="tertiary" disabled={blocked} onClick={() => setTemperature(value)}>{label}</Button>)}
              </div>
            </div>
          </div>
          <p className="text-body-xs text-fg-subtle">빠른 선택은 입력 편의용입니다. 적절한 시간·온도는 분석 대상과 목적에 따라 결정합니다.</p>
          <p className="text-body-xs text-fg-subtle">시간 0.01–100 ns · 기본 온도 300 K. 이 설정은 외부 패키지 내보내기에도 적용됩니다.</p>
          <MdRuntimeControls runId={run.id} value={computePlatform} onChange={setComputePlatform} disabled={blocked} mock={summary?.adapter_mode === "mock"} />
          <LoadFeedback resource={protocolInfo} label="MD 고급 프로토콜" />
          {protocolInfo.data && <MdProtocolSettings info={protocolInfo.data} inputs={protocolInputs} onChange={setProtocolInputs} disabled={blocked} />}
          {protocolInfo.data && protocolError && <Alert tone="danger" compact>{protocolError}</Alert>}
          <div className="space-y-1 rounded-md bg-gray-5 p-3 text-body-xs" aria-label="MD 기본 프로토콜">
            <p>{estimatedSteps !== null && protocol ? `본 계산: ${estimatedSteps.toLocaleString()} steps · Δt = ${protocol.timestep_fs} fs · ${temperature} K · 실제 ${estimatedSteps * protocol.timestep_fs / 1_000_000} ns` : "유효한 실행 조건을 입력하면 스텝 수를 계산합니다."}</p>
            {protocol && estimatedSteps !== null && <>
              <p>리포트 주기: {protocol.report_interval.toLocaleString()} steps ({protocol.report_interval * protocol.timestep_fs / 1000} ps) · 예상 {Math.ceil(estimatedSteps / protocol.report_interval) + 1} frames (초기·마지막 프레임 포함)</p>
              <p>평형화: NVT {Math.round(protocol.nvt_equilibration_ps * 1000 / protocol.timestep_fs).toLocaleString()} steps → NPT {Math.round(protocol.npt_equilibration_ps * 1000 / protocol.timestep_fs).toLocaleString()} steps → 본 계산 {protocol.npt_equilibration_ps > 0 ? "NPT" : "NVT"}</p>
              <p>설정한 ns는 본 계산 시간입니다. 평형화 구간은 RMSD/RMSF 분석에서 제외합니다.</p>
            </>}
            <details><summary className="cursor-pointer">내장 실행·내보내기 기본 시스템 프로토콜</summary>
              <p className="mt-2">AMBER14 (amber14-all.xml) + TIP3P · PME · HBonds 구속 · LangevinMiddleIntegrator · 마찰 1 ps⁻¹ · 에너지 최소화 후 평형화·본 계산. 이 모델 구성은 현재 고정이며 용매·시간·압력 조건은 고급 설정에서 조절합니다.</p>
              <p>{summary?.adapter_mode === "mock" ? "샘플 데이터 환경은 이 물리 계산을 수행하지 않습니다. " : ""}외부 결과의 실제 설정은 해당 요약 JSON을 확인하세요.</p>
            </details>
          </div>
          {summary?.adapter_mode === "mock" && <p className="text-body-xs text-fg-warning">Mock은 합성 예시값을 사용합니다. 물리적 MD 계산 결과가 아닙니다.</p>}
          <Button type="submit" icon={<Play />} busy={busy === "simulate"} disabled={!canExecute}>분자동역학(MD) 실행</Button>
          {activeJob && activeJob.job_type !== "MD_SIMULATION" && <p role="status" className="text-body-xs text-fg-info">진행 중인 작업이 끝난 뒤 MD 실행·가져오기를 할 수 있습니다.</p>}
        </form>
      </Card>
      <Card>
        <section aria-label="외부 GPU 파일 교환" className="space-y-3">
          <h3 className="text-heading-xs font-bold">외부 GPU · OpenMM 파일 교환</h3>
          <p className="text-body-xs text-fg-subtle">입력 PDB와 실행 스크립트를 내보낸 뒤, 외부 실행 결과를 가져옵니다. 실행 방법은 ZIP의 사용안내.txt에서 확인하세요.</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" icon={<Download />} busy={busy === "export"} disabled={!canExecute} onClick={() => void createExport()}>OpenMM 패키지 준비</Button>
            {matchedExport && <LinkButton href={artifactDownloadUrl(matchedExport.artifact_id)} icon={<Download />}>MD 패키지 다운로드</LinkButton>}
          </div>
          <form aria-label="외부 MD 결과 가져오기" onSubmit={event => void importResult(event)} className="space-y-3 border-t border-line pt-3">
            {history.length > 0 && <label className={`${labelTextClass} block`}>MD 내보내기 이력
              <select className={`${inputClass} mt-1 w-full`} value={matchedExport?.exchange_id ?? ""} disabled={blocked}
                onChange={event => setExchangeId(event.target.value)}>
                <option value="">내보내기 ID 직접 입력</option>
                {history.map(item => <option key={item.exchange_id} value={item.exchange_id}>{formatTime(item.created_at)} · {MD_SOURCE_LABEL[item.structure_source]} · {item.num_residues}개 · {item.exchange_id.slice(-8)}</option>)}
              </select>
            </label>}
            <label className={`${labelTextClass} block`}>MD 내보내기 ID
              <input value={activeExchangeId} maxLength={50} required disabled={blocked} className={`${inputClass} mt-1 w-full font-mono text-body-xs`}
                onChange={event => setExchangeId(event.target.value)} placeholder="manifest.json의 exchange_id" />
            </label>
            <div className="grid min-w-0 gap-3 sm:grid-cols-2">
              <label className={`${labelTextClass} min-w-0`}>MD 요약 JSON (필수)
                <FileInput aria-label="MD 요약 JSON" accept=".json" aria-required="true" disabled={blocked} className="mt-1"
                  file={summaryFile} onFileChange={setSummaryFile} />
              </label>
              <label className={`${labelTextClass} min-w-0`}>MD 상태 로그 CSV (선택)
                <FileInput aria-label="MD 상태 로그 CSV" accept=".csv" disabled={blocked} className="mt-1"
                  file={logFile} onFileChange={setLogFile} />
              </label>
            </div>
            <p className="text-body-xs text-fg-subtle">md_summary.json · md_state_log.csv · 파일당 최대 20MB. 내보낸 구조의 잔기 좌표와 입력 해시를 검증합니다. 이전 패키지도 해당 내보내기 ID로 가져올 수 있습니다.</p>
            <Button type="submit" icon={<Upload />} busy={busy === "import"} disabled={blocked || !summaryFile || !activeExchangeId.trim()}>MD 결과 검증·가져오기</Button>
          </form>
        </section>
      </Card>
    </div>
    </div>
    {error && <Alert tone="danger" live="assertive">{error}</Alert>}
    <LoadFeedback resource={{ ...result, data }} label="MD 결과" />
    {!data && !result.loading && !result.error && <EmptyState>현재 구조에 연결된 MD 결과가 없습니다. MD를 실행하거나 외부 결과를 가져오세요.</EmptyState>}
    {data && <section aria-label="MD 결과" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-heading-xs font-bold">MD 결과 요약</h3>
          {data.is_mock && <DataBadge kind="sample" detail="결과" />}
          {data.is_placeholder && <Badge tone="warning">자리표시자 · 합성 데이터</Badge>}
          <span className="text-body-xs text-fg-subtle">{data.structure_source ? MD_SOURCE_LABEL[data.structure_source] : "구조 소스 미확인"} · {data.temperature_k} K · <time dateTime={data.created_at}>{formatTime(data.created_at)}</time></span>
        </div>
        <div className="flex flex-wrap gap-2">
          <LinkButton size="xs" href={artifactDownloadUrl(data.summary_artifact_id)}>MD 요약 JSON</LinkButton>
          {data.log_csv_artifact_id && <LinkButton size="xs" href={artifactDownloadUrl(data.log_csv_artifact_id)}>MD 상태 로그 CSV</LinkButton>}
        </div>
      </div>
      {(data.is_mock || data.is_placeholder) && <Alert tone="warning" compact>화면 검증용 합성 데이터입니다. 안정성 판단의 근거로 사용하지 마세요.</Alert>}
      {data.execution && <p className="text-body-xs">실제 실행 플랫폼: {data.execution.platform} · 요청: {data.execution.requested_platform}{data.execution.properties.DeviceName && ` · ${data.execution.properties.DeviceName}`}</p>}
      <MdProtocolRecord protocol={data.protocol} fields={protocolInfo.data?.fields} mock={data.is_mock} ensemble={data.production_ensemble} />
      {previousStructure && <Alert tone="info" compact>이 결과는 이전 입력 구조의 스냅샷에 연결되어 있습니다. 아래 3D 뷰어도 해당 구조를 표시합니다.</Alert>}
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[["평균 RMSD", `${data.mean_rmsd_angstrom.toFixed(2)} Å`], ["최종 RMSD", `${data.final_rmsd_angstrom.toFixed(2)} Å`],
          ["평균 RMSF", `${data.mean_rmsf_angstrom.toFixed(2)} Å`], ["시뮬레이션 시간", `${data.duration_ns} ns`]].map(([label, value]) =>
          <div key={label} className="rounded-lg border border-line bg-surface px-3 py-2"><dt className="text-label-sm text-fg-subtle">{label}</dt><dd className="mt-1 font-mono text-heading-sm font-bold text-fg-bolder">{value}</dd></div>)}
      </dl>
      <MdResidueExplorer key={data.job_id} data={data} selected={selected} onSelect={select} confidence={confidenceScores} renderStructure={structureRenderer}
        rmsd={<Card><h4 className="text-heading-xs font-bold">시간별 RMSD 추이</h4>
          {tail && <p className="mt-2 text-body-xs">후반부 50% 프레임 RMSD {tail.mean.toFixed(2)} ± {tail.sd.toFixed(2)} Å (SD, 분모 n)</p>}
          <RmsdChart series={data.rmsd_series} />
          <p className="text-body-xs text-fg-subtle">초기 프레임 기준 변위의 기술통계입니다. 후반부 통계만으로 평형화·수렴을 확정하지 않습니다.</p>
        </Card>} />
    </section>}
  </div>;
}
