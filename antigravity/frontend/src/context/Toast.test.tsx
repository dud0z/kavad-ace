import { useState } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { ToastProvider } from "./Toast";
import { useToast } from "./toastContext";
import { Button, Modal } from "../components/ui";

function Actions() {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  return <>
    <Button onClick={() => toast.success("저장했습니다.")}>결과 알림</Button>
    <Button onClick={() => setOpen(true)}>설정 열기</Button>
    {open && <Modal title="검증 설정" onClose={() => setOpen(false)}>
      <Button onClick={() => toast.success("준비했습니다.")}>준비</Button>
      <Button onClick={() => setOpen(false)}>설정 닫기</Button>
    </Modal>}
  </>;
}

it("열린 네이티브 모달 안에 토스트를 표시하고 닫은 뒤에도 본문에서 유지한다", async () => {
  const user = userEvent.setup();
  render(<ToastProvider><Actions /></ToastProvider>);
  await user.click(screen.getByRole("button", { name: "설정 열기" }));
  const dialog = screen.getByRole("dialog", { name: "검증 설정" });
  await user.click(within(dialog).getByRole("button", { name: "준비" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent("준비했습니다.");
  await user.click(within(dialog).getByRole("button", { name: "설정 닫기" }));
  await waitFor(() => expect(document.body).toContainElement(screen.getByRole("status")));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("준비했습니다.");
  await user.click(screen.getByRole("button", { name: "알림 닫기" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("기존 토스트도 새로 열린 모달의 접근성 범위로 이동한다", async () => {
  const user = userEvent.setup();
  render(<ToastProvider><Actions /></ToastProvider>);
  await user.click(screen.getByRole("button", { name: "결과 알림" }));
  await user.click(screen.getByRole("button", { name: "설정 열기" }));
  const dialog = screen.getByRole("dialog", { name: "검증 설정" });
  expect(await within(dialog).findByRole("status")).toHaveTextContent("저장했습니다.");
});
