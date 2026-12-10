import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { RunWorkspaceContext } from "../context/runWorkspaceContext";
import { run, summary } from "../test/fixtures";
import { PipelineStepper } from "./PipelineStepper";

it("독립 MD 모듈 상세에 RMSD와 Mock 출처를 표시한다", async () => {
  const current = summary();
  current.md = { job_id: "MD", status: "SUCCEEDED", mean_rmsd_angstrom: 1.234, is_mock: true };
  render(<RunWorkspaceContext.Provider value={{ run: run(1), summary: current, dataVersion: "v1", jobs: [], refresh: async () => {}, error: null, loading: false }}>
    <PipelineStepper current="md" onSelect={vi.fn()} />
  </RunWorkspaceContext.Provider>);
  await userEvent.setup().click(screen.getByRole("button", { name: "분자동역학(MD) 도움말" }));
  expect(screen.getByText(/MD RMSD 1.23 Å · Mock/)).toBeInTheDocument();
});
