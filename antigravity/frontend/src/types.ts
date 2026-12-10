export type JobStatus = "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCEL_REQUESTED" | "CANCELLED";

export interface JobExecution {
  state: "STARTING" | "RUNNING" | "STOPPING" | "EXITED" | "UNVERIFIED";
  termination_confirmed: boolean;
  stop_reason: string | null;
  started_at: string | null;
  heartbeat_at: string | null;
  ended_at: string | null;
  ram_limit_bytes: number | null;
  observed_peak_rss_bytes: number | null;
  memory_enforcement: "observed_rss";
}

export interface JobLifecycleMetadata {
  resources?: JobResources | null;
  execution?: JobExecution | null;
  delivery?: {
    state: "SENT" | "RETRY_WAIT" | "WAITING";
    attempts: number;
    error_code: string | null;
    next_attempt_at: string | null;
  } | null;
  result_committed?: boolean;
}

export interface JobResources {
  request: { ram_grade: string; ram_bytes: number | null; gpu_required: boolean; resolved_platform: string | null };
  reservation: {
    state: "WAITING" | "HELD" | "RELEASED" | "UNRUNNABLE";
    ram_bytes: number | null; gpu_slots: 0 | 1; gpu_device_alias: string | null; gpu_uuid: string | null;
    reserved_at: string | null; released_at: string | null;
  };
  observation: { state: "KNOWN" | "UNKNOWN" | "UNSUPPORTED"; rss_bytes: number | null; peak_rss_bytes: number | null; observed_at: string | null };
  queue: { reason: string | null; reason_since: string | null; checked_at: string };
  retry_grades: { name: string; ram_bytes: number; available: boolean }[];
}

export interface Health {
  status: string;
  version: string;
  adapter_mode: "real" | "mock";
  alignment_engine: string;
  mafft: { available: boolean; version: string | null };
  ncbi_email_configured: boolean;
  ncbi_api_key_configured: boolean;
  max_upload_mb: number;
}

export interface PlatformVersions {
  application_version: string;
  checked_at: string;
  adapter_mode: string;
  tools: {
    name: string;
    category: "runtime" | "package" | "database";
    version: string | null;
    status: "KNOWN" | "UNKNOWN" | "NOT_INSTALLED";
    source: string;
  }[];
}

export interface AntigenProfile {

  id: number;
  name: string;
  code: string;
  version: string;
  target_protein: string;
  collection_rules_json: Record<string, unknown>;
  structure_rules_json?: Record<string, unknown> | null;
  host_categories_json: Record<string, string>;
  cvv_config_json: { name?: string; accession?: string; sequence?: string; note?: string };
  hla_json?: { alleles?: string[]; [key: string]: unknown };
  clustering_json?: Record<string, unknown>;
  active: boolean;
}

export interface CollectionRules {
  organism?: string;
  protein_name?: string;
  gene?: string;
  length_range?: number[];
  length_min?: number;
  length_max?: number;
  extra_terms?: string[];
  query?: string;
  [key: string]: unknown;
}

export interface Project {
  id: number;
  name: string;
  pathogen_profile_id: number;
  antigen_profile_id?: number;
  description?: string;
  owner_name: string;
  status: string;
  created_at: string;
  profile?: AntigenProfile;
}

export interface ProfileSnapshot {
  is_custom?: boolean;
  profile_id?: number;
  name?: string;
  code?: string;
  version?: string;
  target_protein?: string;
  collection_rules?: CollectionRules;
  structure_rules?: { query?: string; max_resolution?: number; methods?: string[] };
  cvv_config?: { name?: string; accession?: string; sequence?: string; note?: string };
}

export interface AnalysisRun {
  id: number;
  project_id: number;
  profile_snapshot_json: ProfileSnapshot;
  parameters_json?: { label?: string; target_protein?: string; custom_collection_rules?: CollectionRules; host_overrides?: Record<string, string>; [k: string]: unknown } | null;
  status: string;
  started_at: string;
  completed_at?: string;
}

export interface ToolSnapshot {
  scope: "run_creation" | "job_start";
  captured_at: string | null;
  adapter_mode: string | null;
  tools: {
    id: number;
    name: string;
    category: "runtime" | "source" | "parser" | "package" | "database" | "external";
    version: string | null;
    status: "KNOWN" | "UNKNOWN" | "NOT_INSTALLED" | "NOT_CAPTURED";
    source: string;
    details: Record<string, unknown>;
    fingerprint: string;
  }[];
}

