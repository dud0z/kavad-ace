import { describe, expect, it, vi } from "vitest";
import { ApiError, createProject, getHealth, getProjects, getMdResult, getExternalMdInfo, triggerMdSimulation, exportExternalMdInput, importExternalMdResult, previewNcbiQuery, triggerNcbiCollection, createUploadSession, listUploadSessions, getUploadSession, uploadSessionChunk, finishUploadSession, commitUploadSession } from "./api";
import { createAdminProfile, updateAdminProfile, deleteAdminProfile, listAdminProfiles } from "./adminApi";
import { profile } from "./test/fixtures";
import { setCsrfToken } from "./lib/authSession";

describe("API 조회 오류", () => {
  it("자유 설정·구조화 검색·프로파일 관리 요청을 서버 계약에 맞춰 전달한다", async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal("fetch", fetch);
    await createProject("공개 단백질", null, undefined, "Ubiquitin");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ name: "공개 단백질", pathogen_profile_id: null, target_protein: "Ubiquitin" });
    const options = { organism: "Gallus gallus", gene: "SCAP", length_min: 250, length_max: 320, extra_terms: ["public", "benchmark"] };
    await previewNcbiQuery(1, options);
    const params = new URL(fetch.mock.calls[1][0], "http://localhost").searchParams;
    expect(params.getAll("extra_terms")).toEqual(["public", "benchmark"]);
    expect(params.get("length_min")).toBe("250");
    await triggerNcbiCollection(1, { ...options, max_results: 3 });
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ ...options, max_results: 3, date_from: null, date_to: null, query_override: null });
    await listAdminProfiles(); await createAdminProfile(profile); await updateAdminProfile(1, { active: false }); await deleteAdminProfile(1);
    expect(fetch.mock.calls.slice(3).map(([url]) => url)).toEqual(["/api/admin/profiles", "/api/pathogen-profiles", "/api/pathogen-profiles/1", "/api/pathogen-profiles/1"]);
    expect(fetch.mock.calls.slice(4).map(([, init]) => init.method)).toEqual(["POST", "PATCH", "DELETE"]);
  });
  it("요청 ID를 오류 상세에 포함해 서버 로그와 연결한다", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false, status: 500, statusText: "Error", headers: new Headers({ "X-Request-ID": "trace-123" }),
      json: async () => ({ detail: "서버 처리 오류" }),
    }));
    const error = await getProjects().catch((err: unknown) => err);
    expect(error).toMatchObject({ status: 500, requestId: "trace-123" });
    expect((error as Error).message).toContain("요청 ID: trace-123");
  });
  it("조회에는 중단 신호를 전달하고 지정된 신호를 유지한다", async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetch);
    await getProjects();
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(false);
    const controller = new AbortController();
    await getHealth(controller.signal);
    expect(fetch.mock.calls[1][1].signal).toBe(controller.signal);
  });

  it("업로드·작업 제출과 같은 쓰기 요청에 조회 시간 제한을 붙이지 않는다", async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ id: 1 }) });
    vi.stubGlobal("fetch", fetch);
    await createProject("테스트", 1);
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "POST" });
    expect(fetch.mock.calls[0][1].signal).toBeUndefined();
  });

  it("시간 초과와 서버의 상세 오류를 구분해 전달한다", async () => {
    const fetch = vi.fn().mockRejectedValueOnce(new DOMException("timeout", "TimeoutError"));
    vi.stubGlobal("fetch", fetch);
    await expect(getProjects()).rejects.toThrow("서버 응답 대기 시간이 초과되었습니다.");
    fetch.mockResolvedValueOnce({ ok: false, status: 503, statusText: "Unavailable", json: async () => ({ detail: "일시 장애" }) });
    const error = await getProjects().catch((err: unknown) => err);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 503, message: "일시 장애" });
  });
});

it("업로드 세션 API는 청크와 중단 신호를 그대로 전송하고 인증·CSRF를 유지한다", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
  vi.stubGlobal("fetch", fetch);
  const controller = new AbortController();
  const selected = new File(["1UBQ,76\n"], "1UBQ.csv", { type: "text/csv" });
  const chunk = selected.slice(4, 8);
  setCsrfToken("upload-csrf");
  try {
    await createUploadSession(7, selected, controller.signal);
    await listUploadSessions(7, controller.signal);
    await getUploadSession(7, 2, controller.signal);
    await uploadSessionChunk(7, 2, 4, chunk, controller.signal);
    await finishUploadSession(7, 2, controller.signal);
    await commitUploadSession(7, 2, controller.signal);
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      "/api/runs/7/upload-sessions", "/api/runs/7/upload-sessions", "/api/runs/7/upload-sessions/2",
      "/api/runs/7/upload-sessions/2/chunk?offset=4", "/api/runs/7/upload-sessions/2/finish", "/api/runs/7/upload-sessions/2/commit",
    ]);
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ original_name: "1UBQ.csv", size_bytes: 8 });
    expect(fetch.mock.calls[3][1]).toMatchObject({ method: "PUT", body: chunk, signal: controller.signal, credentials: "same-origin" });
    expect(fetch.mock.calls[3][1].headers.get("Content-Type")).toBe("application/octet-stream");
    for (const [, init] of fetch.mock.calls) {
      expect(init.signal).toBe(controller.signal);
      expect(init.credentials).toBe("same-origin");
      expect(init.headers.get("X-CSRF-Token")).toBe(["POST", "PUT"].includes(init.method) ? "upload-csrf" : null);
    }
  } finally { setCsrfToken(null); }
});

it("청크 위치 충돌의 구조화된 안내를 전달한다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: false, status: 409, statusText: "Conflict", json: async () => ({ detail: { message: "서버 수신 위치를 확인하세요.", received_bytes: 4 } }),
  }));
  await expect(uploadSessionChunk(1, 1, 0, new Blob(["1UBQ"]))).rejects.toMatchObject({ status: 409, message: "서버 수신 위치를 확인하세요." });
});

it("MD API는 JSON 설정과 선택적 로그를 포함한 FormData를 백엔드 계약대로 전송한다", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => null });
  vi.stubGlobal("fetch", fetch);
  expect(await getMdResult(7)).toBeNull();
  expect(fetch.mock.calls[0][0]).toBe("/api/runs/7/md-result");
  await getExternalMdInfo(7);
  expect(fetch.mock.calls[1][0]).toBe("/api/runs/7/external-md");
  const options = { structure_source: "representative" as const, duration_ns: 2.5, temperature_k: 305 };
  await triggerMdSimulation(7, options);
  await exportExternalMdInput(7, options);
  expect(fetch.mock.calls[2][0]).toBe("/api/runs/7/md-simulate");
  expect(fetch.mock.calls[3][0]).toBe("/api/runs/7/external-md/export");
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual(options);
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual(options);
  const summary = new File(["{}"], "md_summary.json"), log = new File(["test"], "md_state_log.csv");
  await importExternalMdResult(7, "MD-EXPORT", summary);
  expect(fetch.mock.calls[4][0]).toBe("/api/runs/7/external-md/import");
  const first: FormData = fetch.mock.calls[4][1].body;
  expect(first.get("exchange_id")).toBe("MD-EXPORT");
  expect(first.get("summary_file")).toBe(summary);
  expect(first.has("log_file")).toBe(false);
  expect(fetch.mock.calls[4][1].headers.has("Content-Type")).toBe(false);
  await importExternalMdResult(7, "MD-EXPORT", summary, log);
  expect(fetch.mock.calls[5][1].body.get("log_file")).toBe(log);
});
