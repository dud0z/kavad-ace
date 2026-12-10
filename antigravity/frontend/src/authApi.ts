import { request } from "./api";

export interface Account {
  id: number;
  username: string;
  role: "admin" | "researcher";
  active: boolean;
  created_at?: string;
}
export interface AuthSession { user: Account; csrf_token: string }
export interface AuditEvent {
  id: number; user_id: number | null; username: string | null;
  method: string; route: string; target_json: Record<string, unknown> | null;
  status_code: number; request_id: string | null; created_at: string;
  access_context?: { client_ip: string | null; ip_source: string; user_agent: string | null; session_ref: string | null; attempted_username: string | null; event_type: string; reason: string | null } | null;
}
const body = (method: string, value: unknown) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
export const currentSession = () => request<AuthSession>("/api/auth/me");
export const login = (username: string, password: string) => request<AuthSession>("/api/auth/login", body("POST", { username, password }));
export const logout = () => request<{ status: string }>("/api/auth/logout", { method: "POST" });
export const listAccounts = () => request<Account[]>("/api/auth/users");
export const createAccount = (username: string, password: string, role: Account["role"]) =>
  request<Account>("/api/auth/users", body("POST", { username, password, role }));
export const updateAccount = (id: number, value: { role?: Account["role"]; active?: boolean; password?: string }) =>
  request<Account>(`/api/auth/users/${id}`, body("PATCH", value));
export const listAuditEvents = (offset = 0, limit = 25) => request<{ total: number; items: AuditEvent[]; offset: number; limit: number }>(`/api/auth/audit-events?offset=${offset}&limit=${limit}`);
