import { beforeEach, expect, it } from "vitest";
import { goToWorkspace, isWorkspacePath, readWorkspaceRoute, workspaceHref, workspaceResultHref } from "./workspaceRoute";

const read = (path: string) => readWorkspaceRoute(new URL(path, "http://localhost"));
const here = () => `${window.location.pathname}${window.location.search}${window.location.hash}`;
beforeEach(() => window.history.replaceState(null, "", "/work"));

it("경로에서 프로젝트·회차·모듈·하위 화면과 작업 선택을 읽는다", () => {
  expect(read("/projects/2/runs/22/step1/align?job=J-7_a")).toEqual({
    projectSpecified: true, projectId: 2, runId: 22, tab: "step1", sub: "align", filter: "all", jobId: "J-7_a",
  });
  expect(read("/projects/2/runs/22/step4?filter=both")).toMatchObject({ tab: "step4", filter: "both" });
  expect(read("/projects/2")).toMatchObject({ projectSpecified: true, projectId: 2, runId: null, tab: null });
  expect(read("/projects/2/runs/22")).toMatchObject({ projectId: 2, runId: 22, tab: null, sub: null });
});

it.each([
  ["/projects/0/runs/22/step1", { projectId: null, runId: null, tab: null }],
  ["/projects/2.0/runs/22/step1", { projectId: null, runId: null }],
  ["/projects/2/runs/2e1/step1", { projectId: 2, runId: null, tab: null }],
  ["/projects/2/runs/22/unknown", { projectId: 2, runId: 22, tab: null }],
  ["/projects/2/runs/22/__proto__", { tab: null }],
  ["/projects/2/runs/22/step1/Bad_Sub", { tab: "step1", sub: null }],
  ["/projects/2/runs/22/step1/align/extra", { tab: "step1", sub: null }],
  ["/projects/2/runs/22/step1?filter=both", { filter: "all" }],
  ["/projects/2/runs/22/step4?filter=keep", { filter: "all" }],
  ["/projects/2/runs/22/step1?job=a&job=b", { jobId: null }],
  ["/projects/2/runs/22/step1?job=bad%20id", { jobId: null }],
  ["/projects/2?job=J-1", { jobId: null }],
])("잘못된 주소 %s는 해석할 수 있는 부분까지만 따른다", (path, expected) => {
  expect(read(path)).toMatchObject({ projectSpecified: true, ...expected });
});

it("이전 형식의 링크도 같은 위치로 읽고 MD 플래그를 독립 모듈로 옮긴다", () => {
  expect(read("/work?project=1&run=3&tab=step4&filter=both")).toMatchObject({ projectSpecified: true, projectId: 1, runId: 3, tab: "step4", filter: "both" });
  expect(read("/work?project=1&run=3&tab=md").tab).toBe("md");
  expect(read("/work?project=1&run=3&tab=step3&md=1").tab).toBe("md");
  expect(read("/work?project=1&run=3&tab=md&tab=step3").tab).toBeNull();
  expect(read("/work?project=1&run=3&tab=unknown").tab).toBeNull();
  // 회차 없이 온 모듈은 어느 회차의 화면인지 알 수 없으므로 따르지 않는다.
  expect(read("/work?project=1&tab=step4").tab).toBeNull();
  expect(read("/work?project=2&project=1&run=21")).toMatchObject({ projectSpecified: true, projectId: null, runId: 21 });
  expect(read("/work?run=21")).toMatchObject({ projectSpecified: false, projectId: null, runId: 21 });
  expect(read("/work")).toEqual({ projectSpecified: false, projectId: null, runId: null, tab: null, sub: null, filter: "all", jobId: null });
});

it("주소를 만들 때 해당 화면에 의미가 있는 값만 싣는다", () => {
  expect(workspaceHref({ projectId: 4 })).toBe("/projects/4");
  expect(workspaceHref({ projectId: 4, runId: 12 })).toBe("/projects/4/runs/12");
  expect(workspaceHref({ projectId: 4, runId: 12, tab: "step1", sub: "host" })).toBe("/projects/4/runs/12/step1/host");
  expect(workspaceHref({ projectId: 4, runId: 12, tab: "step1", filter: "both" })).toBe("/projects/4/runs/12/step1");
  expect(workspaceHref({ projectId: 4, runId: 12, jobId: "J-1" })).toBe("/projects/4/runs/12?job=J-1");
  expect(workspaceHref({ projectId: 4, tab: "step4", jobId: "J-1" })).toBe("/projects/4");
  expect(workspaceHref({ projectId: 4, runId: 12, tab: "step1", sub: "../etc", jobId: "bad id" })).toBe("/projects/4/runs/12/step1");
  expect(workspaceResultHref(4, 12, "step4", "both")).toBe("/projects/4/runs/12/step4?filter=both");
  expect(workspaceResultHref(4, 12, "md")).toBe("/projects/4/runs/12/md");
});

it("주소를 바로잡을 때 다른 쿼리·해시·history.state를 보존하고 옛 선택 파라미터를 정리한다", () => {
  window.history.replaceState({ marker: "preserved" }, "", "/work?project=2&run=22&tab=step3&md=1&keep=1#results");
  goToWorkspace({ projectId: 2, runId: 22, tab: "md" }, "replace");
  expect(here()).toBe("/projects/2/runs/22/md?keep=1#results");
  expect(window.history.state).toEqual({ marker: "preserved" });
});

it("같은 주소로는 이동하지 않아 이력이 중복되지 않고, 새 화면으로 옮길 때는 해시를 가져가지 않는다", () => {
  window.history.replaceState(null, "", "/projects/2/runs/22/step1?keep=1#results");
  const before = window.history.length;
  goToWorkspace({ projectId: 2, runId: 22, tab: "step1" }, "replace");
  expect(window.history.length).toBe(before);
  expect(here()).toBe("/projects/2/runs/22/step1?keep=1#results");
  goToWorkspace({ projectId: 2, runId: 22, tab: "step2" });
  expect(window.history.length).toBe(before + 1);
  expect(here()).toBe("/projects/2/runs/22/step2?keep=1");
});

it("작업대 경로만 작업대로 취급한다", () => {
  for (const path of ["/work", "/workspace", "/projects", "/projects/3", "/projects/3/runs/9/md"]) expect(isWorkspacePath(path)).toBe(true);
  for (const path of ["/", "/admin", "/login", "/projectsx", "/works"]) expect(isWorkspacePath(path)).toBe(false);
});
