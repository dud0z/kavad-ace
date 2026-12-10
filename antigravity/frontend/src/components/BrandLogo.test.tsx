import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { BrandLogo } from "./BrandLogo";

it.each([false, true])("간결한 표시 %s에서도 중립 브랜드 심볼과 플랫폼 이름을 표시한다", compact => {
  render(<BrandLogo compact={compact} />);
  expect(screen.getByText("KAVAD-ACE")).toBeInTheDocument();
  expect(screen.getByTitle("Antigen Candidate Evaluation Platform")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "KAVAD-ACE 심볼" })).toHaveAttribute("src", "/brand/kavad-ace-mark.svg");
  if (compact) {
    expect(screen.queryByText("항원 후보 평가 플랫폼")).not.toBeInTheDocument();
  } else {
    expect(screen.getByText("항원 후보 평가 플랫폼")).toBeInTheDocument();
  }
});
