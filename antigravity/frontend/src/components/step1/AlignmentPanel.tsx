import { useState } from "react";
import { AlertTriangle, Check, Info, Play } from "lucide-react";
import { getAlignmentResult, triggerAlignment, type AlignmentOptions } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { errorText } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { checkClass, inputClass, labelTextClass, textareaClass } from "../../lib/styles";
import { useLoader } from "../../hooks/useLoader";
import { Badge, Button, Card, EmptyState, ExpandableSection, SectionHeader, ToggleChip } from "../ui";
import { MsaViewer } from "./MsaViewer";
import type { ReferenceChoice } from "./Step1SequenceView";
import { LoadFeedback } from "../LoadFeedback";
import { ActiveJobNotice } from "../JobWaitNotice";
import { DataBadge } from "../DataBadge";

export function AlignmentPanel({ reference, onReferenceChange }: {
  reference: ReferenceChoice; onReferenceChange: (r: ReferenceChoice) => void;
}) {
  const { run, summary, jobs, dataVersion, refresh } = useRunWorkspace();
  const toast = useToast();
  // 조회 가능한 정렬 결과가 없으면 요청하지 않는다 (불필요한 404 방지)
  const hasAlignment = Boolean(summary?.alignment?.result_job_id);
  const result = useLoader(
    () => (hasAlignment ? getAlignmentResult(run.id) : Promise.resolve(null)),
    [run.id, dataVersion, hasAlignment],
  );
  const [maxSeq, setMaxSeq] = useState(100);
  const [engine, setEngine] = useState<AlignmentOptions["engine"]>("auto");
  const [sources, setSources] = useState<{ NCBI: boolean; GISAID: boolean }>({ NCBI: true, GISAID: true });
  const [customName, setCustomName] = useState("");
  const [customSeq, setCustomSeq] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const cvv = run.profile_snapshot_json.cvv_config;
  const running = jobs.some((j) => j.job_type === "ALIGNMENT" && isActiveJobStatus(j.status));
  const queued = jobs.some((j) => j.job_type === "ALIGNMENT" && j.status === "QUEUED");
  const total = summary?.sequences.total ?? 0;

  const refMode = reference.spec.type;
  const setRefMode = (mode: "profile" | "custom") => {
    if (mode === "profile") onReferenceChange({ spec: { type: "profile" }, label: "프로파일 CVV" });
    else onReferenceChange({ spec: { type: "custom", name: customName, sequence: customSeq }, label: "사용자 지정" });
  };

  const start = async () => {
    const chosen = Object.entries(sources).filter(([, v]) => v).map(([k]) => k as "NCBI" | "GISAID");
    if (!chosen.length) {
      toast.error("출처를 하나 이상 선택하세요");
      return;
    }
    const spec = refMode === "custom" ? { type: "custom" as const, name: customName || "Custom reference", sequence: customSeq } : reference.spec;
    setSubmitting(true);
    try {
      const res = await triggerAlignment(run.id, {
        max_sequences: maxSeq, engine, reference: spec, sources: chosen.length === 2 ? null : chosen,
      });
      toast.info("정렬 작업을 등록했습니다", res.job_id);
      await refresh();
    } catch (err) {
      toast.error("정렬 요청 실패", errorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  const data = result.data;
  return (
    <Card className="flex flex-col lg:h-full">
      <SectionHeader
        title="다중 서열 정렬 (MSA) · 참조(CVV) 비교"
        subtitle={<>프로파일 CVV: <strong className="text-fg">{cvv?.name ?? "없음"}</strong>{cvv?.accession && <> · {cvv.accession}</>} <span className="text-fg-muted font-normal">(비교 기준 서열이며 적합성 판단은 연구자 몫)</span></>}
        subtitleInline
      />

      {/* 정렬 설정은 한 줄 도구 막대로 두어 결과(MSA)가 화면 대부분을 쓰게 한다 */}
      <LoadFeedback resource={result} label="저장된 정렬 결과" />
      <div className="shrink-0 flex flex-wrap items-end gap-x-4 gap-y-3 p-3 rounded-lg bg-surface-subtle border border-line mb-3">
        <fieldset className="min-w-0">
          <legend className={labelTextClass}>참조 서열</legend>
          <div className="flex flex-wrap items-center gap-1.5 min-h-10">
            {(["profile", "custom"] as const).map((m) => (
              <ToggleChip key={m} pressed={refMode === m} disabled={m === "profile" && !cvv?.sequence?.trim()} onClick={() => setRefMode(m)}>
                {m === "profile" ? `프로파일 CVV${cvv?.sequence?.trim() ? "" : " (미등록)"}` : "직접 입력"}
              </ToggleChip>
            ))}
            {refMode === "sequence" && (
              <span className="inline-flex items-center gap-1 h-8 px-2.5 rounded-sm border border-primary-50 bg-primary-5 text-label-sm font-bold text-primary-60">
                <Check aria-hidden className="size-3.5" />서열: {reference.label}
              </span>
            )}
            {refMode !== "custom" && (
              <span className="text-body-xs text-fg-muted">서열 목록의 '참조로'로 특정 서열 지정 가능</span>
            )}
          </div>
        </fieldset>
        <div className="w-28">
          <label htmlFor="align-max" className={labelTextClass}>최대 서열 수</label>
          <input id="align-max" type="number" min={1} max={500} value={maxSeq}
            onChange={(e) => setMaxSeq(Math.max(1, Math.min(500, Number(e.target.value) || 1)))} className={`${inputClass} w-full`} />
        </div>
        <div className="w-44">
          <label htmlFor="align-engine" className={labelTextClass}>엔진</label>
          <select id="align-engine" value={engine} onChange={(e) => setEngine(e.target.value as AlignmentOptions["engine"])} className={`${inputClass} w-full`}>
            <option value="auto">자동 (MAFFT 우선)</option>
            <option value="mafft">MAFFT 필수</option>
            <option value="builtin">내장 star</option>
          </select>
        </div>
        <fieldset>
          <legend className={labelTextClass}>출처</legend>
          <div className="flex gap-4 h-10 items-center">
            {(["NCBI", "GISAID"] as const).map((s) => (
              <label key={s} className="flex items-center gap-2 text-label-sm text-fg cursor-pointer">
                <input type="checkbox" className={checkClass} checked={sources[s]} onChange={(e) => setSources((v) => ({ ...v, [s]: e.target.checked }))} /> {s}
              </label>
            ))}
          </div>
        </fieldset>
        <Button onClick={start} busy={submitting || running} disabled={total === 0 || (refMode === "profile" && !cvv?.sequence?.trim()) || (refMode === "custom" && !customSeq.trim())}
          icon={<Play />} className="ml-auto">
          {queued ? "정렬 대기 중…" : running ? "정렬 실행 중…" : "정렬 · Identity 계산"}
        </Button>
        <ActiveJobNotice jobType="ALIGNMENT" className="basis-full" />
        {refMode === "custom" && (
          <div className="basis-full grid grid-cols-1 md:grid-cols-[minmax(0,14rem)_1fr] gap-2">
            <div><label htmlFor="align-ref-name" className={labelTextClass}>참조 이름 (선택)</label>
              <input id="align-ref-name" value={customName} onChange={(e) => setCustomName(e.target.value)} className={`${inputClass} w-full`} /></div>
            <div><label htmlFor="align-ref-seq" className={labelTextClass}>참조 단백질 서열 (필수)</label>
              <textarea id="align-ref-seq" value={customSeq} onChange={(e) => setCustomSeq(e.target.value)} rows={2} aria-describedby="align-ref-hint"
                className={`${textareaClass} w-full font-mono resize-y`} />
              <p id="align-ref-hint" className="mt-2 text-body-xs text-fg-subtle">공개 레코드의 기존 서열을 FASTA 헤더 없이 입력하세요.</p></div>
          </div>
        )}
      </div>

      {data ? (
        <div className="flex flex-col gap-2 lg:flex-1 lg:min-h-0">
          <div className="shrink-0 flex flex-wrap items-center gap-2 text-body-xs">
            <Badge tone={data.engine === "mafft" ? "success" : "warning"} title={data.engine_note}>{data.engine} · {data.engine_version}</Badge>
            <Badge>MSA {data.msa_length} cols</Badge>
            <Badge>정렬 {data.total_sequences} / 가용 {data.available_sequences}</Badge>
            {data.consensus_identity_to_reference !== null && <Badge tone="info">Consensus↔참조 {data.consensus_identity_to_reference}%</Badge>}
            {data.restricted && <DataBadge kind="restricted" detail="서열 포함 · 다운로드 차단" />}
            <span className="text-fg-subtle">참조: {data.reference.name}{data.reference_meta.accession ? ` (${data.reference_meta.accession})` : ""}</span>
          </div>
          {data.engine !== "mafft" && (
            <p className="shrink-0 flex items-start gap-1.5 text-body-xs text-fg-subtle"><Info aria-hidden className="size-4 mt-px text-warning-50 shrink-0" />{data.engine_note}</p>
          )}
          {data.excluded.length > 0 && (
            <p className="shrink-0 flex items-start gap-1.5 text-body-xs text-fg-danger">
              <AlertTriangle aria-hidden className="size-4 mt-px shrink-0" />
              정렬 제외 {data.excluded.length}건: {data.excluded.map((e) => `${e.name} (${e.reason})`).join(", ")}
            </p>
          )}
          <ExpandableSection title="다중 서열 정렬 표와 변이 차트" className="flex flex-col lg:flex-1 lg:min-h-0">
            <MsaViewer result={data} />
          </ExpandableSection>
        </div>
      ) : (
        <>
          {!result.loading && !result.error && <EmptyState>{total ? "아직 정렬이 실행되지 않았습니다." : "정렬할 서열이 없습니다."}</EmptyState>}
        </>
      )}
    </Card>
  );
}
