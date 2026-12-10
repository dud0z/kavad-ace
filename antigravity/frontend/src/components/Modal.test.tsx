import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Modal } from "./ui";

function open() {
  const onClose = vi.fn();
  render(<Modal title="전체 모듈" onClose={onClose}><label>모듈 검색<input /></label></Modal>);
  const dialog = screen.getByRole("dialog", { name: "전체 모듈" });
  // jsdom은 배치를 계산하지 않으므로 화면 가운데 놓인 대화상자의 상자를 지정한다.
  vi.spyOn(dialog, "getBoundingClientRect").mockReturnValue({ left: 200, top: 100, right: 800, bottom: 600, width: 600, height: 500, x: 200, y: 100, toJSON: () => ({}) });
  return { onClose, dialog };
}
const outside = { clientX: 50, clientY: 50 };
const inside = { clientX: 400, clientY: 300 };

it("어두운 바깥 영역을 누르면 닫는다", () => {
  const { onClose, dialog } = open();
  // 바깥 영역(::backdrop)의 이벤트는 dialog 자신을 대상으로 전달된다.
  fireEvent.mouseDown(dialog, outside);
  fireEvent.click(dialog, outside);
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("대화상자 안을 누르는 동작으로는 닫히지 않는다", () => {
  const { onClose, dialog } = open();
  const input = screen.getByLabelText("모듈 검색");
  fireEvent.mouseDown(input, inside);
  fireEvent.click(input, inside);
  // 대화상자 자체의 스크롤바·테두리는 대상이 dialog여도 상자 안쪽이다.
  fireEvent.mouseDown(dialog, { clientX: 795, clientY: 300 });
  fireEvent.click(dialog, { clientX: 795, clientY: 300 });
  expect(onClose).not.toHaveBeenCalled();
});

it("안에서 누른 채 바깥으로 끌어 놓거나 바깥에서 눌러 안에서 놓으면 닫히지 않는다", () => {
  const { onClose, dialog } = open();
  // 입력 글자를 끌어 선택하다가 바깥에서 놓은 경우
  fireEvent.mouseDown(screen.getByLabelText("모듈 검색"), inside);
  fireEvent.click(dialog, outside);
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.mouseDown(dialog, outside);
  fireEvent.click(dialog, inside);
  expect(onClose).not.toHaveBeenCalled();
  // 이전에 누른 자리는 다음 클릭에 이어지지 않는다.
  fireEvent.click(dialog, outside);
  expect(onClose).not.toHaveBeenCalled();
});

it("닫기 버튼과 Esc는 그대로 동작한다", () => {
  const { onClose, dialog } = open();
  fireEvent.click(screen.getByRole("button", { name: "닫기" }));
  fireEvent(dialog, new Event("cancel", { cancelable: true }));
  expect(onClose).toHaveBeenCalledTimes(2);
});