export interface RunSummary {
  run_id: number;
  status: string;
  adapter_mode: "real" | "mock";
  profile: {
    code?: string; name?: string; version?: string; target_protein?: string;
    cvv_name?: string; cvv_accession?: string; latest_version?: string | null; outdated: boolean; is_custom?: boolean;
  };
  sequences: { total: number; ncbi: number; gisaid: number; restricted: number; mock: number };
  unmapped_hosts: number;
  alignment: { job_id: string; status: JobStatus; engine?: string; total_sequences?: number; result_job_id?: string | null } | null;
  structures: {
    candidates: number;
    representative: { structure_id: number; pdb_id: string; chain_id: string; extracted: boolean } | null;
  };
  jobs: Partial<Record<JobStatus, number>>;
  artifacts: number;
  prediction?: {
    job_id: string;
    status: JobStatus;
    mean_plddt?: number;
    num_residues?: number;
  } | null;
  md?: MdRunSummary | null;
  epitopes?: {
    bcell_count: number;
    tcell_count: number;
    /** B/T 중복을 제외한 서로 다른 에피토프 잔기 수 */
    total: number;
    both_count?: number;
  } | null;
  data_version: string;
}

export interface DashboardResult {
  md?: MdRunSummary | null;
  project_id: number;
  project_name: string;
  owner_name: string | null;
  profile_id: number;
  profile_name: string | null;
  profile_code: string | null;
  profile_version: string | null;
  target_protein: string | null;
  run_id: number | null;
  latest_run_id: number | null;
  run_label: string | null;
  updated_at: string | null;
  state: "both" | "partial" | "none";
  structure: { id: number; tab: "step2" | "step3" } | null;
  bcell_registered: boolean;
  tcell_registered: boolean;
  bcell_count: number | null;
  tcell_count: number | null;
  both_count: number | null;
  placeholder_count: number;
  sources: ("sample" | "external" | "computed" | "unknown" | "placeholder")[];
  active_runs: { run_id: number; jobs: number }[];
}

export interface ResultsDashboard {
  total: number;
  offset: number;
  limit: number;
  counts: { with_results: number; both_registered: number; without_results: number };
  items: DashboardResult[];
}

export interface Job extends JobLifecycleMetadata {
  id: string;
  run_id: number;
  job_type: string;
  status: JobStatus;
  progress: number;
  queued_at: string;
  started_at?: string | null;
  ended_at?: string | null;
  heartbeat_at?: string | null;
  error_class?: string;
  error_message?: string;
  params_json?: Record<string, unknown>;
  result_json?: Record<string, any>;
  retry_of?: string;
  logs?: string;
}

export interface JobAccepted {
  job_id: string;
  status: JobStatus;
  run_id: number;
  job_type: string;
}

export interface Artifact {
  id: number;
  job_id: string;
  job_type?: string;
  type: string;
  name: string;
  sha256: string;
  size_bytes?: number;
  mime_type: string;
  restricted: boolean;
  created_at: string;
}

export interface SequenceItem {
  id: number;
  accession?: string;
  source: "NCBI" | "GISAID";
  length: number;
  host_raw?: string;
  host_normalized: string;
  host_match?: string;
  collection_date?: string;
  country?: string;
  strain?: string;
  restricted: boolean;
  is_mock: boolean;
  created_at: string;
}

export interface SequencePage {
  total: number;
  offset: number;
  limit: number;
  items: SequenceItem[];
}

export interface HostDistributionResponse {
  total_count: number;
  unique_count: number;
  unmapped_count: number;
  categories: string[];
  distribution: { category: string; count: number; percentage: number }[];
}

export interface HostReportItem {
  host_key: string;
  examples: string[];
  count: number;
  category: string;
  rule: "manual" | "profile" | "default" | "standard" | "unmapped" | "empty" | string;
  sources: string[];
}

export interface NcbiQueryPreview {
  query: string;
  estimated_count?: number | null;
  mode: string;
  error?: string | null;
  is_placeholder?: boolean;
  fixture_profile_code?: string | null;
}

export interface UploadRowPreview {
  row: number;
  accession?: string;
  host_raw?: string;
  host_normalized?: string;
  length: number;
  valid: boolean;
  issues: string[];
}

export interface UploadValidationReport {
  upload_id: number;
  original_name: string;
  sha256: string;
  size_bytes: number;
  total_rows: number;
  valid_rows: number;
  warning_rows: number;
  validation_status: string;
  preview_items: UploadRowPreview[];
  warnings: string[];
}

