import { expect, it, vi } from "vitest";
import { getHostReport } from "./api";

it("숙주 보고서는 기존 기본 조회를 유지하고 검색어를 쿼리로 전달한다", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
  vi.stubGlobal("fetch", fetch);
  await getHostReport(4); await getHostReport(4, "literal%_ 숙주");
  expect(fetch.mock.calls[0][0]).toBe("/api/runs/4/host-report");
  const query = new URL(fetch.mock.calls[1][0], "https://ui.invalid");
  expect(query.searchParams.get("q")).toBe("literal%_ 숙주");
});
