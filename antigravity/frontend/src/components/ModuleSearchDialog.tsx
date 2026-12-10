import { useRef, useState, type KeyboardEvent } from "react";
import { useRunWorkspace } from "../context/runWorkspaceContext";
import { WORKSPACE_MODULES, type StepState, type WorkspaceTab } from "../lib/moduleRegistry";
import { inputClass, labelTextClass } from "../lib/styles";
import { Badge, Button, Modal } from "./ui";

const STATE_LABEL: Record<StepState, string> = {
  DONE: "결과 있음", IN_PROGRESS: "실행 중", APPROVAL: "승인 필요", WAIT: "미실행",
};
const normalize = (text: string) => text.normalize("NFKC").toLocaleLowerCase().replace(/\s+/g, "");

/** 모듈 등록 목록을 검색하는 공통 대화상자. 본문 배치나 현재 입력 상태를 바꾸지 않는다. */
export function ModuleSearchDialog({ current, onSelect, onClose }: {
  current: WorkspaceTab;
  onSelect: (tab: WorkspaceTab) => void;
  onClose: () => void;
}) {
  const { summary } = useRunWorkspace();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const resultRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const terms = query.trim().split(/\s+/).filter(Boolean).map(normalize);
  const results = WORKSPACE_MODULES.filter(module => {
    const text = normalize([module.title, module.shortTitle, module.sub, module.domainLabel, module.standaloneGuide].join(" "));
    return terms.every(term => text.includes(term));
  });
  const select = (tab: WorkspaceTab) => { onSelect(tab); onClose(); };
  const focusResult = (index: number) => resultRefs.current[index]?.focus();
  const navigate = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next: number;
    if (event.key === "ArrowDown") next = (index + 1) % results.length;
    else if (event.key === "ArrowUp") next = (index - 1 + results.length) % results.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = results.length - 1;
    else return;
    event.preventDefault();
    focusResult(next);
  };

  return <Modal title="전체 모듈" onClose={onClose}>
    <label htmlFor="workspace-module-search" className={labelTextClass}>모듈 검색</label>
    <input ref={inputRef} id="workspace-module-search" type="search" data-autofocus autoComplete="off"
      value={query} onChange={event => setQuery(event.target.value)} placeholder="모듈명 또는 키워드 · 예: 구조, RMSF"
      aria-controls="workspace-module-results" aria-describedby="workspace-module-search-help"
      className={`${inputClass} w-full`}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing) return;
        // 검색 입력의 기본 Escape(검색어 지우기)보다 대화상자 닫기를 우선한다.
        if (event.key === "Escape") {
          event.preventDefault(); event.stopPropagation(); onClose(); return;
        }
        if (!results.length) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          focusResult(event.key === "ArrowDown" ? 0 : results.length - 1);
        } else if (event.key === "Enter" && results.length === 1) {
          event.preventDefault(); select(results[0].key);
        }
      }} />
    <div className="my-3 flex flex-wrap items-center justify-between gap-2 text-body-xs text-fg-subtle">
      <p id="workspace-module-search-help">이름·설명으로 검색 · ↑↓ 이동 · Enter 열기</p>
      <p role="status" aria-live="polite">{results.length}개 모듈</p>
    </div>
    <div id="workspace-module-results" className="h-[min(50dvh,28rem)] overflow-y-auto overscroll-contain">
      {results.length ? <ul aria-label="모듈 검색 결과" className="space-y-1">
        {results.map((module, index) => {
          const state = module.getState(summary);
          const selected = module.key === current;
          return <li key={module.key}>
            {(index === 0 || results[index - 1].domainLabel !== module.domainLabel) &&
              <p className="px-2 pb-1 pt-3 text-label-xs font-bold text-fg-subtle">{module.domainLabel}</p>}
            <button type="button" ref={element => { resultRefs.current[index] = element; }}
              aria-current={selected ? "page" : undefined} aria-label={`${module.title} 열기`}
              onClick={() => select(module.key)} onKeyDown={event => navigate(event, index)}
              className={`flex w-full flex-col items-start gap-1 rounded-lg px-3 py-2.5 text-left focus-inset ${selected ? "bg-secondary-5" : "hover:bg-gray-5"}`}>
              <span className="flex w-full flex-wrap items-center gap-2 text-label-sm font-bold">
                {module.title}
                {selected && <span className="text-label-xs text-fg-primary">현재</span>}
                {state && <Badge className="ml-auto" tone={state === "DONE" ? "success" : state === "IN_PROGRESS" ? "info" : state === "APPROVAL" ? "warning" : "gray"}>{STATE_LABEL[state]}</Badge>}
              </span>
              <span className="text-body-xs text-fg-subtle">{module.sub}</span>
              <span className="text-body-xs text-fg-subtle">{module.getDetail(summary)}</span>
            </button>
          </li>;
        })}
      </ul> : <div className="py-8 text-center text-body-sm">
        <p>일치하는 모듈이 없습니다.</p>
        <p className="mt-1 text-fg-subtle">다른 이름이나 키워드로 검색해 주세요.</p>
        <Button variant="text" size="sm" className="mt-3" onClick={() => { setQuery(""); inputRef.current?.focus(); }}>검색 초기화</Button>
      </div>}
    </div>
  </Modal>;
}
