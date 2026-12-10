import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { AdminStoragePanel } from "./AdminStoragePanel";

it("논리 예산·예약과 실제 디스크 여유를 구분하고 확인된 0을 유지한다", () => {
  render(<AdminStoragePanel storage={{ state: "KNOWN", budget_bytes: 20 * 1024 ** 3, min_free_bytes: 1024 ** 3,
    index_budget_bytes: 128 * 1024 ** 2, session_ttl_seconds: 86400, reserved_bytes: 0, outstanding_bytes: 0,
    reservation_count: 0, filesystem_total_bytes: 100 * 1024 ** 3, filesystem_free_bytes: 10 * 1024 ** 3,
    admission_available_bytes: 9 * 1024 ** 3, checked_at: "2026-11-09T00:00:00Z", error_code: null }} />);
  expect(screen.getByText("한도").nextElementSibling).toHaveTextContent("20.0 GB");
  expect(screen.getByText("현재 디스크 여유").nextElementSibling).toHaveTextContent("10.0 GB");
  expect(screen.getByText("업로드가 잡아 둔 공간").nextElementSibling).toHaveTextContent("0 B");
  expect(screen.getByText("새 업로드를 받을 수 있는 크기").nextElementSibling).toHaveTextContent("9.0 GB");
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "저장 디스크 사용률" })).toHaveAttribute("aria-valuetext", "90% · 거의 참");
  expect(screen.getByRole("progressbar", { name: "업로드 임시 저장 한도 사용률" })).toHaveAttribute("aria-valuenow", "0");
});

it("새 업로드를 막는 원인이 디스크인지 한도인지 구분한다", () => {
  const base = { state: "KNOWN", budget_bytes: 20 * 1024 ** 3, min_free_bytes: 1024 ** 3, index_budget_bytes: 128 * 1024 ** 2,
    session_ttl_seconds: 86400, reserved_bytes: 20 * 1024 ** 3, outstanding_bytes: 0, reservation_count: 2,
    filesystem_total_bytes: 100 * 1024 ** 3, filesystem_free_bytes: 50 * 1024 ** 3, admission_available_bytes: 0,
    checked_at: "2026-11-09T00:00:00Z", error_code: null };
  const { rerender } = render(<AdminStoragePanel storage={base} />);
  expect(screen.getByText("업로드 임시 저장 한도가 가득 찼습니다")).toBeInTheDocument();
  rerender(<AdminStoragePanel storage={{ ...base, filesystem_free_bytes: 1024 ** 3 / 2 }} />);
  expect(screen.getByText("디스크 여유가 부족해 새 업로드를 받지 않습니다")).toBeInTheDocument();
  expect(screen.queryByText("업로드 임시 저장 한도가 가득 찼습니다")).not.toBeInTheDocument();
});

it("과거 응답과 관측 실패를 여유 공간 0으로 바꾸지 않는다", () => {
  render(<AdminStoragePanel storage={undefined} />);
  expect(screen.getByRole("status")).toHaveTextContent("미확인 값을 여유 공간으로 사용하지 않습니다");
  expect(screen.getByText("현재 디스크 여유").nextElementSibling).toHaveTextContent("미확인");
});
