import { expect, it, vi } from "vitest";
import { retryJob } from "./api";
import { getAdminResources, reconcileAdminJobExecution, retryAdminJob, setResourceDevice, setResourcePause, updateResourcePolicy } from "./adminApi";
import { setCsrfToken } from "./lib/authSession";

it("기존 재시도는 본문을 생략하고 등급 재시도만 선택한 RAM 등급을 전달한다", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ job_id: "NEW" }) });
  vi.stubGlobal("fetch", fetch);
  await retryJob("JOB-1"); await retryJob("JOB-1", { ram_grade: "medium" });
  await retryAdminJob("JOB-1"); await retryAdminJob("JOB-1", { ram_grade: "medium" });
  expect(fetch.mock.calls.map(([url]) => url)).toEqual(["/api/jobs/JOB-1/retry", "/api/jobs/JOB-1/retry", "/api/admin/jobs/JOB-1/retry", "/api/admin/jobs/JOB-1/retry"]);
  expect(fetch.mock.calls[0][1].body).toBeUndefined(); expect(fetch.mock.calls[2][1].body).toBeUndefined();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ ram_grade: "medium" });
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({ ram_grade: "medium" });
});

it("자원 정책과 배정 중지·장치 변경은 정책 버전 및 인증·CSRF 계약을 지킨다", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
  vi.stubGlobal("fetch", fetch); setCsrfToken("resource-csrf");
  try {
    await getAdminResources();
    await updateResourcePolicy({ expected_version: 7, ram_capacity_bytes: 8192, slot_capacity: 2 });
    await setResourcePause(true, 8); await setResourcePause(false, 9);
    await setResourceDevice("GPU/test", false, 10); await reconcileAdminJobExecution("JOB/test");
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(["/api/admin/resources", "/api/admin/resources/policy", "/api/admin/resources/pause", "/api/admin/resources/resume", "/api/admin/resources/devices/GPU%2Ftest", "/api/admin/jobs/JOB%2Ftest/reconcile-execution"]);
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ expected_version: 7, ram_capacity_bytes: 8192, slot_capacity: 2 });
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ expected_version: 8 });
    expect(JSON.parse(fetch.mock.calls[4][1].body)).toEqual({ expected_version: 10, enabled: false });
    expect(fetch.mock.calls[5][1].body).toBeUndefined();
    for (const [, init] of fetch.mock.calls.slice(1)) {
      expect(init.credentials).toBe("same-origin"); expect(init.headers.get("X-CSRF-Token")).toBe("resource-csrf");
    }
  } finally { setCsrfToken(null); }
});
