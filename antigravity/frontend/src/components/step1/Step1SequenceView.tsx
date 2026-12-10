import { useState } from "react";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import type { WorkspaceModuleProps } from "../../lib/moduleRegistry";
import type { ReferenceSpec } from "../../types";
import { Badge, TabPanel, Tabs } from "../ui";
import { AlignmentPanel } from "./AlignmentPanel";
import { GisaidUploadCard } from "./GisaidUploadCard";
import { HostPanel } from "./HostPanel";
import { NcbiCollectCard } from "./NcbiCollectCard";
import { SequenceTable } from "./SequenceTable";

export interface ReferenceChoice {
  spec: ReferenceSpec;
  label: string;
}

const SUB_TABS = ["collect", "host", "align", "list"] as const;
type SubTab = (typeof SUB_TABS)[number];
const isSubTab = (value: string | null | undefined): value is SubTab => SUB_TABS.includes(value as SubTab);

/** Step 1은 작업 성격별 하위 탭으로 나눠 한 화면에 한 가지 작업만 보이게 한다 (세로 스크롤 최소화) */
export function Step1SequenceView({ sub: routed, onSubChange }: Partial<WorkspaceModuleProps> = {}) {
  const { run, summary } = useRunWorkspace();
  // 서열 표에서 '참조로 지정'한 서열을 정렬 패널과 공유
  const [reference, setReference] = useState<ReferenceChoice>(() => run.profile_snapshot_json.cvv_config?.sequence?.trim()
    ? { spec: { type: "profile" }, label: "프로파일 CVV" }
    : { spec: { type: "custom", sequence: "", name: "" }, label: "사용자 지정" });
  // 작업대 안에서는 주소가 하위 화면을 정한다(뒤로 가기·링크 공유). 단독으로 쓰일 때만 자체 상태를 쓴다.
  const [local, setLocal] = useState<SubTab>("collect");
  const sub: SubTab = onSubChange ? (isSubTab(routed) ? routed : "collect") : local;
  const setSub = (next: SubTab, keyboard?: boolean) => { if (onSubChange) onSubChange(next, keyboard); else setLocal(next); };

  const total = summary?.sequences.total ?? 0;
  const unmapped = summary?.unmapped_hosts ?? 0;
  const aligned = summary?.alignment?.status === "SUCCEEDED";

  return (
    <div className="flex flex-col gap-2 lg:h-full lg:min-h-0">
      <Tabs<SubTab> label="서열 분석 작업" idPrefix="s1" value={sub} onChange={setSub} compact className="shrink-0 bg-surface rounded-t-lg"
        items={[
          { key: "collect", label: "데이터 수집" },
          { key: "host", label: "숙주 정규화", badge: unmapped > 0 ? <Badge tone="danger">미매핑 {unmapped}</Badge> : undefined },
          { key: "align", label: "정렬 · CVV 비교", badge: aligned ? <Badge tone="success">완료</Badge> : undefined },
          { key: "list", label: "서열 목록", badge: <Badge>{total.toLocaleString()}</Badge> },
        ]} />

      <TabPanel idPrefix="s1" tabKey={sub} className="lg:flex-1 lg:min-h-0">
        {sub === "collect" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 lg:h-full lg:items-start">
            <NcbiCollectCard />
            <GisaidUploadCard />
          </div>
        )}
        {sub === "host" && <HostPanel />}
        {sub === "align" && <AlignmentPanel reference={reference} onReferenceChange={setReference} />}
        {sub === "list" && (
          <SequenceTable onUseAsReference={(id, label) => {
            setReference({ spec: { type: "sequence", sequence_id: id }, label });
            // 참조 지정 결과를 바로 확인할 수 있게 정렬 탭으로 이동
            setSub("align");
          }} />
        )}
      </TabPanel>
    </div>
  );
}
