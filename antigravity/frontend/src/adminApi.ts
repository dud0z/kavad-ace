import { request } from "./api";
import type { Account } from "./authApi";
import type { AuditEvent } from "./authApi";
import type { AntigenProfile, Job, JobLifecycleMetadata, JobStatus } from "./types";

export interface AdminProfile extends AntigenProfile { project_count: number }
export type AdminProfilePayload = Omit<AntigenProfile, "id">;
export type AdminProfileUpdate = Partial<Omit<AdminProfilePayload, "code">>;
export const listAdminProfiles = () => request<AdminProfile[]>("/api/admin/profiles");
export const createAdminProfile = (payload: AdminProfilePayload) => request<AntigenProfile>("/api/pathogen-profiles", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
});
export const updateAdminProfile = (id: number, payload: AdminProfileUpdate) => request<AntigenProfile>(`/api/pathogen-profiles/${id}`, {
  method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
});
export const deleteAdminProfile = (id: number) => request<{ id: number; action: "deleted" | "deactivated"; project_count: number }>(`/api/pathogen-profiles/${id}`, { method: "DELETE" });

export type AccountRequestKind = "signup" | "password_reset" | "username_change";
export type AccountRequestStatus = "pending" | "approved" | "rejected";
export interface AccountRequest {
  id: number;
  kind: AccountRequestKind;
  status: AccountRequestStatus;
  username: string;
  requested_username: string | null;
  requested_by_user_id: number | null;
  target_user_id: number | null;
  requires_identity_verification: boolean;
  created_at: string;
  processed_at: string | null;
  processed_by_user_id: number | null;
  admin_note: string | null;
}
export interface AccountRequestPage { total: number; items: AccountRequest[]; offset: number; limit: number }
export interface AdminSession {
  id: number;
  user_id: number;
  username: string;
  role: Account["role"];
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  is_current: boolean;
  login_ip?: string | null;
  last_ip?: string | null;
  user_agent?: string | null;
  session_ref?: string | null;
}

export function listAccountRequests(kind: AccountRequestKind, status: AccountRequestStatus, offset = 0, limit = 25) {
  return request<AccountRequestPage>(`/api/auth/account-requests?kind=${kind}&status=${status}&offset=${offset}&limit=${limit}`);
}

export function reviewAccountRequest(id: number, decision: "approve" | "reject", verificationConfirmed = false, note = "") {
  return request<AccountRequest>(`/api/auth/account-requests/${id}/${decision}`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ verification_confirmed: verificationConfirmed, note }),
  });
}

export const listAdminSessions = () => request<AdminSession[]>("/api/auth/sessions");
export const revokeAdminSession = (id: number) => request<void>(`/api/auth/sessions/${id}`, { method: "DELETE" });

