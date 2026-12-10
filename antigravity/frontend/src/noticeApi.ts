import { request } from "./api";

export interface Notice {
  id: number;
  title: string;
  body: string;
  pinned: boolean;
  published_at: string;
  updated_at: string;
}
export interface NoticePage { total: number; offset: number; limit: number; items: Notice[] }
export type NoticeInput = Pick<Notice, "title" | "body" | "pinned">;
const json = (method: string, body: unknown) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const listNotices = (offset = 0, limit = 5) => request<NoticePage>(`/api/notices?offset=${offset}&limit=${limit}`);
export const createNotice = (value: NoticeInput) => request<Notice>("/api/notices", json("POST", value));
export const updateNotice = (id: number, value: NoticeInput) => request<Notice>(`/api/notices/${id}`, json("PATCH", value));
export const removeNotice = (id: number) => request<void>(`/api/notices/${id}`, { method: "DELETE" });
