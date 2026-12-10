import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import * as api from "../adminApi";
import { adminResources } from "../test/resourceFixtures";
import { AdminResourcePanel } from "./AdminResourcePanel";

vi.mock("../adminApi", async original => ({ ...await original<typeof import("../adminApi")>(), getAdminResources: vi.fn(), updateResourcePolicy: vi.fn(), setResourcePause: vi.fn(), setResourceDevice: vi.fn() }));
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.getAdminResources).mockResolvedValue(adminResources()); });

it("RAM 배정 예산과 예약, 컨테이너 강제 상한 및 VRAM 관측을 구별한다", async () => {
  render(<AdminResourcePanel />);
  await screen.findByRole("form", { name: "자원 배정 정책" });
  expect(screen.getByText("컨테이너 강제 메모리 상한").nextElementSibling).toHaveTextContent("16.0 GB");
  expect(screen.getByText(/고정 용량 예약이나 가용 용량 보장이 아닙니다/)).toBeInTheDocument();
  expect(screen.getByLabelText("기본 RAM 등급")).toHaveValue("small");
  expect(screen.getByLabelText("small 등급 용량 (GB)")).toHaveValue(2);
  expect(screen.getByText(/종료 미확인 작업도 사용 중에 포함/)).toBeInTheDocument();
  // 사용률과 저장 가능한 범위를 값을 넣기 전에 보여 준다.
  expect(screen.getByRole("progressbar", { name: "메모리 배정 사용률" })).toHaveAttribute("aria-valuenow", "17");
  expect(screen.getByRole("progressbar", { name: "실행 슬롯 사용률" })).toHaveAttribute("aria-valuenow", "33");
  expect(screen.getByText("새 작업을 바로 배정할 수 있습니다")).toBeInTheDocument();
  expect(screen.getByText("저장 가능 범위 2.0 GB ~ 15.5 GB")).toBeInTheDocument();
  expect(screen.getByText("저장 가능 범위 1 ~ 3개")).toBeInTheDocument();
});

it("정책 저장은 버전과 바이트를 보내고 최신 정책을 다시 조회한다", async () => {
  const user = userEvent.setup(); render(<AdminResourcePanel />);
  const input = await screen.findByLabelText("메모리 배정 용량 (GB)");
  await user.clear(input); await user.type(input, "10");
  const updated = adminResources(); updated.pool.policy_version = 8; updated.pool.ram_capacity_bytes = 10 * 1024 ** 3;
  vi.mocked(api.updateResourcePolicy).mockResolvedValue(updated); vi.mocked(api.getAdminResources).mockResolvedValue(updated);
  await user.click(screen.getByRole("button", { name: "배정 정책 저장" }));
  await waitFor(() => expect(api.updateResourcePolicy).toHaveBeenCalledExactlyOnceWith({ expected_version: 7, ram_capacity_bytes: 10 * 1024 ** 3, slot_capacity: 3 }));
  expect(await screen.findByText(/정책 버전 8/)).toBeInTheDocument();
  expect(api.getAdminResources).toHaveBeenCalledTimes(2);
});

it("등급별 메모리 용량과 기본 등급을 수정해 저장할 수 있다", async () => {
  const user = userEvent.setup(); render(<AdminResourcePanel />);
  const smallInput = await screen.findByLabelText("small 등급 용량 (GB)");
  const mediumInput = screen.getByLabelText("medium 등급 용량 (GB)");
  const defaultSelect = screen.getByLabelText("기본 RAM 등급");
  await user.clear(smallInput); await user.type(smallInput, "4");
  await user.clear(mediumInput); await user.type(mediumInput, "8");
  await user.selectOptions(defaultSelect, "medium");
  const updated = adminResources();
  updated.pool.policy_version = 8;
  updated.pool.default_grade = "medium";
  updated.pool.grades = [
    { name: "small", ram_bytes: 4 * 1024 ** 3 },
    { name: "medium", ram_bytes: 8 * 1024 ** 3 },
    { name: "large", ram_bytes: 16 * 1024 ** 3 },
  ];
  vi.mocked(api.updateResourcePolicy).mockResolvedValue(updated);
  vi.mocked(api.getAdminResources).mockResolvedValue(updated);
  await user.click(screen.getByRole("button", { name: "배정 정책 저장" }));
  await waitFor(() => expect(api.updateResourcePolicy).toHaveBeenCalledExactlyOnceWith({
    expected_version: 7,
    ram_capacity_bytes: 12 * 1024 ** 3,
    slot_capacity: 3,
    grades_json: { small: 4 * 1024 ** 3, medium: 8 * 1024 ** 3, large: 16 * 1024 ** 3 },
    default_grade: "medium",
  }));
});

