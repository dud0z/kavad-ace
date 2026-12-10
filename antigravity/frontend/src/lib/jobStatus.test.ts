import { expect, it } from "vitest";
import { countActiveJobs, isActiveJobStatus } from "./jobStatus";

it("취소 종료를 기다리는 동안 활성 판정과 요약 건수가 일치한다", () => {
  const statuses = ["QUEUED", "RUNNING", "CANCEL_REQUESTED", "SUCCEEDED", "FAILED", "CANCELLED"] as const;
  const counts = { QUEUED: 2, RUNNING: 3, CANCEL_REQUESTED: 1, SUCCEEDED: 4, FAILED: 5, CANCELLED: 6 };
  expect(statuses.filter(isActiveJobStatus)).toEqual(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]);
  expect(countActiveJobs(counts)).toBe(6);
  expect(countActiveJobs({ ...counts, CANCEL_REQUESTED: 0, CANCELLED: 7 })).toBe(5);
  expect(countActiveJobs(null)).toBe(0);
  expect(isActiveJobStatus(undefined)).toBe(false);
  expect(isActiveJobStatus("미등록 상태")).toBe(false);
});