export interface AdminPageResult<T> { total: number; offset: number; limit: number; items: T[] }
export interface AdminJob extends JobLifecycleMetadata {
  id: string; run_id: number; project_id: number; project_name: string; owner_name: string | null;
  job_type: string; status: JobStatus; progress: number | null; queued_at: string | null;
  started_at: string | null; ended_at: string | null; heartbeat_at: string | null;
  error_class: string | null; retry_of: string | null;
}
export interface AdminJobDetail extends JobLifecycleMetadata, Pick<AdminJob, "queued_at" | "started_at" | "ended_at" | "heartbeat_at"> { id: string; status: JobStatus; error_class: string | null; error_message: string; logs: string; log_limit: string }
export interface AdminOverview {
  checked_at: string; jobs: Partial<Record<JobStatus, number>>; pending_requests: number; active_users: number;
  long_queued: number; stale_running: number; failed_24h: number;
  /** 종료를 확인하지 못해 자원을 계속 잡고 있는 실행 수. 이전 서버 응답에는 없다. */
  unverified_executions?: number;
}
export interface AdminSystem {
  checked_at: string; cache_seconds: number;
  components: { key: string; state: "healthy" | "unavailable" | "unknown"; message: string; worker_count?: number }[];
}
export type AdminSearch = Record<string, string>;
function searchQuery(filters: AdminSearch, offset = 0) {
  const query = new URLSearchParams({ offset: String(offset), limit: "25" });
  Object.entries(filters).forEach(([key, value]) => { if (value.trim()) query.set(key, value.trim()); });
  return query;
}
/** 날짜 입력은 한국 시간의 시작 이상·종료일 다음 날 미만으로 변환한다. */
export function koreanDateRange(from: string, to: string): AdminSearch {
  const range: AdminSearch = {};
  if (from) range.since = `${from}T00:00:00+09:00`;
  if (to) range.until = new Date(Date.parse(`${to}T00:00:00+09:00`) + 86400000).toISOString();
  return range;
}
export const getAdminOverview = () => request<AdminOverview>("/api/admin/overview");
export const getAdminSystem = () => request<AdminSystem>("/api/admin/system");
export const listAdminJobs = (filters: AdminSearch, offset = 0) => request<AdminPageResult<AdminJob> & { checked_at: string }>(`/api/admin/jobs?${searchQuery(filters, offset)}`);
export const getAdminJob = (id: string) => request<AdminJobDetail>(`/api/admin/jobs/${encodeURIComponent(id)}`);
export const cancelAdminJob = (id: string) => request<{ status: string }>(`/api/admin/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
export const retryAdminJob = (id: string, options?: { ram_grade?: string }) => request<{ job_id: string }>(`/api/admin/jobs/${encodeURIComponent(id)}/retry`, options ? {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options),
} : { method: "POST" });
export const reconcileAdminJobExecution = (id: string) => request<Job>(`/api/admin/jobs/${encodeURIComponent(id)}/reconcile-execution`, { method: "POST" });

export interface AdminResources {
  storage?: {
    state: string; budget_bytes: number; min_free_bytes: number; index_budget_bytes: number; session_ttl_seconds: number;
    reserved_bytes: number | null; outstanding_bytes: number | null; reservation_count: number | null;
    filesystem_total_bytes: number | null; filesystem_free_bytes: number | null; admission_available_bytes: number | null;
    checked_at: string; error_code: string | null;
  };
  pool: {
    id: "default"; ram_capacity_bytes: number; ram_reserved_bytes: number; slot_capacity: number; slots_reserved: number;
    grades: { name: string; ram_bytes: number }[]; default_grade: string; paused: boolean; policy_version: number;
    worker: { state: string; observed_at: string | null; memory_limit_bytes: number | null; memory_current_bytes: number | null; concurrency: number | null; reason: string | null;
      /** 배정 용량이 컨테이너 상한보다 이만큼은 작아야 한다. 이전 서버 응답에는 없다. */
      headroom_bytes?: number | null };
  };
  devices: { uuid: string; name: string; enabled: boolean; reserved_slots: 0 | 1; telemetry_state: string; observed_at: string | null; vram_total_bytes: number | null; vram_used_bytes: number | null; job_id: string | null }[];
  queue_counts: Record<string, number>;
}
export interface ResourcePolicyUpdate {
  expected_version: number;
  ram_capacity_bytes: number;
  slot_capacity: number;
  grades_json?: Record<string, number>;
  default_grade?: string;
}
export const getAdminResources = () => request<AdminResources>("/api/admin/resources");
export const updateResourcePolicy = (payload: ResourcePolicyUpdate) => request<AdminResources>("/api/admin/resources/policy", {
  method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
});
export const setResourcePause = (paused: boolean, expected_version: number) => request<AdminResources>(`/api/admin/resources/${paused ? "pause" : "resume"}`, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ expected_version }),
});
export const setResourceDevice = (uuid: string, enabled: boolean, expected_version: number, name?: string) => request<AdminResources>(`/api/admin/resources/devices/${encodeURIComponent(uuid)}`, {
  method: "PATCH", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ expected_version, enabled, ...(name?.trim() ? { name: name.trim() } : {}) }),
});
export const searchAuditEvents = (filters: AdminSearch, offset = 0) => request<AdminPageResult<AuditEvent>>(`/api/auth/audit-events?${searchQuery(filters, offset)}`);

export interface AccessEvent {
  id: number; request_id: string; username: string | null; attempted_username: string | null;
  session_ref: string | null; client_ip: string | null; ip_source: string; user_agent: string | null;
  method: string; route: string; status_code: number; duration_ms: number; event_type: string; reason: string | null; created_at: string;
}
export interface SecurityOverview {
  checked_at: string; period_hours: number; counts: Record<string, number>;
  failure_sources: { client_ip: string | null; count: number }[];
  retention_days: number; expired_pending: number; oldest_at: string | null;
  capture: { last_success_at: string | null; last_failure_at: string | null; failures: number };
  trusted_proxy_cidrs: string[];
}
export const getSecurityOverview = () => request<SecurityOverview>("/api/admin/security/overview");
export const searchAccessEvents = (filters: AdminSearch, offset = 0) => request<AdminPageResult<AccessEvent>>(`/api/admin/security/access-events?${searchQuery(filters, offset)}`);
