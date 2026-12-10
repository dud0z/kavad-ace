import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import * as accountApi from "../accountApi";
import { RegistrationPage } from "./RegistrationPage";
import { AccountRequestPage } from "./AccountRequestPage";
vi.mock("../accountApi");

it("가입은 비밀번호 확인 후 신청하고 관리자 승인 대기를 표시한다", async () => {
  vi.mocked(accountApi.requestRegistration).mockResolvedValue({ message: "접수" });
  render(<RegistrationPage />);
  fireEvent.change(screen.getByLabelText("ID"), { target: { value: "new-user" } });
  fireEvent.change(screen.getByLabelText("비밀번호", { exact: true }), { target: { value: "new-password-123" } });
  fireEvent.change(screen.getByLabelText("비밀번호 확인"), { target: { value: "mismatching-password" } });
  fireEvent.click(screen.getByRole("button", { name: "승인 신청" }));
  expect(await screen.findByText("비밀번호 확인이 일치하지 않습니다.")).toBeInTheDocument();
  expect(screen.getByLabelText("비밀번호 확인")).toHaveFocus();
  expect(screen.getByLabelText("비밀번호 확인")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("비밀번호 확인")).toHaveAccessibleDescription("비밀번호 확인이 일치하지 않습니다.");
  expect(accountApi.requestRegistration).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("비밀번호 확인"), { target: { value: "new-password-123" } });
  expect(screen.getByLabelText("비밀번호 확인")).not.toHaveAttribute("aria-invalid");
  fireEvent.click(screen.getByRole("button", { name: "승인 신청" }));
  expect(await screen.findByText("가입 신청 접수 · 관리자 승인 대기")).toBeInTheDocument();
  expect(accountApi.requestRegistration).toHaveBeenCalledWith("new-user", "new-password-123");
  expect(screen.queryByLabelText("비밀번호", { exact: true })).not.toBeInTheDocument();
});

it("가입 입력 조건을 필드와 연결하고 계정 변경의 확인 오류에서 복구한다", () => {
  const registration = render(<RegistrationPage />);
  expect(screen.getByLabelText("ID")).toHaveAccessibleDescription("영문·숫자·._- 1~64자, 대소문자 구분 없음");
  expect(screen.getByLabelText("비밀번호", { exact: true })).toHaveAccessibleDescription("비밀번호는 12~128자로 입력하세요.");
  registration.unmount();
  render(<AccountRequestPage />);
  fireEvent.change(screen.getByLabelText("현재 ID"), { target: { value: "existing-user" } });
  fireEvent.change(screen.getByLabelText("새 비밀번호", { exact: true }), { target: { value: "reset-password-123" } });
  fireEvent.change(screen.getByLabelText("새 비밀번호 확인"), { target: { value: "different-password" } });
  fireEvent.click(screen.getByRole("button", { name: "변경 요청 제출" }));
  expect(screen.getByLabelText("새 비밀번호 확인")).toHaveFocus();
  expect(screen.getByLabelText("새 비밀번호 확인")).toHaveAccessibleDescription("비밀번호 확인이 일치하지 않습니다.");
  fireEvent.change(screen.getByLabelText("요청 종류"), { target: { value: "username_change" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByLabelText("변경할 ID")).toHaveAccessibleDescription("영문·숫자·._- 1~64자, 대소문자 구분 없음");
});

it("가입 API 실패는 제출 화면과 입력값을 유지한다", async () => {
  vi.mocked(accountApi.requestRegistration).mockRejectedValue(new Error("잠시 뒤 재시도해주세요."));
  render(<RegistrationPage />);
  fireEvent.change(screen.getByLabelText("ID"), { target: { value: "new-user" } });
  for (const label of ["비밀번호", "비밀번호 확인"]) fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value: "new-password-123" } });
  fireEvent.click(screen.getByRole("button", { name: "승인 신청" }));
  expect(await screen.findByText("잠시 뒤 재시도해주세요.")).toBeInTheDocument();
  expect(screen.getByLabelText("ID")).toHaveValue("new-user");
});

it("공개 비밀번호 재설정은 새 값을 요청에만 전달하고 본인 확인 대기를 안내한다", async () => {
  vi.mocked(accountApi.requestAccountChange).mockResolvedValue({ message: "접수" });
  render(<AccountRequestPage />);
  fireEvent.change(screen.getByLabelText("현재 ID"), { target: { value: "existing-user" } });
  for (const label of ["새 비밀번호", "새 비밀번호 확인"]) fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value: "reset-password-123" } });
  fireEvent.click(screen.getByRole("button", { name: "변경 요청 제출" }));
  expect(await screen.findByText("요청 접수 · 관리자 검토 대기")).toBeInTheDocument();
  expect(accountApi.requestAccountChange).toHaveBeenCalledWith({ username: "existing-user", kind: "password_reset", new_password: "reset-password-123", requested_username: undefined });
  expect(screen.queryByLabelText("새 비밀번호", { exact: true })).not.toBeInTheDocument();
});
