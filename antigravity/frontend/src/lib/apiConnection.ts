export type ApiConnection = { state: "online" | "unavailable" | "error"; message?: string };
export const API_CONNECTION_EVENT = "kavad:api-connection";

/** 모든 API 조회의 최근 응답 상태를 헤더에 전달한다. 데이터 화면은 계속 유지한다. */
export function reportApiConnection(connection: ApiConnection) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent<ApiConnection>(API_CONNECTION_EVENT, { detail: connection }));
}