export type UploadSessionStatus = "RECEIVING" | "SEALED" | "VALIDATING" | "VALIDATED" | "COMMITTING" | "COMMITTED" | "FAILED" | "DISCARDED" | "EXPIRED";

export interface UploadSession {
  upload_id: number;
  run_id: number;
  original_name: string;
  size_bytes: number;
  received_bytes: number;
  chunk_bytes: number;
  sha256: string | null;
  status: UploadSessionStatus;
  expires_at: string;
  report: UploadValidationReport | null;
  job: {
    job_id: string;
    status: JobStatus;
    progress: number;
    error_class: string | null;
    error_message: string | null;
  } | null;
  error: string | null;
}

export type ReferenceSpec =
  | { type: "profile" }
  | { type: "sequence"; sequence_id: number }
  | { type: "custom"; name: string; sequence: string };

export interface AlignmentRow {
  id: string;
  name: string;
  length: number;
  aligned_sequence: string;
  identity_to_cvv: number;
  coverage: number;
  mismatches: number;
  restricted: boolean;
}

export interface AlignmentResult {
  job_id: string;
  engine: string;
  engine_version: string;
  engine_note: string;
  msa_length: number;
  reference: { name: string; length: number; aligned_sequence: string };
  reference_meta: { type: string; name?: string; accession?: string; sequence_id?: number };
  consensus: string;
  consensus_length: number;
  consensus_identity_to_reference: number | null;
  total_sequences: number;
  available_sequences: number;
  alignments: AlignmentRow[];
  excluded: { id: string; name: string; reason: string }[];
  restricted: boolean;
  artifact_sha256: string;
}

export interface ChainInfo {
  id: string;
  residues: number;
  atoms: number;
  entity_id?: string;
  description?: string;
  organisms?: string[];
  identity_to_cvv?: number;
  coverage?: number;
}

export interface StructureCandidate {
  id: number;
  run_id: number;
  source: string;
  pdb_id: string;
  title?: string;
  resolution?: number;
  experimental_method?: string;
  chain_id?: string;
  is_representative: boolean;
  file_format?: "pdb" | "cif";
  is_mock?: boolean;
  metadata_json: {
    chains?: ChainInfo[];
    best_chain?: string | null;
    release_date?: string;
    organisms?: string[];
    query?: string;
    extracted?: {
      chain_id: string; artifact_id: number; format: string; residues: number; atoms: number;
      identity_to_cvv?: number | null; coverage?: number | null; job_id: string;
    };
    [k: string]: unknown;
  };
  created_at: string;
}

export interface Approval {
  id: number;
  run_id: number;
  approval_type: string;
  object_type: string;
  object_id: string;
  decision: string;
  comment?: string;
  user_name: string;
  created_at: string;
}

export interface RepresentativeInfo {
  has_representative: boolean;
  structure?: StructureCandidate;
  approval?: Approval | null;
  extraction?: { job_id: string; status: JobStatus | "UNVERIFIED"; error_message?: string } | null;
}

export interface PlddtCoordinate {
  chain: string;
  residue_number: number;
  insertion_code?: string;
  residue?: string | null;
  plddt: number;
}

export interface PredictedStructure {
  structure_id?: number;
  /** 녹화된 fixture 기반 결과이면 true (실제 ColabFold 실행 결과가 아님) */
  is_mock?: boolean;
  mean_plddt: number;
  ptm: number | null;
  max_pae: number | null;
  prediction_method?: string | null;
  source_url?: string | null;
  num_residues: number;
  plddt_scores: number[];
  plddt_coordinates?: PlddtCoordinate[];
  pdb_artifact_id?: number;
  scores_artifact_id?: number;
  created_at?: string;
}

export interface DiscoTopeUploadReport {
  upload_id: number;
  filename: string;
  validation_status: "VALIDATED" | "COMMITTED";
  sha256: string;
  size_bytes: number;
  existing_residues: number;
  total_residues: number;
  predicted_epitopes: number;
  chains: string[];
  threshold: number;
  preview_items: Record<string, unknown>[];
}

export interface IntegratedEpitopeRow {
  pos: number;
  chain_id?: string | null;
  insertion_code?: string | null;
  residue: string;
  bcell_score?: number | null;
  is_bcell_epitope: boolean;
  rsa?: number | null;
  tcell_best_affinity?: number | null;
  tcell_best_allele?: string | null;
  tcell_peptide?: string | null;
  tcell_percentile_rank?: number | null;
  tcell_chain_inferred?: boolean;
  is_tcell_epitope: boolean;
  plddt?: number | null;
  rmsf?: number | null;
  /** T-cell 값이 실제 예측이 아닌 결정론적 자리표시자이면 true */
  tcell_is_placeholder?: boolean;
}

