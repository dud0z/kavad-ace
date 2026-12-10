import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { jobResources } from "../test/resourceFixtures";
import { resourceQueueReasons } from "../lib/jobResources";
import { JobResourceFeedback } from "./JobResourceFeedback";

it("기존 작업에 자원 필드가 없어도 자원 상태를 추정하지 않는다", () => {
  const { container } = render(<JobResourceFeedback job={{}} />);
  expect(container).toBeEmptyDOMElement();
});

it("요청·배정·사용 메모리를 각각 표시하며 측정하지 못한 값을 0으로 바꾸지 않는다", () => {
  const data = jobResources();
  data.reservation.ram_bytes = null;
  data.observation = { state: "UNKNOWN", rss_bytes: null, peak_rss_bytes: null, observed_at: null };
  render(<JobResourceFeedback job={{ resources: data }} />);
  const section = screen.getByRole("region", { name: "작업 자원" });
  expect(within(section).getByText("요청 메모리 · small 등급").nextElementSibling).toHaveTextContent("2.0 GB");
  expect(within(section).getByText("배정 메모리").nextElementSibling).toHaveTextContent("미확인");
  expect(within(section).getByText("현재 사용 메모리").nextElementSibling).toHaveTextContent("측정값 없음");
  expect(within(section).queryByText("0 B")).not.toBeInTheDocument();
  expect(within(section).queryByText(/마지막 측정/)).not.toBeInTheDocument();
});

it("실제로 측정한 사용 메모리 0은 측정값 없음과 구별한다", () => {
  const data = jobResources(); data.observation.rss_bytes = 0;
  render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText("현재 사용 메모리").nextElementSibling).toHaveTextContent("0 B");
});

it("배정 전에는 서버가 보낸 0을 사용량처럼 보여 주지 않는다", () => {
  const data = jobResources();
  data.reservation = { ...data.reservation, state: "WAITING", ram_bytes: 0, gpu_slots: 0, gpu_device_alias: null, gpu_uuid: null, reserved_at: null };
  data.observation = { state: "UNKNOWN", rss_bytes: null, peak_rss_bytes: null, observed_at: null };
  data.queue = { reason: "WAITING_RAM", reason_since: "2026-11-09T00:00:00Z", checked_at: "2026-11-09T00:03:00Z" };
  render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText("배정 대기")).toBeInTheDocument();
  expect(screen.getByText("배정 메모리").nextElementSibling).toHaveTextContent("배정 전");
  expect(screen.getByText("GPU").nextElementSibling).toHaveTextContent("배정 전");
  expect(screen.getByText("최대 사용 메모리").nextElementSibling).toHaveTextContent("실행 전");
  expect(screen.queryByText("현재 사용 메모리")).not.toBeInTheDocument();
  expect(screen.getByText("이 사유로 3분째 대기 중")).toBeInTheDocument();
  expect(screen.queryByText("0 B")).not.toBeInTheDocument();
});

it("반환된 자원은 성공 표시 없이 반환 사실만 알린다", () => {
  const data = jobResources();
  data.reservation = { ...data.reservation, state: "RELEASED", ram_bytes: 0, gpu_slots: 0, released_at: "2026-11-09T00:10:00Z" };
  render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText("자원 반환됨")).toBeInTheDocument();
  expect(screen.getByText("배정 메모리").nextElementSibling).toHaveTextContent("반환됨");
  expect(screen.getByText("GPU").nextElementSibling).toHaveTextContent("GPU 1 · 반환됨");
  expect(screen.getByText("최대 사용 메모리").nextElementSibling).toHaveTextContent("1.5 GB");
  expect(screen.queryByText("현재 사용 메모리")).not.toBeInTheDocument();
});

it("관리자용 조치 안내와 측정 방식 설명은 관리자 화면에서만 보여 준다", () => {
  const data = jobResources(); data.reservation.state = "WAITING"; data.queue.reason = "WORKER_CONFIGURATION_MISMATCH";
  const { rerender } = render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText(/오래 계속되면 관리자에게 작업 ID를 알려 주세요/)).toBeInTheDocument();
  expect(screen.queryByText(/RSS/)).not.toBeInTheDocument();
  rerender(<JobResourceFeedback job={{ resources: data }} audience="admin" />);
  expect(screen.getByText(/자원 배정 정책을 조정하세요/)).toBeInTheDocument();
  expect(screen.getByText(/RSS를 주기적으로 측정/)).toBeInTheDocument();
});

it.each(Object.entries(resourceQueueReasons))("대기 사유 %s를 한국어로 표시한다", (reason, label) => {
  const data = jobResources(); data.queue.reason = reason; data.reservation.state = "WAITING";
  render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText(label)).toBeInTheDocument();
});

it("앞으로 추가된 대기 사유는 미확인으로 표시한다", () => {
  const data = jobResources(); data.queue.reason = "FUTURE_REASON"; data.reservation.state = "WAITING";
  render(<JobResourceFeedback job={{ resources: data }} />);
  expect(screen.getByText("대기 사유 미확인")).toBeInTheDocument();
});
