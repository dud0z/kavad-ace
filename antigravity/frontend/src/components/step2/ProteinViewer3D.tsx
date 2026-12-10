import { useEffect, useRef, useState } from "react";
import { Layers, Maximize2, Minimize2, RefreshCw } from "lucide-react";
import type { MolstarViewer } from "../../lib/molstar-viewer";
import { residueLabel, type ResidueId } from "../../lib/residue-selection";
import { useExpanded } from "../../hooks/useExpanded";
import { structureFileUrl } from "../../api";
import { Alert, HelpTooltip, Spinner } from "../ui";

type Mode = "cartoon" | "stick" | "sphere";

interface Props {
  structureId?: number;
  customFileUrl?: string;
  pdbId: string;
  format?: "pdb" | "cif";
  highlightChain?: string | null;
  highlightResidueIds?: ResidueId[];
  selectedResidueId?: ResidueId | null;
  hoveredResidueId?: ResidueId | null;
  onResidueSelect?: (residue: ResidueId | null) => void;
  colorByPlddt?: boolean;
  /** px 숫자 또는 CSS 길이("100%" 등). 부모 높이를 채울 때는 "100%" */
  height?: number | string;
}

/** Mol* 기반 공개 구조 뷰어. PDB/mmCIF와 기존 조작 인터페이스를 지원한다. */
export function ProteinViewer3D({
  structureId, customFileUrl, pdbId, format = "pdb", highlightChain, highlightResidueIds,
  selectedResidueId, hoveredResidueId, onResidueSelect, colorByPlddt, height = 460,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const { expanded, setExpanded, ref: figureRef, buttonRef } = useExpanded<HTMLElement>();
  const viewerRef = useRef<MolstarViewer | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("cartoon");
  const [hoverLabel, setHoverLabel] = useState("");
  const [focusFailure, setFocusFailure] = useState<ResidueId | null>(null);
  const focusNotice = focusFailure && focusFailure === selectedResidueId ? "이 구조에 좌표가 유일하게 일치하는 잔기가 없어 시점을 이동하지 않았습니다." : "";
  const styleRef = useRef({ mode, highlightChain, highlightResidueIds, selectedResidueId, hoveredResidueId, colorByPlddt });
  const selectRef = useRef(onResidueSelect);
  useEffect(() => {
    styleRef.current = { mode, highlightChain, highlightResidueIds, selectedResidueId, hoveredResidueId, colorByPlddt };
    selectRef.current = onResidueSelect;
  }, [mode, highlightChain, highlightResidueIds, selectedResidueId, hoveredResidueId, colorByPlddt, onResidueSelect]);

  useEffect(() => {
    let cancelled = false;
    let instance: MolstarViewer | null = null;
    const abort = new AbortController();
    (async () => {
      setLoading(true);
      setError(null);
      setHoverLabel("");
      setFocusFailure(null);
      try {
        const fileUrl = customFileUrl ?? (structureId ? structureFileUrl(structureId) : null);
        if (!fileUrl) throw new Error("구조 파일 URL이 지정되지 않았습니다.");
        const [{ createMolstarViewer }, res] = await Promise.all([
          import("../../lib/molstar-viewer"), fetch(fileUrl, { signal: abort.signal }),
        ]);
        if (!res.ok) throw new Error(`구조 파일을 불러올 수 없습니다 (HTTP ${res.status})`);
        const text = await res.text();
        if (cancelled || !containerRef.current) return;
        instance = await createMolstarViewer(containerRef.current,
          (label) => { if (!cancelled) setHoverLabel(label); },
          (residue) => { if (!cancelled) selectRef.current?.(residue); });
        if (cancelled) { instance.dispose(); return; }
        viewerRef.current = instance;
        await instance.load(text, format, styleRef.current);
        if (cancelled) return;
        instance.resize();
        setLoading(false);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
      abort.abort();
      if (viewerRef.current === instance) viewerRef.current = null;
      instance?.dispose();
    };
  }, [structureId, customFileUrl, format]);

  useEffect(() => {
    if (viewerRef.current && !loading) {
      void viewerRef.current.setStyle(styleRef.current).catch((err: unknown) => {
        setError(err instanceof Error ? err.message : String(err));
      });
    }
  }, [mode, highlightChain, highlightResidueIds, selectedResidueId, hoveredResidueId, colorByPlddt, loading]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => viewerRef.current?.resize());
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const reset = () => viewerRef.current?.reset();
  const focusSelected = () => {
    const found = viewerRef.current?.focusResidue(selectedResidueId);
    setFocusFailure(found === false ? selectedResidueId ?? null : null);
  };

  return (
    <figure ref={figureRef} role={expanded ? "dialog" : undefined} aria-modal={expanded ? true : undefined}
      className={`${expanded ? "fixed inset-2 z-[100] !m-0 shadow-lg" : "relative"} rounded-xl border border-line bg-surface overflow-hidden`}
      style={{ height: expanded ? "calc(100dvh - 1rem)" : height }} aria-label={`${pdbId} 3차원 구조 뷰어`}>
      <div className="absolute top-2 left-2 right-2 z-10 flex flex-wrap items-start justify-between gap-1.5 pointer-events-none">
        <div className="flex items-center gap-1.5 bg-surface/95 border border-line-strong px-2 h-8 rounded-md shadow-sm pointer-events-auto">
          <Layers aria-hidden className="size-4 shrink-0 text-primary-50" />
          <span className="text-label-xs font-bold text-fg-bolder">{pdbId}</span>
          {/* 좁은 패널에서는 파일 형식 표기를 접는다 */}
          <span className="hidden sm:inline text-body-xs font-mono text-fg-muted">{format.toUpperCase()}</span>
          {highlightChain && <span className="text-label-xs px-1 rounded-xs bg-primary-5 text-primary-60 font-mono font-bold">체인 {highlightChain}</span>}
          <HelpTooltip compact label="3D 뷰어 조작" content={`드래그: 회전 · 우클릭: 이동 · 휠: 확대 · 원자에 마우스 올리기: 잔기 표시${onResidueSelect ? " · 잔기 클릭: 표 선택" : ""}. 선택 부위 보기로 선택한 잔기에 시점을 맞춥니다.`} />
        </div>
        <div role="group" aria-label="표현 방식" className="flex items-center gap-0.5 bg-surface/95 border border-line-strong p-0.5 rounded-md shadow-sm pointer-events-auto">
          {(["cartoon", "stick", "sphere"] as Mode[]).map((m) => (
            <button key={m} type="button" onClick={() => setMode(m)} aria-pressed={mode === m}
              className={`h-8 px-2 text-label-xs rounded-sm transition-colors focus-inset ${mode === m
                ? "bg-secondary-70 text-white font-bold" : "text-fg-subtle hover:bg-gray-5 hover:text-fg"}`}>
              {m === "cartoon" ? "리본" : m === "stick" ? "막대" : "구"}
            </button>
          ))}
          <button type="button" onClick={focusSelected} disabled={!selectedResidueId || loading || Boolean(error)}
            className="h-8 px-2 text-label-xs rounded-sm text-fg-subtle hover:bg-gray-5 hover:text-fg disabled:cursor-not-allowed disabled:text-fg-disabled focus-inset">
            선택 부위 보기
          </button>
          <button type="button" onClick={reset} title="시점 초기화" aria-label="시점 초기화"
            className="inline-flex size-8 items-center justify-center rounded-sm text-fg-subtle hover:bg-gray-5 hover:text-fg focus-inset">
            <RefreshCw aria-hidden className="size-4" />
          </button>
          <button ref={buttonRef} type="button" onClick={() => setExpanded(!expanded)}
            aria-label={`${pdbId} 3D 뷰어 ${expanded ? "축소" : "확장"}`} aria-expanded={expanded}
            className="inline-flex h-8 items-center gap-1 px-2 rounded-sm text-label-xs font-medium text-fg hover:bg-gray-5 focus-inset">
            {expanded ? <Minimize2 aria-hidden className="size-4" /> : <Maximize2 aria-hidden className="size-4" />}
            {expanded ? "축소" : "확장"}
          </button>
        </div>
      </div>
      {/* WebGL 캔버스는 보조기술에서 숨기고, 조작법은 도움말과 figcaption으로 제공한다. */}
      <div ref={containerRef} aria-hidden style={{ width: "100%", height: "100%", position: "relative" }} />
      {!loading && !error && (
        <div className="absolute bottom-2 left-2 right-2 flex flex-col items-start gap-1 text-body-xs pointer-events-none">
          {(onResidueSelect || selectedResidueId) && <div className="rounded-md border border-line bg-surface/95 px-2 py-1">
            <span className="inline-block size-2 rounded-full bg-[#d63d4a] mr-1" aria-hidden />선택
            <span className="inline-block size-2 rounded-full bg-[#7c3aed] ml-2 mr-1" aria-hidden />구간 강조
            <span className="inline-block size-2 rounded-full bg-[#f59e0b] ml-2 mr-1" aria-hidden />표에서 가리킴
            {selectedResidueId && <span className="ml-2 font-medium">{residueLabel(selectedResidueId)}</span>}
          </div>}
          {hoverLabel && <div className="rounded-md bg-gray-90/90 px-2 py-1 text-white">{hoverLabel}</div>}
          {focusNotice && <p role="status" className="rounded-md border border-warning-30 bg-warning-5 px-2 py-1 text-fg">{focusNotice}</p>}
        </div>
      )}
      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-surface/90 z-20">
          <Spinner label={`${pdbId} 구조를 불러오는 중…`} />
        </div>
      )}
      {error && !loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-surface/95 p-4 z-20">
          <Alert tone="danger" live="assertive" className="max-w-sm">{error}</Alert>
        </div>
      )}
      <figcaption className="sr-only">
        드래그: 회전 · 우클릭: 이동 · 휠: 확대 · 원자에 마우스 올리기: 잔기 표시{onResidueSelect ? " · 잔기 클릭: 표 선택" : ""}
      </figcaption>
    </figure>
  );
}