export type MdStructureSource = "predicted" | "representative";
export type MdComputePlatform = "auto" | "CPU" | "CUDA" | "OpenCL" | "HIP" | "Metal";

export interface MdExecution {
  requested_platform: MdComputePlatform;
  platform: string;
  device_type: "cpu" | "gpu" | "unknown" | "none";
  properties: Record<string, string>;
}

export interface MdRuntimeInfo {
  workers: { worker: string; adapter_mode: "mock" | "real"; libraries: Record<string, string | null>; platforms: string[];
    real_dependencies_installed: boolean; error: string | null; checked_at: string }[];
  checked_at: string;
  note: string;
  error: string | null;
}

export interface MdSimulateRequest {
  structure_source?: MdStructureSource;
  duration_ns?: number;
  temperature_k?: number;
  compute_platform?: MdComputePlatform;
  protocol?: MdProtocol;
}

export interface MdProtocol {
  ph: number;
  padding_nm: number;
  ionic_strength_molar: number;
  nonbonded_cutoff_nm: number;
  timestep_fs: number;
  report_interval: number;
  nvt_equilibration_ps: number;
  npt_equilibration_ps: number;
  pressure_bar: number;
}

export interface MdProtocolInfo {
  defaults: MdProtocol;
  fields: Record<keyof MdProtocol, { label: string; group: string; default: number; min?: number; max?: number; exclusive_min?: number; integer?: boolean }>;
  max_frames: number;
}

export interface MdResidue {
  chain: string;
  residue_number: number;
  insertion_code: string;
  residue: string;
  rmsf_angstrom: number;
}

export interface MdResultResponse {
  protocol?: MdProtocol | null;
  protocol_applied?: boolean | null;
  production_ensemble?: "NVT" | "NPT" | null;
  stage_steps?: { steps: number; nvt_steps: number; npt_steps: number; total_steps: number; frames: number } | null;
  execution?: MdExecution | null;
  job_id: string;
  status: "SUCCEEDED";
  structure_source: MdStructureSource | null;
  structure_id: number | null;
  pdb_sha256: string | null;
  exchange_id: string | null;
  mode: "mock" | "real";
  is_mock: boolean;
  is_placeholder: boolean;
  duration_ns: number;
  timestep_fs: number;
  temperature_k: number;
  mean_rmsd_angstrom: number;
  final_rmsd_angstrom: number;
  mean_rmsf_angstrom: number;
  rmsd_series: { time_ps: number; rmsd_angstrom: number }[];
  rmsf_per_residue: MdResidue[];
  num_residues: number;
  created_at: string;
  summary_artifact_id: number;
  log_csv_artifact_id: number | null;
  artifact_ids: number[];
}

export interface MdRunSummary {
  job_id: string;
  status: JobStatus;
  result_job_id?: string | null;
  duration_ns?: number | null;
  mean_rmsd_angstrom?: number | null;
  final_rmsd_angstrom?: number | null;
  mean_rmsf_angstrom?: number | null;
  is_mock?: boolean | null;
  is_placeholder?: boolean | null;
  summary_artifact_id?: number | null;
  log_csv_artifact_id?: number | null;
}

export interface ExternalMdSource {
  id: MdStructureSource;
  label: string;
  available: boolean;
  reason?: string;
  structure_id?: number;
  input_artifact_id?: number;
  pdb_sha256?: string;
  num_residues?: number;
  chain_id?: string | null;
  chain_ids?: string[];
}

export interface ExternalMdExportResponse {
  exchange_id: string;
  artifact_id: number;
  run_id: number;
  structure_source: MdStructureSource;
  structure_id: number;
  input_artifact_id: number;
  pdb_sha256: string;
  num_residues: number;
  chain_id: string | null;
  chain_ids: string[];
  created_at: string;
  recommended_parameters: { duration_ns: number; temperature_k: number; timestep_fs: number; report_interval: number; compute_platform?: MdComputePlatform; protocol?: MdProtocol };
}

export interface ExternalMdInfo {
  available: boolean;
  sources: ExternalMdSource[];
  default_source: MdStructureSource | null;
  exports: ExternalMdExportResponse[];
  latest_export: ExternalMdExportResponse | null;
}

export interface ExternalMdImportResponse {
  job_id: string;
  already_imported: boolean;
  summary_artifact_id: number;
  log_csv_artifact_id: number | null;
}
