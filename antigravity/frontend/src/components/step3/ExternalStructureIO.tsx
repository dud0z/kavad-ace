import { useMemo, useState, type FormEvent } from "react";
import { Download, Upload } from "lucide-react";
import {
  artifactDownloadUrl,
  exportExternalInput,
  getExternalExchange,
  importExternalResult,
  type ExternalExport,
  type ExternalSequenceSource,
} from "../../api";
import { useLoader } from "../../hooks/useLoader";
import { useToast } from "../../context/toastContext";
import { errorText } from "../../lib/format";
import { inputClass, labelTextClass, textareaClass } from "../../lib/styles";
import { LoadFeedback } from "../LoadFeedback";
import { Alert, Button, FileInput, HelpTooltip, LinkButton, Modal, ModalActions, ToggleChip } from "../ui";

export function ExternalStructureIO({ runId, onImported, onClose }: { runId: number; onImported: () => Promise<void>; onClose: () => void }) {
  const toast = useToast();
  const info = useLoader(() => getExternalExchange(runId), [runId]);
  const [selectedSource, setSelectedSource] = useState<ExternalSequenceSource | null>(null);
  const [customSequence, setCustomSequence] = useState("");
  const [customLabel, setCustomLabel] = useState("");
  const [exported, setExported] = useState<ExternalExport | null>(null);
  const [exchangeId, setExchangeId] = useState("");
  const [pdb, setPdb] = useState<File | null>(null);
  const [scores, setScores] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sources = info.data?.sources;
  const activeSource: ExternalSequenceSource = selectedSource ?? info.data?.default_source ?? "profile_cvv";
  const currentOption = useMemo(
    () => sources?.find((item) => item.id === activeSource),
    [sources, activeSource],
  );

  const exportHistory = useMemo(() => {
    const list = info.data?.exports ?? (info.data?.latest_export ? [info.data.latest_export] : []);
    if (!exported) return list;
    return [exported, ...list.filter((item) => item.exchange_id !== exported.exchange_id)];
  }, [info.data, exported]);

  const latest = exported ?? info.data?.latest_export ?? exportHistory[0] ?? null;
  const activeExchangeId = exchangeId || latest?.exchange_id || "";
  const matchedExport = exportHistory.find((item) => item.exchange_id === activeExchangeId);

  const canExport = activeSource === "custom"
    ? customSequence.trim().length >= 10
    : (currentOption ? currentOption.available : true);

  const createExport = async () => {
    if (busy || !canExport) return;
    setBusy(true); setError(null);
    try {
      const hasCustomOptions = Boolean(sources?.length);
      const result = hasCustomOptions
        ? await exportExternalInput(runId, {
          sequence_source: activeSource,
          custom_sequence: activeSource === "custom" ? customSequence : undefined,
          custom_label: activeSource === "custom" && customLabel.trim() ? customLabel.trim() : undefined,
        })
        : await exportExternalInput(runId);
      setExported(result);
      setExchangeId(result.exchange_id);
      toast.success("입력 ZIP을 준비했습니다.");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const id = activeExchangeId;
    if (busy || !pdb || !scores || !id) return;
    setBusy(true); setError(null);
    try {
      const result = await importExternalResult(runId, id, pdb, scores);
      await onImported();
      toast.success(result.already_imported ? "이미 가져온 파일입니다. 기존 이력을 유지했습니다." : "외부 결과를 검증하고 저장했습니다.");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };

  const displayLabel = currentOption?.label ?? info.data?.label;
  const displayResidues = activeSource === "custom"
    ? customSequence.replace(/\s+/g, "").length
    : (currentOption?.num_residues ?? info.data?.num_residues);

  return <Modal title="Colab 입력·결과 파일 교환" size="lg" onClose={() => { if (!busy) onClose(); }}>
    <div className="space-y-5">
      <LoadFeedback resource={info} label="외부 파일 교환 정보" />
      {info.data && !info.data.available && <Alert tone="info">{info.data.message}</Alert>}
      {info.data?.available && <>
        <section aria-label="Colab 입력 내보내기" aria-busy={busy} className="space-y-3 rounded-lg border border-line p-4">
          <div className="flex items-center gap-1">
            <h3 className="text-heading-xs font-bold">1. 입력 내보내기</h3>
            <HelpTooltip label="입력 내보내기" content="분석 서열을 내보내 외부 도구에서 실행한 뒤 같은 모델의 구조(.pdb)와 점수(.json) 파일을 가져옵니다. ZIP에는 query.fasta, 입력 해시·분석 ID를 담은 manifest.json, 사용 안내가 들어 있습니다." />
          </div>
          {sources && sources.length > 0 && (
            <fieldset className="space-y-1.5">
              <legend className={labelTextClass}>내보낼 서열 선택</legend>
              <div className="flex flex-wrap gap-1.5">
                {sources.map((opt) => (
                  <ToggleChip
                    key={opt.id}
                    pressed={activeSource === opt.id}
                    onClick={() => { if (!busy) { setSelectedSource(opt.id); setError(null); } }}
                  >
                    {opt.title}{opt.num_residues ? ` (${opt.num_residues} aa)` : ""}
                  </ToggleChip>
                ))}
              </div>
              {currentOption && !currentOption.available && currentOption.reason && (
                <p role="status" className="text-body-xs text-fg-warning">{currentOption.reason}</p>
              )}
            </fieldset>
          )}
          {activeSource === "custom" ? (
            <div className="space-y-2">
              <label className={`${labelTextClass} block`}>
                입력 설명 (선택)
                <input
                  className={`${inputClass} mt-1 w-full`}
                  maxLength={120}
                  value={customLabel}
                  disabled={busy}
                  onChange={(e) => setCustomLabel(e.target.value)}
                  placeholder="예: 공개 레코드 식별자"
                />
              </label>
              <label className={`${labelTextClass} block`}>
                아미노산 서열 직접 입력 <span className="font-normal text-fg-muted">(표준 아미노산 10자 이상)</span>
                <textarea
                  rows={3}
                  value={customSequence}
                  disabled={busy}
                  onChange={(e) => setCustomSequence(e.target.value.toUpperCase().replace(/\s+/g, ""))}
                  placeholder="MKTIIALSYIFCLVFAQKLPGNDNSTATLCLGHHAVPNGTLVKTIT…"
                  className={`${textareaClass} mt-1 w-full font-mono resize-y`}
                />
              </label>
              <p className="text-body-xs text-fg-subtle">현재 길이: {displayResidues ?? 0}개 잔기</p>
            </div>
          ) : (
            displayLabel && (
              <p className="text-body-sm">
                {displayLabel}
                {displayResidues ? ` · ${displayResidues}개 잔기` : ""}
              </p>
            )
          )}
          <div className="flex flex-wrap gap-2">
            <Button icon={<Download />} busy={busy} disabled={!canExport} onClick={() => void createExport()}>입력 ZIP 준비</Button>
            {latest && <LinkButton href={artifactDownloadUrl(latest.artifact_id)} icon={<Download />}>입력 ZIP 다운로드</LinkButton>}
            <a className="inline-flex items-center text-label-sm text-link underline" href="https://github.com/sokrypton/ColabFold" target="_blank" rel="noopener noreferrer">공식 ColabFold 노트북 안내<span className="sr-only"> (새 창)</span></a>
          </div>
          {latest && <p className="break-all font-mono text-body-xs text-fg-subtle">내보내기 ID: {latest.exchange_id}</p>}
        </section>
        <form aria-label="Colab 결과 가져오기" onSubmit={event => void submit(event)} className="space-y-3 rounded-lg border border-line p-4">
          <div className="flex items-center gap-1">
            <h3 className="text-heading-xs font-bold">2. 결과 가져오기</h3>
            <HelpTooltip label="결과 가져오기" content="결과 ZIP을 압축 해제하고 같은 모델의 PDB와 scores JSON을 선택하세요. 각 5MB 이내이며 내보낸 서열·잔기 수·pLDDT를 대조합니다. 없는 pTM·PAE는 미확인으로 표시합니다." />
          </div>
          {exportHistory.length > 1 && (
            <label className={`${labelTextClass} block`}>
              내보내기 이력에서 선택
              <select
                className={`${inputClass} mt-2 w-full font-mono text-body-xs`}
                value={matchedExport ? matchedExport.exchange_id : ""}
                disabled={busy}
                onChange={(e) => { if (e.target.value) setExchangeId(e.target.value); }}
              >
                {exportHistory.map((item) => (
                  <option key={item.exchange_id} value={item.exchange_id}>
                    {item.exchange_id} · {item.label ?? item.accession} ({item.num_residues} aa)
                  </option>
                ))}
              </select>
            </label>
          )}
          <div>
            <div className="flex items-center gap-1"><label htmlFor="exchange-id" className="text-label-sm font-medium">내보내기 ID</label><HelpTooltip compact label="내보내기 ID" content="최근 내보내기를 기본으로 사용합니다. 이전 파일이라면 manifest.json의 exchange_id를 선택하거나 입력하세요." /></div>
            <input id="exchange-id" className={`${inputClass} mt-2 w-full font-mono`} maxLength={64} value={activeExchangeId} disabled={busy} onChange={e => setExchangeId(e.target.value)} />
          </div>
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            <label className={`${labelTextClass} min-w-0`}>구조 PDB <span className="font-normal text-fg-subtle">(.pdb · 최대 5MB)</span><FileInput aria-label="구조 PDB" accept=".pdb" disabled={busy} className="mt-2" file={pdb} onFileChange={setPdb} /></label>
            <label className={`${labelTextClass} min-w-0`}>점수 JSON <span className="font-normal text-fg-subtle">(.json · 최대 5MB)</span><FileInput aria-label="점수 JSON" accept=".json" disabled={busy} className="mt-2" file={scores} onFileChange={setScores} /></label>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" icon={<Upload />} busy={busy} disabled={!pdb || !scores || !activeExchangeId}>검증 후 결과 가져오기</Button>
            <HelpTooltip label="결과 반영 범위" content="가져온 결과를 현재 구조 예측 화면에 표시합니다. 이전 파일은 이력에 보존하며, 이전 구조에 연결된 에피토프 결과는 현재 결과에서 제외합니다." />
          </div>
        </form>
      </>}
      {error && <Alert tone="danger" live="assertive">{error}</Alert>}
      <ModalActions><Button variant="tertiary" disabled={busy} onClick={onClose}>닫기</Button></ModalActions>
    </div>
  </Modal>;
}