it("409 충돌은 최신 정책을 재조회하고 최신 값으로 다시 확인하게 한다", async () => {
  const user = userEvent.setup(); render(<AdminResourcePanel />);
  await screen.findByRole("form", { name: "자원 배정 정책" });
  const latest = adminResources(); latest.pool.policy_version = 8; latest.pool.ram_capacity_bytes = 20 * 1024 ** 3;
  vi.mocked(api.getAdminResources).mockResolvedValue(latest);
  vi.mocked(api.updateResourcePolicy).mockRejectedValue(new ApiError(409, "현재 예약보다 작습니다."));
  await user.click(screen.getByRole("button", { name: "배정 정책 저장" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("최신 상태를 다시 조회했습니다");
  await waitFor(() => expect(screen.getByLabelText("메모리 배정 용량 (GB)")).toHaveValue(20));
  expect(api.getAdminResources).toHaveBeenCalledTimes(2);
  expect(api.updateResourcePolicy).toHaveBeenCalledTimes(1);
});

it("배정 일시 중지와 GPU 제외는 기존 RAM·슬롯 예약을 유지한다", async () => {
  const user = userEvent.setup(); render(<AdminResourcePanel />);
  await screen.findByRole("form", { name: "자원 배정 정책" });
  const paused = adminResources(); paused.pool.paused = true; paused.pool.policy_version = 8;
  vi.mocked(api.setResourcePause).mockResolvedValue(paused); vi.mocked(api.getAdminResources).mockResolvedValue(paused);
  await user.click(screen.getByRole("button", { name: "새 작업 배정 일시 중지" }));
  // 대기 작업 전체에 영향을 주므로 영향 범위를 알린 뒤 확인을 받는다.
  expect(api.setResourcePause).not.toHaveBeenCalled();
  expect(screen.getByText(/지금 대기 중인 작업 3건과/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "일시 중지 확인" }));
  await screen.findByRole("button", { name: "새 작업 배정 허용" });
  expect(screen.getByText("새 작업 배정을 일시 중지한 상태입니다")).toBeInTheDocument();
  expect(api.setResourcePause).toHaveBeenCalledExactlyOnceWith(true, 7);
  const disabled = adminResources(); disabled.pool = { ...paused.pool, policy_version: 9 }; disabled.devices[0].enabled = false;
  vi.mocked(api.setResourceDevice).mockResolvedValue(disabled); vi.mocked(api.getAdminResources).mockResolvedValue(disabled);
  await user.click(screen.getByRole("button", { name: "화면 검증 GPU 새 배정 제외" }));
  expect(api.setResourceDevice).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "화면 검증 GPU 새 배정 제외 확인" }));
  await screen.findByRole("button", { name: "화면 검증 GPU 새 배정 허용" });
  expect(api.setResourceDevice).toHaveBeenCalledExactlyOnceWith("GPU-ui-01", false, 8);
  const gpu = screen.getByRole("row", { name: /화면 검증 GPU/ });
  expect(within(gpu).getByText("UI-GPU-HELD")).toBeInTheDocument();
  expect(within(gpu).getByText("1 / 1")).toBeInTheDocument();
});

