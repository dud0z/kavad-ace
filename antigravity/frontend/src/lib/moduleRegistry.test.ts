import { expect, it } from "vitest";
import { WORKSPACE_MODULES } from "./moduleRegistry";
import { summary } from "../test/fixtures";

it("6개 모듈의 고유 키·제목·화면 로더와 독립 MD 상태를 제공한다", () => {
  expect(WORKSPACE_MODULES.map(module => module.key)).toEqual(["step1", "step2", "step3", "md", "step4", "artifacts"]);
  for (const module of WORKSPACE_MODULES) {
    expect(module.title).not.toMatch(/Step \d/);
    expect(module.standaloneGuide.length).toBeGreaterThan(15);
    expect(module.load).toBeTypeOf("function");
    expect(module.getDetail(null)).toBeTruthy();
  }
  const md = WORKSPACE_MODULES.find(module => module.key === "md")!;
  expect(md.getState(null)).toBe("WAIT");
  expect(md.getState({ ...summary(), md: { job_id: "md", status: "RUNNING" } })).toBe("IN_PROGRESS");
  expect(md.getState({ ...summary(), md: { job_id: "md", status: "SUCCEEDED" } })).toBe("DONE");
  expect(WORKSPACE_MODULES.find(module => module.key === "step3")!.getState({ ...summary(), md: { job_id: "md", status: "SUCCEEDED" } })).toBe("WAIT");
});

it.each(["QUEUED", "RUNNING", "CANCEL_REQUESTED"] as const)("%s 작업은 이전 결과가 있어도 정렬·예측·MD 모듈에서 진행 중이다", status => {
  const current = {
    ...summary(),
    alignment: { job_id: "align", status, result_job_id: "old-align" },
    prediction: { job_id: "predict", status, mean_plddt: 80 },
    md: { job_id: "md", status, result_job_id: "old-md" },
  };
  for (const key of ["step1", "step3", "md"]) {
    expect(WORKSPACE_MODULES.find(module => module.key === key)!.getState(current)).toBe("IN_PROGRESS");
  }
});
