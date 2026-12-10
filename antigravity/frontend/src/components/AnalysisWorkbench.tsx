import type { ReactNode } from "react";

/** 모바일에서는 세로 배치, 넓은 화면에서는 시각 자료와 탐색 표를 함께 유지한다. */
export function AnalysisWorkbench({ leftInspector, rightExplorer }: { leftInspector: ReactNode; rightExplorer: ReactNode }) {
  return <div className="grid min-w-0 grid-cols-1 items-start gap-4 lg:grid-cols-12">
    <section aria-label="시각 인스펙터" tabIndex={0} className="min-w-0 space-y-4 lg:sticky lg:top-2 lg:max-h-[calc(100dvh-5rem)] lg:overflow-y-auto lg:col-span-5 xl:col-span-6">{leftInspector}</section>
    <section aria-label="데이터 탐색기" className="min-w-0 space-y-4 lg:col-span-7 xl:col-span-6">{rightExplorer}</section>
  </div>;
}
