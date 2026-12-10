import type { RunSummary } from "../types";
import { mdSummaryText } from "./md";
import { isActiveJobStatus } from "./jobStatus";
import { createElement, type ComponentType } from "react";

export interface WorkspaceModuleProps {
  /** 다른 모듈(필요하면 그 안의 하위 화면)로 이동한다. */
  onNavigate: (tab: WorkspaceTab, sub?: string) => void;
  initialFilter: "all" | "bcell" | "tcell" | "both" | "surface";
  onFilterChange: (filter: WorkspaceModuleProps["initialFilter"]) => void;
  /** 주소가 가리키는 모듈 안의 하위 화면. 모르는 값이면 모듈의 기본 화면을 연다. */
  sub?: string | null;
  onSubChange?: (sub: string, keyboard?: boolean) => void;
}

export type StepState = "DONE" | "IN_PROGRESS" | "APPROVAL" | "WAIT";
export const STEP_STATE_LABEL: Record<StepState, string> = { DONE: "결과 있음", IN_PROGRESS: "실행 중", APPROVAL: "승인 필요", WAIT: "미실행" };
export interface WorkspaceModuleMeta {
  key: WorkspaceTab;
  domainLabel: string;
  title: string;
  shortTitle: string;
  sub: string;
  standaloneGuide: string;
  getState: (summary: RunSummary | null) => StepState | undefined;
  getDetail: (summary: RunSummary | null) => string;
  load: () => Promise<{ default: ComponentType<WorkspaceModuleProps> }>;
}

