import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import type { ToolSnapshot } from "../types";
import { ToolVersionsDialog } from "./ToolVersionsDialog";

vi.mock("../api");
const snapshot: ToolSnapshot = { scope: "run_creation", captured_at: "2026-01-01T00:00:00Z", adapter_mode: "mock", tools: [
  { id: 1, name: "기록 확인용 런타임", category: "runtime", version: "test-version", status: "KNOWN", source: "python-runtime", details: {}, fingerprint: "0".repeat(64) },
  { id: 2, name: "외부 명령 메타데이터", category: "external", version: null, status: "UNKNOWN", source: "command-presence", details: { available: true }, fingerprint: "1".repeat(64) },
] };
beforeEach(() => { vi.resetAllMocks(); });
describe("도구 버전 기록", () => {
  it("확인된 버전과 미확인을 구분하고 설명은 도움말에서 제공한다", async () => {
    vi.mocked(api.getRunToolVersions).mockResolvedValue(snapshot);
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<ToolVersionsDialog target={{ kind: "run", id: 3 }} onClose={onClose} />);
    expect(await screen.findByText("test-version")).toBeInTheDocument();
    expect(screen.getAllByText("미확인")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "도구 버전 기록 도움말" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("소급해서 채우지 않습니다");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
  it("이전 분석의 빈 기록을 현재 환경으로 대체하지 않는다", async () => {
    vi.mocked(api.getRunToolVersions).mockResolvedValue({ ...snapshot, captured_at: null, adapter_mode: null, tools: [] });
    render(<ToolVersionsDialog target={{ kind: "run", id: 2 }} onClose={vi.fn()} />);
    expect(await screen.findByText("이 대상의 버전 기록이 없습니다.")).toBeInTheDocument();
    expect(screen.queryByText("test-version")).not.toBeInTheDocument();
  });
  it("작업 기록 조회 실패를 표시하고 다시 시도한다", async () => {
    vi.mocked(api.getJobToolVersions).mockRejectedValueOnce(new Error("UI-503")).mockResolvedValueOnce({ ...snapshot, scope: "job_start" });
    const user = userEvent.setup();
    render(<ToolVersionsDialog target={{ kind: "job", id: "UI-JOB" }} onClose={vi.fn()} />);
    expect(await screen.findByText("도구 버전 조회에 실패했습니다.")).toBeInTheDocument();
    expect(screen.queryByText("이 대상의 버전 기록이 없습니다.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(await screen.findByText("test-version")).toBeInTheDocument();
    expect(api.getJobToolVersions).toHaveBeenCalledWith("UI-JOB");
  });
});
