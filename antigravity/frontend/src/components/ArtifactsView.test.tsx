import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { ToastProvider } from "../context/Toast";
import { deferred, run } from "../test/fixtures";
import type { Artifact } from "../types";
import { ArtifactsView } from "./ArtifactsView";

vi.mock("../api");
const file: Artifact = {
  id: 1, job_id: "UI-TEST", type: "TEXT", name: "notice.txt", sha256: "0".repeat(64),
  size_bytes: 10, mime_type: "text/plain", restricted: false, created_at: "2026-01-01",
};
function page(version = "v1") {
  return <ToastProvider><RunWorkspaceContext.Provider value={{
    run: run(1), summary: null, jobs: [], dataVersion: version, refresh: async () => {}, error: null, loading: false,
  }}><ArtifactsView /></RunWorkspaceContext.Provider></ToastProvider>;
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getApprovals).mockResolvedValue([]);
  vi.mocked(api.artifactDownloadUrl).mockReturnValue("/api/artifacts/1/download");
});

describe("산출물 조회와 복구", () => {
  it("읽는 동안 빈 결과를 표시하지 않고 성공한 빈 응답에서만 표시한다", async () => {
    const pending = deferred<Artifact[]>();
    vi.mocked(api.getArtifacts).mockReturnValue(pending.promise);
    render(page());
    expect(screen.getByText("산출물 불러오는 중…")).toBeInTheDocument();
    expect(screen.queryByText("아직 생성된 산출물이 없습니다.")).not.toBeInTheDocument();
    await act(async () => { pending.resolve([]); });
    expect(screen.getByText("아직 생성된 산출물이 없습니다.")).toBeInTheDocument();
  });

  it("실패를 빈 결과로 처리하지 않고 다시 시도해 목록을 복구한다", async () => {
    vi.mocked(api.getArtifacts).mockRejectedValueOnce(new Error("서버 중단")).mockResolvedValueOnce([file]);
    const user = userEvent.setup();
    render(page());
    await screen.findByText("산출물 조회에 실패했습니다.");
    expect(screen.queryByText("아직 생성된 산출물이 없습니다.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(await screen.findByText("notice.txt")).toBeInTheDocument();
  });

  it("갱신 실패 시 마지막 파일 목록과 최신 조회 실패를 함께 보여준다", async () => {
    vi.mocked(api.getArtifacts).mockResolvedValueOnce([file]).mockRejectedValueOnce(new Error("일시 장애"));
    const { rerender } = render(page());
    await screen.findByText("notice.txt");
    rerender(page("v2"));
    await screen.findByText("산출물 조회에 실패했습니다.");
    expect(screen.getByText("notice.txt")).toBeInTheDocument();
    expect(screen.getByText("표시된 정보는 마지막으로 불러온 내용입니다.")).toBeInTheDocument();
    await waitFor(() => expect(api.getArtifacts).toHaveBeenCalledTimes(2));
  });

  it("목록 갱신으로 선택한 유형이 사라지면 전체 유형으로 돌아가 새 파일을 보여준다", async () => {
    const other = { ...file, id: 2, type: "NOTICE", name: "updated.txt" };
    vi.mocked(api.getArtifacts).mockResolvedValueOnce([file]).mockResolvedValueOnce([other]);
    const user = userEvent.setup();
    const { rerender } = render(page());
    await screen.findByText("notice.txt");
    await user.selectOptions(screen.getByRole("combobox", { name: "유형" }), "TEXT");
    rerender(page("v2"));
    expect(await screen.findByText("updated.txt")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "유형" })).toHaveValue("");
    expect(screen.queryByText("아직 생성된 산출물이 없습니다.")).not.toBeInTheDocument();
  });
});