// 새 화면의 로더까지 한 객체로 등록한다. 키 타입·탐색·URL·화면 선택은 이 목록을 공유한다.
export const WORKSPACE_MODULES = [
  {
    key: "step1", domainLabel: "서열 분석", title: "서열 · 정렬", shortTitle: "서열·정렬", sub: "수집 · 정규화 · MSA",
    load: () => import("../components/step1/Step1SequenceView").then(m => ({ default: m.Step1SequenceView })),
    standaloneGuide: "공개 DB(NCBI) 조회 또는 FASTA 업로드로 서열을 모아 숙주 정규화·다중 서열 정렬(MSA)을 수행합니다.",
    getState: (s: RunSummary | null): StepState => isActiveJobStatus(s?.alignment?.status) ? "IN_PROGRESS" : s?.alignment?.status === "SUCCEEDED" || s?.sequences.total ? "DONE" : "WAIT",
    getDetail: (s: RunSummary | null) => s ? `서열 ${s.sequences.total}건 (NCBI ${s.sequences.ncbi} / GISAID ${s.sequences.gisaid})${s.unmapped_hosts ? ` · 미매핑 숙주 ${s.unmapped_hosts}` : ""}${s.alignment?.engine ? ` · 정렬 ${s.alignment.engine}` : ""}` : "공개 서열 수집 · 정규화 · MSA 정렬",
  },
  {
    key: "step2", domainLabel: "구조 · 분자동역학(MD)", title: "실험 구조", shortTitle: "실험구조", sub: "RCSB 탐색 · 체인 추출",
    load: () => import("../components/step2/Step2StructureView").then(m => ({ default: m.Step2StructureView })),
    standaloneGuide: "RCSB PDB에서 실험 구조를 검색하고 기준 서열(CVV)과의 일치율·해상도를 비교해 분석용 체인을 추출합니다.",
    getState: (s: RunSummary | null): StepState => s?.structures.representative?.extracted ? "DONE" : s?.structures.candidates ? "APPROVAL" : "WAIT",
    getDetail: (s: RunSummary | null) => { const r = s?.structures.representative; return r ? `대표구조 ${r.pdb_id} 체인 ${r.chain_id}${r.extracted ? " · 추출 완료" : " · 추출 필요"}` : `후보 구조 ${s?.structures.candidates ?? 0}건`; },
  },
  {
    key: "step3", domainLabel: "구조 · 분자동역학(MD)", title: "구조 예측", shortTitle: "구조예측", sub: "AI 3D 구조 · pLDDT",
    load: () => import("../components/step3/Step3PredictView").then(m => ({ default: m.Step3PredictView })),
    standaloneGuide: "서열을 직접 입력하거나 기준·대표 체인·MSA 합의 서열로 3D 구조를 예측합니다. 외부 ColabFold 결과는 내보내기 ID와 함께 가져올 수 있습니다.",
    getState: (s: RunSummary | null): StepState => isActiveJobStatus(s?.prediction?.status) ? "IN_PROGRESS" : s?.prediction?.status === "SUCCEEDED" || s?.prediction?.mean_plddt != null ? "DONE" : "WAIT",
    getDetail: (s: RunSummary | null) => s?.prediction?.mean_plddt != null ? `pLDDT ${s.prediction.mean_plddt.toFixed(1)} (${s.prediction.num_residues}aa)` : "ColabFold 3D 구조 및 pLDDT 산출",
  },
  {
    key: "md", domainLabel: "구조 · 분자동역학(MD)", title: "분자동역학(MD)", shortTitle: "분자동역학(MD)", sub: "OpenMM · RMSD · RMSF",
    load: () => import("../components/step3/MdSimulationPanel").then(m => ({ default: () => createElement(m.MdSimulationPanel, {}) })),
    standaloneGuide: "저장된 예측·실험 구조를 선택해 분자동역학(MD)을 실행합니다. 외부 GPU 결과는 이 분석에서 내보낸 패키지의 ID와 요약 JSON으로 검증·가져옵니다.",
    getState: (s: RunSummary | null): StepState => isActiveJobStatus(s?.md?.status) ? "IN_PROGRESS" : s?.md?.result_job_id || s?.md?.status === "SUCCEEDED" ? "DONE" : "WAIT",
    getDetail: (s: RunSummary | null) => mdSummaryText(s?.md) || "입력 구조 선택 · 분자동역학(MD) 실행 또는 외부 결과 가져오기",
  },
  {
    key: "step4", domainLabel: "면역원성", title: "에피토프 · 통합", shortTitle: "에피토프", sub: "B/T-cell · 통합 매핑",
    load: () => import("../components/step4/Step4EpitopeView").then(m => ({ default: m.Step4EpitopeView })),
    standaloneGuide: "DiscoTope CSV 업로드 또는 MHC 결합 예측을 단독 실행할 수 있으며, 구조(pLDDT)·분자동역학(MD)의 RMSF 결과가 있으면 잔기별로 자동 통합됩니다.",
    getState: (s: RunSummary | null): StepState => s?.epitopes?.total ? "DONE" : "WAIT",
    getDetail: (s: RunSummary | null) => s?.epitopes?.total ? `에피토프 잔기 ${s.epitopes.total}건 (B-cell ${s.epitopes.bcell_count} / T-cell ${s.epitopes.tcell_count})` : "B/T-cell 분석 · 구조 및 분자동역학(MD) 지표 비교",
  },
  {
    key: "artifacts", domainLabel: "재현성 · 이력", title: "산출물 · 이력", shortTitle: "산출물", sub: "SHA-256 무결성 검증",
    load: () => import("../components/ArtifactsView").then(m => ({ default: (props: WorkspaceModuleProps) => createElement<{ onCollect?: () => void }>(m.ArtifactsView, { onCollect: () => props.onNavigate("step1") }) })),
    standaloneGuide: "분석 모듈에서 생성·반입된 파일의 SHA-256 체크섬과 실행 도구 버전을 확인하고 다운로드합니다.",
    getState: (): undefined => undefined,
    getDetail: (s: RunSummary | null) => `산출물 ${s?.artifacts ?? 0}건 · SHA-256 무결성 기록`,
  },
] as const;
export type WorkspaceTab = (typeof WORKSPACE_MODULES)[number]["key"];
export const WORKSPACE_TAB_KEYS: ReadonlySet<string> = new Set(WORKSPACE_MODULES.map(module => module.key));
export const RUN_STATUS_LABEL: Record<string, string> = {
  INITIALIZED: "준비", STEP1_COMPLETED: "서열 정렬됨", STEP2_COMPLETED: "실험 구조 준비됨",
  STEP3_COMPLETED: "예측 구조 준비됨", STEP4_COMPLETED: "에피토프 등록됨",
};
