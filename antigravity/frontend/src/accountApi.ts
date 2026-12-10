import { request } from "./api";
const body = (value: unknown) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
export const requestRegistration = (username: string, password: string) =>
  request<{ message: string }>("/api/auth/register", body({ username, password }));
export const requestAccountChange = (value: { username?: string; kind: "password_reset" | "username_change"; requested_username?: string; new_password?: string }) =>
  request<{ message: string }>("/api/auth/account-requests", body(value));
