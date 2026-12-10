import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { AuthContext } from "../context/authContext";
import * as api from "../noticeApi";
import type { Notice } from "../noticeApi";
import { NoticeBoard } from "./NoticeBoard";

vi.mock("../noticeApi");
const item: Notice = { id: 1, title: "공개 안내", body: "첫 줄\n<strong>평문</strong>", pinned: true, published_at: "2026-10-15T03:00:00Z", updated_at: "2026-10-15T03:00:00Z" };
const page = (items: Notice[], total = items.length, offset = 0) => ({ items, total, offset, limit: 5 });
function mount(admin = false) {
  return render(admin ? <AuthContext.Provider value={{ user: { id: 1, username: "review", role: "admin", active: true }, signOut: async () => {} }}><NoticeBoard /></AuthContext.Provider> : <NoticeBoard />);
}
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.listNotices).mockResolvedValue(page([item])); });

it("공개 방문자는 공지를 읽을 수 있지만 관리 기능은 없고 본문은 평문이다", async () => {
  const view = mount();
  fireEvent.click(await screen.findByRole("button", { name: /공개 안내/ }));
  expect(screen.getByRole("heading", { name: "공개 안내" })).toBeInTheDocument();
  expect(screen.getByText(/<strong>평문<\/strong>/)).toBeInTheDocument();
  expect(view.container.querySelector("strong")).toBeNull();
  expect(screen.queryByRole("button", { name: "수정" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "공지 작성" })).not.toBeInTheDocument();
  expect(api.createNotice).not.toHaveBeenCalled();
});

it("초기 빈 목록과 조회 실패를 구분하고 실패 시 재시도한다", async () => {
  vi.mocked(api.listNotices).mockRejectedValueOnce(new Error("공지 연결 실패")).mockResolvedValueOnce(page([]));
  mount();
  expect(await screen.findByText("공지사항 조회에 실패했습니다.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "공지사항 조회 오류 도움말" }));
  expect(await screen.findByText("공지 연결 실패")).toBeInTheDocument();
  expect(screen.queryByText("등록된 공지사항이 없습니다.")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "공지사항 새로고침" }));
  expect(await screen.findByText("등록된 공지사항이 없습니다.")).toBeInTheDocument();
});

it("관리자는 공지를 작성하고 고정 여부와 평문 본문을 저장한다", async () => {
  vi.mocked(api.createNotice).mockResolvedValue({ ...item, id: 2 });
  mount(true);
  fireEvent.click(await screen.findByRole("button", { name: "공지 작성" }));
  fireEvent.change(screen.getByLabelText("제목"), { target: { value: "  새 공지  " } });
  fireEvent.change(screen.getByLabelText("내용"), { target: { value: "본문\n두 번째 줄" } });
  fireEvent.click(screen.getByLabelText("상단 고정"));
  fireEvent.click(screen.getByRole("button", { name: "공지 저장" }));
  await waitFor(() => expect(api.createNotice).toHaveBeenCalledWith({ title: "새 공지", body: "본문\n두 번째 줄", pinned: true }));
  expect(await screen.findByText("공지사항을 저장했습니다.")).toBeInTheDocument();
});

it("공백 입력은 저장을 막고 저장 오류가 나도 입력과 재시도 기능을 유지한다", async () => {
  vi.mocked(api.createNotice).mockRejectedValue(new Error("저장 거부"));
  mount(true);
  fireEvent.click(await screen.findByRole("button", { name: "공지 작성" }));
  fireEvent.change(screen.getByLabelText("제목"), { target: { value: "   " } });
  fireEvent.change(screen.getByLabelText("내용"), { target: { value: "본문" } });
  expect(screen.getByRole("button", { name: "공지 저장" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("제목"), { target: { value: "제목" } });
  fireEvent.click(screen.getByRole("button", { name: "공지 저장" }));
  expect(await screen.findByText("저장 거부")).toBeInTheDocument();
  expect(screen.getByLabelText("제목")).toHaveValue("제목");
  expect(screen.getByRole("button", { name: "공지 저장" })).toBeEnabled();
});

it("관리자는 기존 공지를 수정하고 별도 확인 뒤 삭제한다", async () => {
  let rows = [item];
  vi.mocked(api.listNotices).mockImplementation(async () => page(rows));
  vi.mocked(api.updateNotice).mockImplementation(async (_id, value) => { rows = [{ ...item, ...value }]; return rows[0]; });
  vi.mocked(api.removeNotice).mockImplementation(async () => { rows = []; });
  mount(true);
  fireEvent.click(await screen.findByRole("button", { name: /공개 안내/ }));
  fireEvent.click(screen.getByRole("button", { name: "수정" }));
  expect(screen.getByLabelText("내용")).toHaveValue(item.body);
  fireEvent.change(screen.getByLabelText("제목"), { target: { value: "수정 안내" } });
  fireEvent.click(screen.getByRole("button", { name: "공지 저장" }));
  fireEvent.click(await screen.findByRole("button", { name: /수정 안내/ }));
  fireEvent.click(screen.getByRole("button", { name: "삭제" }));
  expect(api.removeNotice).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "삭제 확인" }));
  await waitFor(() => expect(api.removeNotice).toHaveBeenCalledWith(1));
  expect(await screen.findByText("등록된 공지사항이 없습니다.")).toBeInTheDocument();
});

it("페이지를 바꾸면 정해진 5개 단위로 조회한다", async () => {
  vi.mocked(api.listNotices).mockImplementation(async (offset = 0) => page([{ ...item, id: offset + 1 }], 12, offset));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "다음 공지" }));
  await waitFor(() => expect(api.listNotices).toHaveBeenLastCalledWith(5, 5));
  expect(await screen.findByText("2 / 3")).toBeInTheDocument();
});
