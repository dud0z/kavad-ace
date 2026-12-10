import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Lock } from "lucide-react";
import type { AlignmentResult } from "../../types";
import { VariationChart } from "./VariationChart";
import { Badge, Button, ExpandControl } from "../ui";
import { identityTone } from "../../lib/format";
import { checkClass } from "../../lib/styles";

const WINDOW = 80;

type Cls = "same" | "diff" | "gap" | "ref";
const CLS_STYLE: Record<Cls, string> = {
  same: "text-gray-60",
  // 색 외에 굵기·밑줄로도 구분 (색각 이상·흑백 출력 대응)
  diff: "bg-warning-20 text-gray-95 font-bold underline",
  gap: "text-gray-50",
  ref: "text-primary-60",
};

/** 문자열 구간을 같은 클래스끼리 묶어 span 수를 최소화 */
function segments(seq: string, ref: string, start: number, end: number, dotsForSame: boolean, isRef: boolean) {
  const out: { cls: Cls; text: string }[] = [];
  for (let i = start; i < end; i++) {
    const c = seq[i] ?? " ";
    let cls: Cls;
    if (isRef) cls = c === "-" ? "gap" : "ref";
    else if (c === "-") cls = "gap";
    else if (c === ref[i]) cls = "same";
    else cls = "diff";
    const ch = !isRef && cls === "same" && dotsForSame ? "·" : c;
    const last = out[out.length - 1];
    if (last && last.cls === cls) last.text += ch;
    else out.push({ cls, text: ch });
  }
  return out;
}

