import { useMemo, useState } from "react";
import { CheckCircle2, Download, ExternalLink, Search, Star } from "lucide-react";
import {
  approveStructure, artifactDownloadUrl, getPdbCandidates, getRepresentativeStructure, triggerStructureSearch,
} from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { errorText, formatTime, identityTone } from "../../lib/format";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { checkClass, inputClass, labelTextClass, linkClass } from "../../lib/styles";
import { useLoader } from "../../hooks/useLoader";
import type { ChainInfo, StructureCandidate } from "../../types";
import { FilterBar, Alert, Badge, Button, Card, EmptyState, HelpTooltip, LinkButton, Modal } from "../ui";
import { ProteinViewer3D } from "./ProteinViewer3D";
import { LoadFeedback } from "../LoadFeedback";
import { ActiveJobNotice } from "../JobWaitNotice";
import { RunSetupButton } from "../RunSetupButton";
import { DataBadge } from "../DataBadge";

type SortKey = "resolution" | "release" | "identity";

function bestChain(c: StructureCandidate): ChainInfo | undefined {
  return c.metadata_json.chains?.find((ch) => ch.id === c.metadata_json.best_chain);
}

/** 기본 체인: 승인된 체인 > CVV 커버리지 최적 체인 > 첫 단백질 체인 */
function defaultChain(c: StructureCandidate | null): string | null {
  if (!c) return null;
  const ids = (c.metadata_json.chains ?? []).map((ch) => ch.id);
  if (c.is_representative && c.chain_id && ids.includes(c.chain_id)) return c.chain_id;
  return c.metadata_json.best_chain ?? ids[0] ?? null;  // 검증된 체인이 없으면 전체 구조 표시
}

