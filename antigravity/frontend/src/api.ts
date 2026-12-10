import type {
  AlignmentResult, AnalysisRun, Approval, Artifact, DiscoTopeUploadReport, Health, HostDistributionResponse, HostReportItem,
  IntegratedEpitopeRow, Job, JobAccepted, NcbiQueryPreview, AntigenProfile, PredictedStructure, Project, ReferenceSpec,
  RepresentativeInfo, RunSummary, SequencePage, StructureCandidate, ToolSnapshot, ResultsDashboard,
  MdResultResponse, MdSimulateRequest, MdProtocolInfo, ExternalMdInfo, ExternalMdExportResponse, ExternalMdImportResponse, PlatformVersions, MdRuntimeInfo, UploadSession,
} from "./types";

import { reportApiConnection } from "./lib/apiConnection";
import { AUTH_EXPIRED_EVENT, getCsrfToken } from "./lib/authSession";
const API = "/api";

export class ApiError extends Error {
  status: number;
  requestId?: string;
  constructor(status: number, message: string, requestId?: string) {
    super(requestId ? `${message} (요청 ID: ${requestId})` : message);
    this.status = status;
    this.requestId = requestId;
  }
}

function detailMessage(data: unknown, fallback: string): string {
  if (data && typeof data === "object" && "detail" in data) {
    const detail = (data as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") return detail.message;
    if (Array.isArray(detail)) {
      // FastAPI 422 validation errors
      return detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    }
  }
  return fallback;
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  // 조회만 제한한다. 업로드와 작업 제출은 서버의 처리 시간을 그대로 따른다.
  const signal = init?.signal ?? ((!init?.method || init.method === "GET") ? AbortSignal.timeout(15000) : undefined);
  let res: Response;
  const headers = new Headers(init?.headers);
  const method = init?.method?.toUpperCase() ?? "GET";
  const csrf = getCsrfToken();
  if (csrf && !["GET", "HEAD", "OPTIONS"].includes(method)) headers.set("X-CSRF-Token", csrf);
  try {
    res = await fetch(url, { ...init, headers, credentials: "same-origin", signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "TimeoutError") {
      const message = "서버 응답 대기 시간이 초과되었습니다. 다시 시도해주세요.";
      reportApiConnection({ state: "unavailable", message });
      throw new Error(message);
    }
    if (!(err instanceof DOMException && err.name === "AbortError")) reportApiConnection({ state: "unavailable", message: err instanceof Error ? err.message : String(err) });
    throw err;
  }
  if (res.ok || res.status < 500) reportApiConnection({ state: "online" });
  if (!res.ok) {
    const path = url.split("?")[0];
    const publicAuthRequest = method === "POST" && ["/api/auth/login", "/api/auth/register", "/api/auth/account-requests"].includes(path);
    if (res.status === 401 && path !== "/api/auth/me" && !publicAuthRequest) window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    let message = res.statusText || `HTTP ${res.status}`;
    try {
      message = detailMessage(await res.json(), message);
    } catch {
      /* non-JSON error body */
    }
    const error = new ApiError(res.status, message, res.headers?.get("X-Request-ID") ?? undefined);
    if (res.status >= 500) reportApiConnection({ state: "error", message: error.message });
    throw error;
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

const qs = (params: Record<string, string | number | boolean | undefined | null>) => {
  const s = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") s.set(k, String(v));
  });
  const str = s.toString();
  return str ? `?${str}` : "";
};

// System / profiles
export const getHealth = (signal?: AbortSignal) => request<Health>(`${API}/health`, { signal });
export const getPlatformVersions = () => request<PlatformVersions>(`${API}/system/versions`);
export const getProfiles = (signal?: AbortSignal) => request<AntigenProfile[]>(`${API}/pathogen-profiles`, { signal });
export const getHostCategories = () => request<string[]>(`${API}/host-categories`);

// Projects & runs
export const getProjects = (signal?: AbortSignal) => request<Project[]>(`${API}/projects`, { signal });
export const createProject = (name: string, pathogen_profile_id: number | null, description?: string, target_protein?: string) =>
  request<Project>(`${API}/projects`, json("POST", { name, pathogen_profile_id, description, target_protein }));
export const getProjectRuns = (projectId: number) => request<AnalysisRun[]>(`${API}/projects/${projectId}/runs`);
export const createRun = (projectId: number, label?: string) =>
  request<AnalysisRun>(`${API}/projects/${projectId}/runs`, json("POST", { label: label || null, parameters: {} }));
export const getRunSummary = (runId: number) => request<RunSummary>(`${API}/runs/${runId}/summary`);
export const getResultsDashboard = (params: { q?: string; profile_id?: number; state?: string; offset?: number; limit?: number } = {}) =>
  request<ResultsDashboard>(`${API}/dashboard/results${qs(params)}`);
export const getApprovals = (runId: number) => request<Approval[]>(`${API}/runs/${runId}/approvals`);
export const getRunToolVersions = (runId: number) => request<ToolSnapshot>(`${API}/runs/${runId}/tool-versions`);
export const getJobToolVersions = (jobId: string) => request<ToolSnapshot>(`${API}/jobs/${encodeURIComponent(jobId)}/tool-versions`);

// Jobs & artifacts
export const getRunJobs = (runId: number) => request<Job[]>(`${API}/runs/${runId}/jobs`);
export const getJob = (jobId: string) => request<Job>(`${API}/jobs/${jobId}`);
export const cancelJob = (jobId: string) => request<{ status: string }>(`${API}/jobs/${jobId}/cancel`, { method: "POST" });
export const retryJob = (jobId: string, options?: { ram_grade?: string }) => request<JobAccepted>(`${API}/jobs/${encodeURIComponent(jobId)}/retry`, options ? json("POST", options) : { method: "POST" });
export const getArtifacts = (runId: number) => request<Artifact[]>(`${API}/runs/${runId}/artifacts`);
export const artifactDownloadUrl = (artifactId: number) => `${API}/artifacts/${artifactId}/download`;

export type ExternalSequenceSource = "profile_cvv" | "representative_chain" | "consensus" | "custom";
export interface ExternalSourceOption {
  id: ExternalSequenceSource;
  title: string;
  available: boolean;
  label?: string;
  accession?: string;
  num_residues?: number | null;
  sequence_sha256?: string | null;
  reason?: string;
}
export interface ExternalExport {
  exchange_id: string;
  artifact_id: number;
  num_residues: number;
  accession: string;
  sequence_sha256: string;
  sequence_source?: ExternalSequenceSource;
  label?: string;
  created_at?: string;
}
export interface ExternalExchangeInfo {
  available: boolean;
  message?: string;
  label?: string;
  accession?: string;
  num_residues?: number;
  sequence_sha256?: string | null;
  default_source?: ExternalSequenceSource;
  sources?: ExternalSourceOption[];
  latest_export: ExternalExport | null;
  exports?: ExternalExport[];
}
export interface ExternalExportOptions {
  sequence_source?: ExternalSequenceSource;
  custom_sequence?: string;
  custom_label?: string;
}
export const getExternalExchange = (runId: number) => request<ExternalExchangeInfo>(`${API}/runs/${runId}/external-structure`);
export const exportExternalInput = (runId: number, options?: ExternalExportOptions) =>
  request<ExternalExport>(`${API}/runs/${runId}/external-structure/export`, options ? json("POST", options) : { method: "POST" });
export function importExternalResult(runId: number, exchangeId: string, pdbFile: File, scoresFile: File) {
  const form = new FormData();
  form.append("exchange_id", exchangeId); form.append("pdb_file", pdbFile); form.append("scores_file", scoresFile);
  return request<{ job_id: string; already_imported: boolean }>(`${API}/runs/${runId}/external-structure/import`, { method: "POST", body: form });
}

// Step 1: sequences
export interface NcbiOptions {
  max_results: number;
  date_from?: string;
  date_to?: string;
  query_override?: string;
  organism?: string;
  protein_name?: string;
  gene?: string;
  length_min?: number;
  length_max?: number;
  extra_terms?: string[];
}
export const previewNcbiQuery = (runId: number, o: Omit<NcbiOptions, "max_results">) => {
  const { extra_terms, ...fields } = o;
  const params = new URLSearchParams(qs(fields));
  extra_terms?.forEach(term => params.append("extra_terms", term));
  return request<NcbiQueryPreview>(`${API}/runs/${runId}/ncbi-query?${params}`);
};
export const triggerNcbiCollection = (runId: number, o: NcbiOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/ncbi-collect`, json("POST", {
    ...o, date_from: o.date_from || null, date_to: o.date_to || null,
    query_override: o.query_override || null,
  }));

export const discardUpload = (uploadId: number) => request<{ status: string }>(`${API}/uploads/${uploadId}`, { method: "DELETE" });

// 재개 가능한 업로드는 청크 전송과 검증·적재 작업을 각각 서버 상태로 확인한다.
const uploadSessionUrl = (runId: number, uploadId?: number) => `${API}/runs/${runId}/upload-sessions${uploadId === undefined ? "" : `/${uploadId}`}`;
export const createUploadSession = (runId: number, file: Pick<File, "name" | "size">, signal?: AbortSignal) =>
  request<UploadSession>(uploadSessionUrl(runId), { ...json("POST", { original_name: file.name, size_bytes: file.size }), signal });
export const listUploadSessions = (runId: number, signal?: AbortSignal) => request<UploadSession[]>(uploadSessionUrl(runId), { signal });
export const getUploadSession = (runId: number, uploadId: number, signal?: AbortSignal) => request<UploadSession>(uploadSessionUrl(runId, uploadId), { signal });
export const uploadSessionChunk = (runId: number, uploadId: number, offset: number, chunk: Blob, signal?: AbortSignal) =>
  request<UploadSession>(`${uploadSessionUrl(runId, uploadId)}/chunk${qs({ offset })}`, {
    method: "PUT", headers: { "Content-Type": "application/octet-stream" }, body: chunk, signal,
  });
export const finishUploadSession = (runId: number, uploadId: number, signal?: AbortSignal) =>
  request<UploadSession>(`${uploadSessionUrl(runId, uploadId)}/finish`, { method: "POST", signal });
export const commitUploadSession = (runId: number, uploadId: number, signal?: AbortSignal) =>
  request<UploadSession>(`${uploadSessionUrl(runId, uploadId)}/commit`, { method: "POST", signal });

export interface SequenceFilter {
  source?: string;
  host?: string;
  q?: string;
  unmapped_only?: boolean;
}
export const getSequences = (runId: number, f: SequenceFilter, offset: number, limit: number) =>
  request<SequencePage>(`${API}/runs/${runId}/sequences${qs({ ...f, offset, limit })}`);
export const sequenceExportUrl = (runId: number, format: "fasta" | "csv", f: SequenceFilter) =>
  `${API}/runs/${runId}/sequences/export${qs({ format, source: f.source, host: f.host, q: f.q })}`;

export const getHostDistribution = (runId: number) => request<HostDistributionResponse>(`${API}/runs/${runId}/host-distribution`);
export const getHostReport = (runId: number, q?: string) => request<HostReportItem[]>(`${API}/runs/${runId}/host-report${qs({ q })}`);
export const setHostOverride = (runId: number, host_raw: string, category: string, comment?: string) =>
  request<{ updated_sequences: number }>(`${API}/runs/${runId}/host-overrides`, json("PUT", { host_raw, category, comment }));
export const deleteHostOverride = (runId: number, host_raw: string) =>
  request<{ updated_sequences: number }>(`${API}/runs/${runId}/host-overrides${qs({ host_raw })}`, { method: "DELETE" });

export interface AlignmentOptions {
  max_sequences: number;
  engine: "auto" | "mafft" | "builtin";
  reference: ReferenceSpec;
  sources?: ("NCBI" | "GISAID")[] | null;
}
export const triggerAlignment = (runId: number, o: AlignmentOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/alignment`, json("POST", o));
export const getAlignmentResult = (runId: number) => request<AlignmentResult>(`${API}/runs/${runId}/alignment-result`);

// Step 2: structures
export interface StructureSearchOptions {
  query?: string;
  max_results: number;
  max_resolution?: number | null;
}
export const triggerStructureSearch = (runId: number, o: StructureSearchOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/structure-search`, json("POST", o));
export const getPdbCandidates = (runId: number) => request<StructureCandidate[]>(`${API}/runs/${runId}/pdb-candidates`);
export const structureFileUrl = (structureId: number) => `${API}/structures/${structureId}/file`;
export const approveStructure = (runId: number, structureId: number, chainId: string, comment: string) =>
  request<{ status: string; job_id: string; pdb_id: string; chain_id: string }>(
    `${API}/runs/${runId}/structures/select`, json("POST", { structure_id: structureId, chain_id: chainId, comment }));
export const getRepresentativeStructure = (runId: number) =>
  request<RepresentativeInfo>(`${API}/runs/${runId}/representative-structure`);

// Step 3: structure prediction
export interface StructurePredictOptions {
  sequence_source: "representative_chain" | "profile_cvv" | "consensus" | "custom";
  custom_sequence?: string;
  num_models?: number;
  num_recycles?: number;
}
export const triggerStructurePrediction = (runId: number, o: StructurePredictOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/structure-predict`, json("POST", o));

export const getPredictedStructure = (runId: number) =>
  request<PredictedStructure | null>(`${API}/runs/${runId}/predicted-structure`);

// MD 실행과 외부 GPU 파일 교환
export const triggerMdSimulation = (runId: number, options: MdSimulateRequest = {}) =>
  request<JobAccepted>(`${API}/runs/${runId}/md-simulate`, json("POST", options));
export const getMdResult = (runId: number) => request<MdResultResponse | null>(`${API}/runs/${runId}/md-result`);
export const getMdProtocol = (runId: number) => request<MdProtocolInfo>(`${API}/runs/${runId}/md-protocol`);
export const getMdRuntime = (runId: number) => request<MdRuntimeInfo>(`${API}/runs/${runId}/md-runtime`);
export const getExternalMdInfo = (runId: number) => request<ExternalMdInfo>(`${API}/runs/${runId}/external-md`);
export const exportExternalMdInput = (runId: number, options: MdSimulateRequest = {}) =>
  request<ExternalMdExportResponse>(`${API}/runs/${runId}/external-md/export`, json("POST", options));
export function importExternalMdResult(runId: number, exchangeId: string, summaryFile: File, logFile?: File | null) {
  const form = new FormData();
  form.append("exchange_id", exchangeId);
  form.append("summary_file", summaryFile);
  if (logFile) form.append("log_file", logFile);
  return request<ExternalMdImportResponse>(`${API}/runs/${runId}/external-md/import`, { method: "POST", body: form });
}

// Step 4: epitope analysis
export const uploadDiscoTope = async (runId: number, file: File, threshold = 0.25) => {
  const form = new FormData();
  form.append("file", file);
  form.append("threshold", String(threshold));
  return request<DiscoTopeUploadReport>(`${API}/runs/${runId}/uploads/discotope`, { method: "POST", body: form });
};

export const commitDiscoTope = (runId: number, uploadId: number, replaceExisting = false) =>
  request<DiscoTopeUploadReport>(`${API}/runs/${runId}/uploads/discotope/${uploadId}/commit`,
    json("POST", { replace_existing: replaceExisting }));

export interface BCellPredictOptions {
  structure_source: "predicted" | "representative";
  threshold?: number;
}
export const triggerBCellPrediction = (runId: number, o: BCellPredictOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/bcell-predict`, json("POST", o));

export interface TCellPredictOptions {
  sequence_source: "profile_cvv" | "representative_chain" | "custom";
  custom_sequence?: string;
  alleles?: string[];
  peptide_length?: number;
  threshold_nm?: number;
}
export const triggerTCellPrediction = (runId: number, o: TCellPredictOptions) =>
  request<JobAccepted>(`${API}/runs/${runId}/tcell-predict`, json("POST", o));

export const getIntegratedEpitopes = (runId: number) =>
  request<IntegratedEpitopeRow[]>(`${API}/runs/${runId}/epitopes`);
