import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { getPlatformVersions } from "../api";
import { AuthContext } from "../context/authContext";
import type { PlatformVersions } from "../types";
import { TechnologyDialog } from "./TechnologyDialog";

vi.mock("../api", () => ({ getPlatformVersions: vi.fn() }));
const info: PlatformVersions = {
  application_version: "1.1.0", checked_at: "2026-11-06T00:00:00+00:00", adapter_mode: "mock",
  tools: [
    { name: "fastapi", category: "package", version: "7.8.9", status: "KNOWN", source: "installed-package" },
    { name: "openmm", category: "package", version: null, status: "NOT_INSTALLED", source: "installed-package" },
    { name: "postgresql", category: "database", version: null, status: "UNKNOWN", source: "database-dialect" },
  ],
};

function page(loggedIn = true) {
  return <AuthContext.Provider value={loggedIn ? {
    user: { id: 1, username: "researcher", role: "researcher", active: true }, signOut: vi.fn(async () => {}),
  } : null}><TechnologyDialog onClose={vi.fn()} /></AuthContext.Provider>;
}
beforeEach(() => { vi.resetAllMocks(); vi.mocked(getPlatformVersions).mockResolvedValue(info); });

it("비로그인 상태에서도 빌드 버전을 제공하고 보호된 서버 정보는 조회하지 않는다", async () => {
  const user = userEvent.setup();
  render(page(false));
  const table = within(screen.getByRole("region", { name: "프론트엔드 기술 스택 버전" }));
  expect(table.getByRole("rowheader", { name: "React" })).toBeInTheDocument();
  expect(table.getByRole("rowheader", { name: "Mol*" })).toBeInTheDocument();
  expect(table.getByText("프론트엔드 빌드 실행 환경")).toBeInTheDocument();
  await user.click(screen.getByRole("tab", { name: "서버 · 분석 도구" }));
  expect(screen.getByText(/로그인하면 현재 API 서버/)).toBeInTheDocument();
  expect(getPlatformVersions).not.toHaveBeenCalled();
});

it("현재 API 버전과 미설치·미확인을 구분해 표시한다", async () => {
  const user = userEvent.setup();
  render(page());
  expect(await screen.findByRole("heading", { name: "기술 스택 · 버전 v1.1.0" })).toBeInTheDocument();
  expect(screen.queryByText(/구성 기술과 버전 확인/)).not.toBeInTheDocument();
  expect(screen.getAllByText("v1.1.0")).toHaveLength(1);
  await user.click(screen.getByRole("tab", { name: "서버 · 분석 도구" }));
  const table = within(screen.getByRole("region", { name: "서버 기술 스택 버전" }));
  expect(table.getByRole("row", { name: /FastAPI/ })).toHaveTextContent("7.8.9");
  expect(table.getByRole("row", { name: /OpenMM/ })).toHaveTextContent("미설치");
  expect(table.getByRole("row", { name: /PostgreSQL/ })).toHaveTextContent("미확인");
  expect(screen.getByText(/현재 API 서버 설치 정보/)).toHaveTextContent("샘플 환경");
});

it("서버 조회 실패를 재시도할 수 있고 화면 빌드 정보는 계속 사용할 수 있다", async () => {
  vi.mocked(getPlatformVersions).mockRejectedValueOnce(new Error("연결 실패"));
  const user = userEvent.setup();
  render(page());
  await user.click(screen.getByRole("tab", { name: "서버 · 분석 도구" }));
  expect(await screen.findByText("서버 기술 스택 조회에 실패했습니다.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "다시 시도" }));
  expect(await screen.findByText("7.8.9")).toBeInTheDocument();
  await user.click(screen.getByRole("tab", { name: "화면 · 빌드" }));
  expect(screen.getByRole("rowheader", { name: "React" })).toBeInTheDocument();
});
