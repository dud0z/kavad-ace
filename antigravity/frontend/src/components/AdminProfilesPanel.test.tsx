import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "../adminApi";
import { ToastProvider } from "../context/Toast";
import { profile } from "../test/fixtures";
import { AdminProfilesPanel } from "./AdminProfilesPanel";

vi.mock("../adminApi");
const item: api.AdminProfile = {
  ...profile, version: "1.2.3", project_count: 2,
  collection_rules_json: { organism: "Gallus gallus", length_range: [250, 320], extra_terms: ["public"], db: "protein", custom_flag: true },
  structure_rules_json: { query: "7LKH", max_resolution: 4, methods: ["ELECTRON MICROSCOPY"] },
  cvv_config_json: {}, hla_json: { alleles: [], custom_flag: true }, clustering_json: { representative_count: 3 },
};
const page = () => <ToastProvider><AdminProfilesPanel /></ToastProvider>;
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.listAdminProfiles).mockResolvedValue([item]);
  vi.mocked(api.createAdminProfile).mockResolvedValue(profile);
  vi.mocked(api.updateAdminProfile).mockResolvedValue(profile);
});

it("프로파일 목록과 연결 수를 조회하고 신규 설정을 등록한다", async () => {
  const user = userEvent.setup(); render(page());
  expect(await screen.findByRole("cell", { name: "DEMO" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "2" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "새 프로파일 등록" }));
  const form = within(screen.getByRole("dialog"));
  await user.type(form.getByLabelText("명칭 (필수)"), "공개 단백질");
  await user.type(form.getByLabelText("코드 (필수)"), "PUBLIC-UBQ");
  await user.type(form.getByLabelText("타겟 단백질 (필수)"), "Ubiquitin");
  await user.type(form.getByLabelText("생물종 / 유기체 (Organism)"), "Homo sapiens");
  await user.type(form.getByLabelText("유전자명 (Gene)"), "UBB");
  fireEvent.change(form.getByLabelText("최소 길이 (aa)"), { target: { value: "70" } });
  fireEvent.change(form.getByLabelText("최대 길이 (aa)"), { target: { value: "85" } });
  await user.type(form.getByLabelText("기본 검색어"), "1UBQ");
  await user.click(form.getByRole("button", { name: "등록" }));
  await waitFor(() => expect(api.createAdminProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    code: "PUBLIC-UBQ", name: "공개 단백질", version: "1.0.0", target_protein: "Ubiquitin",
    collection_rules_json: { organism: "Homo sapiens", gene: "UBB", length_min: 70, length_max: 85 },
    structure_rules_json: { query: "1UBQ" }, cvv_config_json: {}, active: true,
  })));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

it("명칭만 수정하면 기존 규칙·숙주·클러스터링 설정은 PATCH에서 생략한다", async () => {
  const user = userEvent.setup(); render(page());
  await user.click(await screen.findByRole("button", { name: "DEMO 수정" }));
  expect(screen.getByLabelText("코드 (필수)")).toBeDisabled();
  await user.clear(screen.getByLabelText("명칭 (필수)"));
  await user.type(screen.getByLabelText("명칭 (필수)"), "변경 명칭");
  await user.click(screen.getByRole("button", { name: "수정 저장" }));
  await waitFor(() => expect(api.updateAdminProfile).toHaveBeenCalledExactlyOnceWith(1, { name: "변경 명칭", target_protein: item.target_protein, version: "1.2.3" }));
});

it("규칙을 편집해도 노출하지 않는 JSON 키를 보존하며 실패 시 입력을 유지한다", async () => {
  vi.mocked(api.updateAdminProfile).mockRejectedValueOnce(new Error("저장 실패"));
  const user = userEvent.setup(); render(page());
  await user.click(await screen.findByRole("button", { name: "DEMO 수정" }));
  await user.type(screen.getByLabelText("유전자명 (Gene)"), "SCAP");
  await user.clear(screen.getByLabelText("최대 해상도 (Å)"));
  await user.type(screen.getByLabelText("기본 HLA 대립유전자 (쉼표 구분 · 선택)"), "HLA-A*02:01");
  await user.click(screen.getByRole("button", { name: "수정 저장" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("저장 실패");
  expect(screen.getByLabelText("유전자명 (Gene)")).toHaveValue("SCAP");
  expect(api.updateAdminProfile).toHaveBeenLastCalledWith(1, expect.objectContaining({
    collection_rules_json: { organism: "Gallus gallus", gene: "SCAP", length_min: 250, length_max: 320, extra_terms: ["public"], db: "protein", custom_flag: true },
    structure_rules_json: { query: "7LKH", methods: ["ELECTRON MICROSCOPY"] },
    hla_json: { alleles: ["HLA-A*02:01"], custom_flag: true },
  }));
});

it("상태 전환은 활성 여부만 수정한다", async () => {
  const user = userEvent.setup(); render(page());
  await user.click(await screen.findByRole("button", { name: "DEMO 비활성화" }));
  await waitFor(() => expect(api.updateAdminProfile).toHaveBeenCalledExactlyOnceWith(1, { active: false }));
});

it.each([0, 2])("연결 프로젝트 %i개의 제거 결과를 구분하고 확인 뒤에만 요청한다", async count => {
  vi.mocked(api.listAdminProfiles).mockResolvedValue([{ ...item, project_count: count }]);
  vi.mocked(api.deleteAdminProfile).mockResolvedValue({ id: 1, project_count: count, action: count ? "deactivated" : "deleted" });
  const user = userEvent.setup(); render(page());
  await user.click(await screen.findByRole("button", { name: "DEMO 제거" }));
  const dialog = within(screen.getByRole("dialog", { name: "프로파일 제거 확인" }));
  expect(dialog.getByText(count ? /기존 프로젝트와 분석 이력은 보존/ : /복원할 수 없습니다/)).toBeInTheDocument();
  expect(api.deleteAdminProfile).not.toHaveBeenCalled();
  await user.click(dialog.getByRole("button", { name: count ? "비활성화 확인" : "삭제 확인" }));
  await waitFor(() => expect(api.deleteAdminProfile).toHaveBeenCalledExactlyOnceWith(1));
});