export function MsaViewer({ result }: { result: AlignmentResult }) {
  const ref = result.reference.aligned_sequence;
  const length = result.msa_length;
  const [start, setStart] = useState(0);
  const [dots, setDots] = useState(true);
  const [sortByIdentity, setSortByIdentity] = useState(true);

  // MSA 열 → 참조 잔기 번호 (참조 갭 열은 null)
  const refPos = useMemo(() => {
    let n = 0;
    return Array.from(ref, (c) => (c === "-" ? null : ++n));
  }, [ref]);

  // 열별 변이 여부 (참조와 다른 잔기가 하나라도 있으면)
  const variable = useMemo(() => {
    const v = new Array<boolean>(length).fill(false);
    for (const a of result.alignments) {
      const s = a.aligned_sequence;
      for (let i = 0; i < length; i++) if (s[i] !== "-" && s[i] !== ref[i]) v[i] = true;
    }
    return v;
  }, [result.alignments, ref, length]);
  const variableCount = variable.filter(Boolean).length;

  const rows = useMemo(() => {
    const list = [...result.alignments];
    if (sortByIdentity) list.sort((a, b) => a.identity_to_cvv - b.identity_to_cvv);
    return list;
  }, [result.alignments, sortByIdentity]);

  const end = Math.min(length, start + WINDOW);
  const go = (s: number) => setStart(Math.max(0, Math.min(Math.max(0, length - WINDOW), s)));
  const nextVariable = (dir: 1 | -1) => {
    for (let i = dir === 1 ? end : start - 1; i >= 0 && i < length; i += dir) {
      if (variable[i]) return go(i - Math.floor(WINDOW / 4));
    }
  };

  const ruler = Array.from({ length: end - start }, (_, k) => {
    const p = refPos[start + k];
    return p !== null && p % 10 === 0 ? String(p) : null;
  });

  const firstRef = refPos.slice(start, end).find((p) => p !== null) ?? "-";
  const lastRef = [...refPos.slice(start, end)].reverse().find((p) => p !== null) ?? "-";

  return (
    <div className="rounded-lg border border-line bg-surface p-3 flex flex-col gap-3 lg:flex-1 lg:min-h-0">
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 text-body-xs text-fg-subtle">
        <p aria-live="polite">
          변이 열 <strong className="text-fg-warning">{variableCount}</strong> / {length} · 표시 {start + 1}–{end}
          (참조 {firstRef}–{lastRef})
        </p>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <label className="flex items-center gap-1.5 text-label-xs text-fg cursor-pointer">
            <input type="checkbox" className={checkClass} checked={dots} onChange={(e) => setDots(e.target.checked)} />동일 잔기 '·'
          </label>
          <label className="flex items-center gap-1.5 text-label-xs text-fg cursor-pointer">
            <input type="checkbox" className={checkClass} checked={sortByIdentity} onChange={(e) => setSortByIdentity(e.target.checked)} />Identity 낮은 순
          </label>
          <div className="flex items-center gap-1" role="group" aria-label="정렬 구간 이동">
            <Button variant="tertiary" size="xs" onClick={() => nextVariable(-1)} aria-label="이전 변이 열로 이동">◀ 변이</Button>
            <Button variant="tertiary" size="xs" onClick={() => nextVariable(1)} aria-label="다음 변이 열로 이동">변이 ▶</Button>
            <Button variant="tertiary" size="xs" className="w-8 px-0" onClick={() => go(start - WINDOW)} aria-label="이전 구간" icon={<ChevronLeft />} />
            <Button variant="tertiary" size="xs" className="w-8 px-0" onClick={() => go(start + WINDOW)} aria-label="다음 구간" icon={<ChevronRight />} />
          </div>
          <ExpandControl />
        </div>
      </div>

      <VariationChart variable={variable} start={start} end={end} onPick={column => go(column - Math.floor(WINDOW / 2))} />

      <div className="relative overflow-auto max-h-[60vh] lg:max-h-none lg:flex-1 lg:min-h-0 rounded-sm focus-inset" tabIndex={0} role="region" aria-label="다중 서열 정렬 표 (스크롤)">
        <table className="font-mono text-body-xs leading-6 border-separate border-spacing-0">
          <caption className="sr-only">참조 서열 대비 다중 서열 정렬. 참조와 다른 잔기는 굵게 강조, 같은 잔기는 점으로 표시</caption>
          <tbody>
            {/* 눈금·참조·Consensus 행은 세로 스크롤 시에도 위에 고정 (비교 기준 유지) */}
            <tr className="text-fg-muted">
              <td className="pr-3 sticky left-0 top-0 z-20 bg-surface" />
              <td className="pr-2 sticky top-0 z-10 bg-surface" />
              <td aria-hidden className="whitespace-pre sticky top-0 z-10 bg-surface">
                {ruler.map((r, k) => <span key={k} className="inline-block w-[1ch] relative">{r ? <span className="absolute -left-0.5 -top-1.5 text-body-xs">{r}</span> : " "}</span>)}
              </td>
            </tr>
            <tr>
              <th scope="row" className="pr-3 sticky left-0 top-6 z-20 bg-surface text-left text-primary-60 font-bold max-w-[220px] truncate">참조 · {result.reference.name}</th>
              <td className="pr-2 text-right sticky top-6 z-10 bg-surface"><Badge tone="info">REF</Badge></td>
              <td className="whitespace-pre sticky top-6 z-10 bg-surface">{segments(ref, ref, start, end, false, true).map((s, k) => <span key={k} className={CLS_STYLE[s.cls]}>{s.text}</span>)}</td>
            </tr>
            <tr>
              <th scope="row" className="pr-3 sticky left-0 top-12 z-20 bg-surface text-left text-success-60 font-bold shadow-[inset_0_-1px_0_var(--color-line)]">Consensus</th>
              <td className="pr-2 text-right sticky top-12 z-10 bg-surface shadow-[inset_0_-1px_0_var(--color-line)]"><Badge tone="success">{result.consensus_identity_to_reference ?? "-"}%</Badge></td>
              <td className="whitespace-pre sticky top-12 z-10 bg-surface shadow-[inset_0_-1px_0_var(--color-line)]">{segments(result.consensus, ref, start, end, dots, false).map((s, k) => <span key={k} className={CLS_STYLE[s.cls]}>{s.text}</span>)}</td>
            </tr>
            {rows.map((a) => (
              <tr key={a.id}>
                <th scope="row" className="pr-3 sticky left-0 bg-surface text-left font-normal text-fg max-w-[220px] truncate" title={a.name}>
                  {a.restricted && <><Lock aria-hidden className="inline size-3.5 mr-1 text-warning-50 align-[-2px]" /><span className="sr-only">내보내기 제한 </span></>}
                  {a.name}
                </th>
                <td className="pr-2 text-right whitespace-nowrap" title={`coverage ${a.coverage}% · mismatch ${a.mismatches}`}>
                  <Badge tone={identityTone(a.identity_to_cvv)}>{a.identity_to_cvv}%</Badge>
                  <span className="text-body-xs text-fg-muted ml-1">{Math.round(a.coverage)}%cov</span>
                </td>
                <td className="whitespace-pre">{segments(a.aligned_sequence, ref, start, end, dots, false).map((s, k) => <span key={k} className={CLS_STYLE[s.cls]}>{s.text}</span>)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="shrink-0 text-body-xs text-fg-subtle">
        <span className="px-1 bg-warning-20 text-gray-95 font-bold rounded-xs underline">X</span> 참조와 다른 잔기(굵게·밑줄) · '-' 갭 ·
        Identity = 참조와의 pairwise 전역 정렬에서 정렬된 잔기 중 일치 비율, cov = 참조 길이 대비 정렬 범위
      </p>
    </div>
  );
}
