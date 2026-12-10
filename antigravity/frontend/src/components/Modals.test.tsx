import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../api";
import { ToastProvider } from "../context/Toast";
import { profile, project } from "../test/fixtures";
import { projectDisplayName, projectTargetLabel, runLabel } from "../lib/labels";
import { CreateProjectModal, CreateRunModal } from "./Modals";
vi.mock("../api");
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.createProject).mockResolvedValue(project(1)); });

it("활성 프로파일이 없어도 자유 타겟 프로젝트를 생성한다", async () => {
  const user = userEvent.setup(), created = vi.fn();
  render(<ToastProvider><CreateProjectModal profiles={[]} onClose={vi.fn()} onCreated={created} /></ToastProvider>);
  expect(screen.getByLabelText("항원 프로파일 (선택)")).toHaveValue("");
  expect(screen.getByRole("button", { name: "프로젝트 생성" })).toBeEnabled();
  await user.type(screen.getByLabelText(/프로젝트 명칭/), "공개 단백질 검토");
  await user.type(screen.getByLabelText("타겟 단백질 / 항원명 (선택)"), "Ubiquitin");
  await user.click(screen.getByRole("button", { name: "프로젝트 생성" }));
  await waitFor(() => expect(created).toHaveBeenCalledWith(project(1)));
  expect(api.createProject).toHaveBeenCalledExactlyOnceWith("공개 단백질 검토", null, undefined, "Ubiquitin");
});

it("등록된 프로파일 대신 자유 설정을 선택하고 타겟을 비워도 생성한다", async () => {
  const user = userEvent.setup();
  render(<ToastProvider><CreateProjectModal profiles={[profile]} onClose={vi.fn()} onCreated={vi.fn()} /></ToastProvider>);
  expect(screen.getByLabelText("항원 프로파일 (선택)")).toHaveValue("1");
  expect(screen.queryByLabelText("타겟 단백질 / 항원명 (선택)")).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("항원 프로파일 (선택)"), "");
  await user.type(screen.getByLabelText(/프로젝트 명칭/), "자유 설정 테스트");
  await user.click(screen.getByRole("button", { name: "프로젝트 생성" }));
  await waitFor(() => expect(api.createProject).toHaveBeenCalledExactlyOnceWith("자유 설정 테스트", null, undefined, undefined));
});

it("CUSTOM 내부 코드를 프로젝트와 분석 표시에서 숨긴다", () => {
  const custom = { ...project(1), profile: { ...profile, code: "CUSTOM" }, description: "대상 단백질: Ubiquitin\n메모" };
  expect(projectDisplayName(custom)).toBe("프로젝트 1");
  expect(projectTargetLabel(custom)).toBe("Ubiquitin");
  expect(runLabel({ id: 1, project_id: 1, status: "INITIALIZED", started_at: "", profile_snapshot_json: { code: "CUSTOM" } })).toContain("자유 설정");
  render(<ToastProvider><CreateRunModal project={custom} onClose={vi.fn()} onCreated={vi.fn()} /></ToastProvider>);
  expect(screen.getByText("자유 설정 · Ubiquitin")).toBeInTheDocument();
  expect(screen.queryByText(/CUSTOM/)).not.toBeInTheDocument();
});