export function Step2StructureView() {
  const { run, jobs, dataVersion, refresh } = useRunWorkspace();
  const toast = useToast();
  const rules = run.profile_snapshot_json.structure_rules ?? {};
  const candidates = useLoader(() => getPdbCandidates(run.id), [run.id, dataVersion]);
  const rep = useLoader(() => getRepresentativeStructure(run.id), [run.id, dataVersion]);

  const [query, setQuery] = useState(rules.query ?? "");
  const [maxResults, setMaxResults] = useState(8);
  const [maxRes, setMaxRes] = useState<string>(rules.max_resolution ? String(rules.max_resolution) : "");
  const [sortKey, setSortKey] = useState<SortKey>("identity");
  const [methodFilter, setMethodFilter] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [chainChoice, setChain] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState<"search" | "approve" | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);

  const searching = jobs.some((j) => j.job_type === "RCSB_SEARCH" && isActiveJobStatus(j.status));
  const searchQueued = jobs.some((j) => j.job_type === "RCSB_SEARCH" && j.status === "QUEUED");
  const extracting = jobs.some((j) => j.job_type === "CHAIN_EXTRACT" && isActiveJobStatus(j.status));
  const list = useMemo(() => candidates.data ?? [], [candidates.data]);
  const methods = useMemo(() => [...new Set(list.map((c) => c.experimental_method).filter(Boolean))] as string[], [list]);

  const sorted = useMemo(() => {
    const items = list.filter((c) => !methodFilter || c.experimental_method === methodFilter);
    const key = (c: StructureCandidate) => {
      if (sortKey === "resolution") return c.resolution ?? 99;
      if (sortKey === "release") return -Date.parse(c.metadata_json.release_date ?? "1970-01-01");
      const b = bestChain(c);
      return b ? -((b.coverage ?? 0) * 1000 + (b.identity_to_cvv ?? 0)) : 0;
    };
    return [...items].sort((a, b) => key(a) - key(b));
  }, [list, sortKey, methodFilter]);

  // 선택이 없으면 대표구조 > 정렬 첫 항목을 표시 (렌더 중 계산)
  const fallbackId = rep.data?.structure?.id ?? sorted[0]?.id ?? null;
  const selected = list.find((c) => c.id === selectedId) ?? list.find((c) => c.id === fallbackId) ?? null;
  const chainIds = (selected?.metadata_json.chains ?? []).map((c) => c.id);
  const chain = chainChoice && chainIds.includes(chainChoice) ? chainChoice : defaultChain(selected);

  const select = (c: StructureCandidate) => {
    setSelectedId(c.id);
    setChain(null);
    setComment("");
  };

  const search = async () => {
    setBusy("search");
    try {
      const res = await triggerStructureSearch(run.id, {
        query: query.trim() || undefined, max_results: maxResults, max_resolution: maxRes ? Number(maxRes) : null,
      });
      toast.info("RCSB 구조 검색 작업을 등록했습니다", res.job_id);
      await refresh();
      setSearchOpen(false);
    } catch (err) {
      toast.error("구조 검색 요청 실패", errorText(err));
    } finally {
      setBusy(null);
    }
  };

  const approve = async () => {
    if (!selected || !chain) return;
    setBusy("approve");
    try {
      const ch = selected.metadata_json.chains?.find((c) => c.id === chain);
      const text = comment.trim() || `${selected.pdb_id} 체인 ${chain} (${ch?.description ?? "-"}) 승인: 해상도 ${selected.resolution ?? "-"}Å, ` +
        `CVV identity ${ch?.identity_to_cvv ?? "-"}% / coverage ${ch?.coverage ?? "-"}%`;
      const res = await approveStructure(run.id, selected.id, chain, text);
      toast.success(`대표구조 ${res.pdb_id} 체인 ${res.chain_id} 승인`, "체인 추출 작업이 시작되었습니다.");
      await refresh();
    } catch (err) {
      toast.error("승인 실패", errorText(err));
    } finally {
      setBusy(null);
    }
  };

  const repInfo = rep.data;
  const extracted = repInfo?.structure?.metadata_json.extracted;
  const extractionTone = (s?: string) => s === "SUCCEEDED" ? "success" as const : s === "FAILED" || s === "UNVERIFIED" ? "danger" as const : "info" as const;

  // 각 열이 위에서부터 독립적으로 쌓이도록 해, 설정·승인 상태에 따른 빈 행을 만들지 않는다.
  return (
    <div className="flex flex-col gap-2 lg:h-full lg:min-h-0">
      {searchOpen && <Modal title="RCSB PDB 구조 검색" size="lg" onClose={() => setSearchOpen(false)}>
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
          <div className="basis-full flex items-center gap-1 text-body-sm text-fg">
              {run.profile_snapshot_json.name} · {run.profile_snapshot_json.target_protein}
              <HelpTooltip label="RCSB PDB 구조 후보 검색" content="단백질명, 유전자명 또는 PDB ID로 공개 구조 후보를 조회합니다. CVV가 있으면 기준 서열과 비교합니다." />
          </div>
          <div className="flex-1 min-w-[200px]">
            <label htmlFor="pdb-query" className={labelTextClass}>검색어 (full-text)</label>
            <input id="pdb-query" data-autofocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="단백질명, 유전자명 또는 PDB ID(예: 7LKH)를 입력하세요" className={`${inputClass} w-full`} />
          </div>
          <div>
            <label htmlFor="pdb-max" className={labelTextClass}>최대 건수</label>
            <input id="pdb-max" type="number" min={1} max={25} value={maxResults} onChange={(e) => setMaxResults(Math.max(1, Math.min(25, Number(e.target.value) || 1)))} className={`${inputClass} w-20`} />
          </div>
          <div>
            <label htmlFor="pdb-res" className={labelTextClass}>최대 해상도 (Å)</label>
            <input id="pdb-res" type="number" step="0.1" min={0} value={maxRes} onChange={(e) => setMaxRes(e.target.value)} placeholder="제한 없음" className={`${inputClass} w-28`} />
          </div>
          <Button onClick={search} busy={busy === "search" || searching} icon={<Search />}>
            {searchQueued ? "검색 대기 중…" : searching ? "검색 중…" : "검색 실행"}
          </Button>
          <ActiveJobNotice jobType="RCSB_SEARCH" className="basis-full" />
        </div>
      </Modal>}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 lg:flex-1 lg:min-h-[500px]">
        <div className="lg:col-span-7 flex flex-col gap-2 min-w-0 lg:min-h-0">
          <section aria-labelledby="pdb-search-title" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface px-3 py-2">
            <h2 id="pdb-search-title" className="text-heading-xs font-bold text-fg-bolder">RCSB PDB 구조 후보 검색</h2>
            <RunSetupButton label="구조 검색 설정·실행" icon={<Search />} onClick={() => setSearchOpen(true)}
              activeLabel={searchQueued ? "구조 검색 대기 중" : searching ? "구조 검색 중" : null}
              emphasized={Boolean(candidates.data) && list.length === 0 && !repInfo?.has_representative} />
          </section>
          {(rep.loading || rep.error || repInfo?.has_representative) && <div className="min-w-0 shrink-0">
            <LoadFeedback resource={rep} label="저장된 대표구조" />
            {repInfo?.has_representative && repInfo.structure && (
              <Alert tone="success" compact className="shrink-0 px-3 py-1.5"
                action={extracted && extracted.chain_id === repInfo.structure.chain_id ? (
                  <LinkButton href={artifactDownloadUrl(extracted.artifact_id)} variant="primary" size="xs" icon={<Download />}>
                    추출 체인 ({extracted.residues} 잔기 · {extracted.format.toUpperCase()})
                  </LinkButton>
                ) : undefined}>
                <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <strong className="text-fg-bolder">승인된 대표구조: {repInfo.structure.pdb_id} · 체인 {repInfo.structure.chain_id}</strong>
                  {repInfo.extraction && <Badge tone={extractionTone(repInfo.extraction.status)}>추출 {repInfo.extraction.status}</Badge>}
                  <HelpTooltip compact label="대표구조 승인 이력" content={<>
                    <span>승인자 {repInfo.approval?.user_name ?? "미확인"} · {formatTime(repInfo.approval?.created_at)}</span>
                    {repInfo.approval?.comment && <span className="block mt-1">{repInfo.approval.comment}</span>}
                  </>} />
                  {(repInfo.extraction?.status === "FAILED" || repInfo.extraction?.status === "UNVERIFIED") && (
                    <span className="text-fg-danger font-medium">{repInfo.extraction.error_message}</span>
                  )}
                </span>
              </Alert>
          )}
            </div>}

          <div className="h-[360px] md:h-[440px] lg:h-auto lg:flex-1 lg:min-h-[360px]">
            {selected ? (
              <ProteinViewer3D structureId={selected.id} pdbId={selected.pdb_id} format={selected.file_format ?? "pdb"} highlightChain={chain} height="100%" />
            ) : (
              <div className="h-full rounded-xl border border-dashed border-line-strong bg-surface flex flex-col items-center justify-center gap-3 p-4 text-center text-body-sm text-fg-subtle">
                <p>{list.length ? "후보 구조를 선택하세요." : candidates.loading ? "구조 목록을 불러오는 중…" : candidates.error ? "구조 목록 조회에 실패했습니다. 오른쪽에서 다시 시도해주세요." : "구조 검색을 실행하세요."}</p>
                {list.length === 0 && searching && <ActiveJobNotice jobType="RCSB_SEARCH" />}
              </div>
            )}
          </div>
          {selected && (
            <div className="shrink-0 rounded-lg border border-line bg-surface px-3 py-2">
              <h3 className="text-label-sm font-bold text-fg-bolder truncate" title={selected.title}>{selected.pdb_id} · {selected.title}</h3>
              <p className="text-body-xs text-fg-subtle flex flex-wrap gap-x-2">
                <span>
                  {selected.experimental_method} · {selected.resolution ?? "-"} Å · 공개 {selected.metadata_json.release_date?.slice(0, 10) ?? "-"} ·
                  {" "}{(selected.metadata_json.organisms ?? []).join(", ") || "유래 생물종 정보 없음"}
                </span>
                <a href={`https://www.rcsb.org/structure/${selected.pdb_id}`} target="_blank" rel="noreferrer"
                  className={`inline-flex items-center gap-1 ${linkClass}`}>
                  RCSB에서 보기 <ExternalLink aria-hidden className="size-3.5" /><span className="sr-only">(새 창)</span>
                </a>
              </p>
            </div>
          )}
        </div>

        <div className="lg:col-span-5 flex flex-col gap-3 min-w-0 lg:min-h-0">
          <Card className="p-3 md:p-4 flex flex-col lg:flex-1 lg:min-h-[150px]" labelledBy="pdb-candidates-title">
            <h2 id="pdb-candidates-title" className="shrink-0 border-b border-line pb-2 text-heading-xs font-bold text-fg-bolder">후보 구조 ({candidates.data ? sorted.length : "—"})</h2>
            {/* 후보가 있을 때만 걸러 내고 정렬하는 띠를 보여 준다. */}
            {list.length > 0 && <FilterBar label="후보 구조 필터·정렬" className="my-2 items-center">
                <span className="text-label-xs font-medium text-fg-subtle">실험법</span>
                <select aria-label="실험법 필터" value={methodFilter} onChange={(e) => setMethodFilter(e.target.value)} className={`${inputClass} h-8 max-w-full min-w-0 px-2 text-label-xs`}>
                  <option value="">전체 실험법</option>
                  {methods.map((m) => <option key={m} value={m}>{m}</option>)}
                </select>
                <span className="text-label-xs font-medium text-fg-subtle">정렬</span>
                <select aria-label="정렬 기준" value={sortKey} onChange={(e) => setSortKey(e.target.value as SortKey)} className={`${inputClass} h-8 max-w-full min-w-0 px-2 text-label-xs`}>
                  <option value="identity">CVV 커버리지순</option>
                  <option value="resolution">해상도순</option>
                  <option value="release">최신 공개순</option>
                </select>
            </FilterBar>}
            <LoadFeedback resource={candidates} label="구조 후보 목록" />
            {sorted.length === 0 ? (!candidates.loading && !candidates.error && <EmptyState>후보 구조가 없습니다.</EmptyState>) : (
              <ul aria-label="후보 구조 목록" className="relative space-y-2 max-h-72 lg:max-h-none lg:flex-1 lg:min-h-0 overflow-y-auto p-0.5 -m-0.5">
                {sorted.map((c) => {
                  const b = bestChain(c);
                  const isSel = selected?.id === c.id;
                  return (
                    <li key={c.id}>
                      <button type="button" onClick={() => select(c)} aria-pressed={isSel}
                        className={`w-full text-left px-3 py-2 rounded-lg border transition-colors focus-inset ${isSel
                          ? "bg-primary-5 border-primary-50 shadow-[inset_0_0_0_1px_var(--color-primary-50)]"
                          : "bg-surface border-line hover:bg-gray-5 hover:border-line-strong"}`}>
                        <span className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-bold text-label-md text-fg-primary font-mono">{c.pdb_id}</span>
                          <span className="flex flex-wrap items-center gap-1">
                            {c.is_mock && <DataBadge kind="sample" size="short" />}
                            {c.resolution && <Badge>{c.resolution} Å</Badge>}
                            {b && <Badge tone={identityTone(b.identity_to_cvv)} title={`최적 체인 ${b.id}: identity ${b.identity_to_cvv}% / coverage ${b.coverage}%`}>
                              {b.identity_to_cvv}% · cov {Math.round(b.coverage ?? 0)}%
                            </Badge>}
                            {c.is_representative && <Badge tone="success"><Star aria-hidden />대표</Badge>}
                          </span>
                        </span>
                        <span className="block text-body-xs text-fg line-clamp-1 mt-0.5">{c.title}</span>
                        <span className="block text-body-xs text-fg-muted font-mono">
                          {c.experimental_method} · 체인 {(c.metadata_json.chains ?? []).map((ch) => ch.id).join(",") || "?"} · {c.metadata_json.release_date?.slice(0, 10) ?? ""}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          {selected && (
            <Card className="shrink-0 p-3 md:p-4 space-y-2" labelledBy="approve-title">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <h2 id="approve-title" className="text-heading-xs font-bold text-fg-bolder flex items-center gap-1.5">
                  대표구조 승인 · 체인 선택
                  <HelpTooltip label="대표구조 승인" content="배지: CVV identity % · coverage % (참조 전장 대비 정렬 범위)" />
                </h2>
              </div>
              {(selected.metadata_json.chains ?? []).length === 0 ? (
                <Alert tone="warning" className="p-3 text-body-xs">체인 정보가 없는 이전 버전 데이터입니다. 구조 검색을 다시 실행하세요.</Alert>
              ) : (
                <fieldset>
                  <legend className="sr-only">승인할 체인</legend>
                  <div className="space-y-1 max-h-32 overflow-y-auto p-0.5 -m-0.5">
                    {(selected.metadata_json.chains ?? []).map((ch) => (
                      <label key={ch.id}
                        className={`flex flex-wrap items-center gap-2 px-2.5 py-1.5 rounded-md border cursor-pointer text-body-xs has-[input:focus-visible]:shadow-[0_0_0_2px_var(--color-focus)] ${chain === ch.id
                          ? "border-primary-50 bg-primary-5" : "border-line hover:bg-gray-5"}`}>
                        <input type="radio" name="chain" className={checkClass} checked={chain === ch.id} onChange={() => setChain(ch.id)} />
                        <span className="font-mono font-bold text-fg-bolder w-6">{ch.id}</span>
                        <span className="flex-1 min-w-[6rem] text-fg truncate" title={ch.description}>{ch.description ?? "-"}</span>
                        <span className="text-fg-muted font-mono">{ch.residues} aa</span>
                        {ch.identity_to_cvv !== undefined && <Badge tone={identityTone(ch.identity_to_cvv)}>{ch.identity_to_cvv}% · {Math.round(ch.coverage ?? 0)}%</Badge>}
                        {selected.metadata_json.best_chain === ch.id && <Badge tone="info">추천</Badge>}
                      </label>
                    ))}
                  </div>
                </fieldset>
              )}
              <div className="flex flex-col sm:flex-row gap-2">
                <label htmlFor="approve-comment" className="sr-only">승인 근거 (선택)</label>
                <input id="approve-comment" value={comment} onChange={(e) => setComment(e.target.value)}
                  placeholder="승인 근거 (비우면 해상도·일치도 기반 근거가 자동 기록)" className={`${inputClass} flex-1 min-w-0`} />
                <Button onClick={approve} busy={busy === "approve" || extracting} disabled={!chain || !(selected.metadata_json.chains ?? []).length}
                  icon={<CheckCircle2 />}>
                  {selected.pdb_id} 체인 {chain ?? "?"} 승인 · 추출
                </Button>
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
