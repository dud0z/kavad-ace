import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { FileInput } from "./ui";

it("파일 선택·취소·재선택을 반영하고 선택창을 닫아도 기존 파일을 유지한다", async () => {
  const selected = vi.fn();
  function Example() {
    const [file, setFile] = useState<File | null>(null);
    return <>
      <label htmlFor="example-file">요약 파일</label>
      <FileInput id="example-file" accept=".json" file={file} onFileChange={value => { setFile(value); selected(value); }} />
      <button onClick={() => setFile(null)}>선택 취소</button>
    </>;
  }
  const user = userEvent.setup();
  render(<Example />);
  const input = screen.getByLabelText("요약 파일") as HTMLInputElement;
  const file = new File(["{}"], "긴_파일명_확인용_md_summary.json", { type: "application/json" });
  await user.tab();
  expect(input).toHaveFocus();
  expect(input).toHaveAccessibleDescription("선택된 파일 없음");
  await user.upload(input, file);
  expect(input.files?.[0]).toBe(file);
  expect(screen.getByText(file.name)).toBeVisible();
  expect(input).toHaveAccessibleDescription(file.name);
  fireEvent(input, new Event("cancel"));
  expect(input.files?.[0]).toBe(file);
  await user.click(screen.getByRole("button", { name: "선택 취소" }));
  expect(input.files).toHaveLength(0);
  expect(screen.getByText("선택된 파일 없음")).toBeVisible();
  await user.upload(input, file);
  expect(selected).toHaveBeenCalledTimes(2);
});

it("비활성화 중에는 선택하지 못하고 파일 형식·필수 표시·도움말을 유지한다", async () => {
  const selected = vi.fn();
  render(<>
    <p id="csv-help">CSV 파일을 선택하세요.</p>
    <FileInput aria-label="출력 파일" aria-describedby="csv-help" aria-required="true" accept=".csv" disabled
      file={null} onFileChange={selected} />
    <button>다음 항목</button>
  </>);
  const user = userEvent.setup();
  const input = screen.getByLabelText("출력 파일");
  expect(input).toBeDisabled();
  expect(input).toHaveAttribute("accept", ".csv");
  expect(input).toHaveAttribute("aria-required", "true");
  expect(input).toHaveAccessibleDescription("CSV 파일을 선택하세요. 선택된 파일 없음");
  await user.upload(input, new File(["sample"], "sample.csv", { type: "text/csv" }));
  expect(selected).not.toHaveBeenCalled();
  await user.tab();
  expect(screen.getByRole("button", { name: "다음 항목" })).toHaveFocus();
});