it("미관측 워커·VRAM 값을 0으로 표시하지 않는다", async () => {
  const data = adminResources(); data.pool.worker = { state: "UNKNOWN", observed_at: null, memory_limit_bytes: null, memory_current_bytes: null, concurrency: null, reason: "NO_WORKER_AVAILABLE" };
  data.devices[0] = { ...data.devices[0], telemetry_state: "UNKNOWN", vram_total_bytes: null, vram_used_bytes: null, observed_at: null };
  vi.mocked(api.getAdminResources).mockResolvedValue(data); render(<AdminResourcePanel />);
  await screen.findByRole("form", { name: "자원 배정 정책" });
  expect(screen.getByText("컨테이너 강제 메모리 상한").nextElementSibling).toHaveTextContent("미확인");
  expect(screen.getByText("워커 동시 실행 수").nextElementSibling).toHaveTextContent("미확인");
  expect(screen.queryByText("0 B")).not.toBeInTheDocument();
  // 워커 상한을 모르면 범위를 지어내지 않고 저장을 막는다.
  expect(screen.getByText("작업 서버 확인 대기")).toBeInTheDocument();
  expect(screen.getByText("저장 가능 범위 2.0 GB ~ 미확인")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "배정 정책 저장" })).toBeDisabled();
});

it("허용 범위를 벗어난 값은 서버에 보내기 전에 이유를 알린다", async () => {
  const user = userEvent.setup(); render(<AdminResourcePanel />);
  const input = await screen.findByLabelText("메모리 배정 용량 (GB)");
  await user.clear(input); await user.type(input, "16");
  expect(screen.getByText(/15\.5 GB보다 크게 저장할 수 없습니다/)).toBeInTheDocument();
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("button", { name: "배정 정책 저장" })).toBeDisabled();
  const slots = screen.getByLabelText("실행 슬롯 수");
  await user.clear(slots); await user.type(slots, "4");
  expect(screen.getByText("워커 동시 실행 수 3개보다 크게 저장할 수 없습니다.")).toBeInTheDocument();
  expect(api.updateResourcePolicy).not.toHaveBeenCalled();
});

it("자원이 가득 차면 새 작업이 대기하는 이유를 먼저 알린다", async () => {
  const data = adminResources(); data.pool.slots_reserved = 3;
  vi.mocked(api.getAdminResources).mockResolvedValue(data); render(<AdminResourcePanel />);
  expect(await screen.findByText("실행 슬롯이 모두 사용 중입니다")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "실행 슬롯 사용률" })).toHaveAttribute("aria-valuetext", "100% · 가득 참");
});

it("새로 감지된 물리 GPU의 승인 안내를 표시하고 이름 설정과 배정 허용을 수행한다", async () => {
  const user = userEvent.setup();
  const data = adminResources();
  data.devices[0] = { ...data.devices[0], name: "NVIDIA GeForce RTX 5070 Ti", enabled: false, reserved_slots: 0, job_id: null };
  vi.mocked(api.getAdminResources).mockResolvedValue(data);
  render(<AdminResourcePanel />);
  expect(await screen.findByText("승인 대기 중이거나 배정 제외된 물리 GPU가 있습니다")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "NVIDIA GeForce RTX 5070 Ti 이름 설정" }));
  const nameInput = screen.getByLabelText("GPU-ui-01 장치 표시 이름");
  await user.clear(nameInput);
  await user.type(nameInput, "서버 주 연산 GPU (5070 Ti)");
  const renamed = adminResources();
  renamed.pool.policy_version = 8;
  renamed.devices[0] = { ...data.devices[0], name: "서버 주 연산 GPU (5070 Ti)" };
  vi.mocked(api.setResourceDevice).mockResolvedValue(renamed);
  vi.mocked(api.getAdminResources).mockResolvedValue(renamed);
  await user.click(screen.getByRole("button", { name: "이름 저장" }));
  await waitFor(() => expect(api.setResourceDevice).toHaveBeenCalledExactlyOnceWith("GPU-ui-01", false, 7, "서버 주 연산 GPU (5070 Ti)"));
  const approved = adminResources();
  approved.pool.policy_version = 9;
  approved.devices[0] = { ...renamed.devices[0], enabled: true };
  vi.mocked(api.setResourceDevice).mockResolvedValue(approved);
  vi.mocked(api.getAdminResources).mockResolvedValue(approved);
  await user.click(await screen.findByRole("button", { name: "서버 주 연산 GPU (5070 Ti) 새 배정 허용" }));
  await waitFor(() => expect(api.setResourceDevice).toHaveBeenCalledWith("GPU-ui-01", true, 8));
});
