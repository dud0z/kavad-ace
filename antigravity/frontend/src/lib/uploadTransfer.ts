import { useSyncExternalStore } from "react";
import { ApiError, createUploadSession, finishUploadSession, getUploadSession, uploadSessionChunk } from "../api";
import type { UploadSession } from "../types";

/**
 * 파일 전송은 화면(탭·단계)과 수명이 다르다. 전송 루프를 컴포넌트 밖에 두어
 * 다른 화면으로 이동해도 계속 전송하고, 돌아오면 같은 진행 상태를 다시 구독한다.
 */
export type TransferOutcome =
  | { kind: "completed" }
  | { kind: "paused" }
  /** 요청 응답은 실패했지만 서버가 이미 다음 단계로 진행한 경우 */
  | { kind: "recovered" }
  | { kind: "failed"; error: unknown };

export interface UploadTransfer {
  runId: number;
  /** 일시 중지·실패 뒤 같은 브라우저 세션에서 다시 선택하지 않고 이어 보낼 수 있게 보관한다. */
  file: File;
  session: UploadSession | null;
  active: boolean;
  /** 화면이 확인하기 전의 종료 결과. 확인하면 null로 돌린다. */
  outcome: TransferOutcome | null;
  /** 최근 구간의 실측 전송 속도. 측정 구간이 부족하면 null이다. */
  bytesPerSecond: number | null;
}

interface Entry {
  snapshot: UploadTransfer;
  controller: AbortController;
  samples: [time: number, bytes: number][];
}

const RATE_WINDOW_MS = 15_000;
const transfers = new Map<number, Entry>();
const listeners = new Set<() => void>();
let guarding = false;

const warnBeforeUnload = (event: BeforeUnloadEvent) => {
  // 창을 닫으면 전송이 중단된다. 브라우저 기본 확인 창을 띄운다.
  event.preventDefault();
  event.returnValue = "";
};

function syncUnloadGuard() {
  const active = [...transfers.values()].some(entry => entry.snapshot.active);
  if (active === guarding) return;
  guarding = active;
  if (active) window.addEventListener("beforeunload", warnBeforeUnload);
  else window.removeEventListener("beforeunload", warnBeforeUnload);
}

function publish(entry: Entry, changes: Partial<UploadTransfer>) {
  entry.snapshot = { ...entry.snapshot, ...changes };
  syncUnloadGuard();
  listeners.forEach(listener => listener());
}

function measuredRate(entry: Entry, received: number): number | null {
  const now = performance.now();
  entry.samples.push([now, received]);
  while (entry.samples.length > 2 && entry.samples[0][0] < now - RATE_WINDOW_MS) entry.samples.shift();
  const [firstTime, firstBytes] = entry.samples[0];
  const elapsed = (now - firstTime) / 1000;
  // 1초 미만의 구간은 속도를 추정하지 않는다.
  return elapsed >= 1 && received > firstBytes ? (received - firstBytes) / elapsed : null;
}

const serverAdvanced = (session: UploadSession | null) =>
  session !== null && ["VALIDATING", "VALIDATED", "COMMITTING", "COMMITTED"].includes(session.status);

async function runTransfer(entry: Entry) {
  const { runId, file } = entry.snapshot;
  const signal = entry.controller.signal;
  let latest = entry.snapshot.session;
  const accept = (session: UploadSession) => {
    latest = session;
    publish(entry, { session, bytesPerSecond: measuredRate(entry, session.received_bytes) });
    return session;
  };
  let outcome: TransferOutcome;
  try {
    let current = accept(latest
      ? await getUploadSession(runId, latest.upload_id, signal)
      : await createUploadSession(runId, file, signal));
    let failures = 0;
    while (current.status === "RECEIVING" && current.received_bytes < file.size) {
      signal.throwIfAborted();
      if (current.original_name !== file.name || current.size_bytes !== file.size || current.chunk_bytes <= 0 || current.received_bytes < 0) {
        throw new Error("서버 업로드 정보가 선택한 파일과 일치하지 않습니다.");
      }
      const offset = current.received_bytes;
      // 전체 파일을 메모리에 읽지 않고 서버가 정한 크기만 전송한다.
      const chunk = file.slice(offset, Math.min(offset + current.chunk_bytes, file.size));
      try {
        const updated = await uploadSessionChunk(runId, current.upload_id, offset, chunk, signal);
        if (updated.received_bytes <= offset) throw new Error("서버 수신 위치가 진행되지 않았습니다.");
        failures = 0;
        current = accept(updated);
      } catch (err) {
        if (signal.aborted) throw err;
        if (err instanceof ApiError && err.status !== 409 && err.status < 500) throw err;
        // 응답이 유실되거나 위치가 충돌하면 저장된 수신 위치를 먼저 확인한다.
        const recovered = accept(await getUploadSession(runId, current.upload_id, signal));
        if (++failures > 2 && recovered.received_bytes <= offset) throw err;
        current = recovered;
      }
    }
    if (current.status === "RECEIVING" || current.status === "SEALED") accept(await finishUploadSession(runId, current.upload_id, signal));
    outcome = { kind: "completed" };
  } catch (err) {
    // 중단 직전 청크까지 서버가 받았을 수 있으므로 다음 재개의 기준을 갱신한다.
    if (latest) {
      try { accept(await getUploadSession(runId, latest.upload_id)); }
      catch { /* 기존 세션을 보존하고 재개 시 다시 조회한다. */ }
    }
    outcome = signal.aborted ? { kind: "paused" } : serverAdvanced(latest) ? { kind: "recovered" } : { kind: "failed", error: err };
  }
  // 초기화되었거나 새 전송으로 교체된 항목의 늦은 결과는 반영하지 않는다.
  if (transfers.get(runId) !== entry) return;
  entry.samples = [];
  publish(entry, { active: false, outcome, bytesPerSecond: null });
}

/** 전송을 시작하거나 서버가 확인한 위치부터 이어 보낸다. 같은 회차에서 이미 전송 중이면 무시한다. */
export function startUploadTransfer(runId: number, file: File, resume: UploadSession | null = null): void {
  if (transfers.get(runId)?.snapshot.active) return;
  const entry: Entry = {
    controller: new AbortController(), samples: [],
    snapshot: { runId, file, session: resume, active: true, outcome: null, bytesPerSecond: null },
  };
  transfers.set(runId, entry);
  publish(entry, {});
  void runTransfer(entry);
}

export function pauseUploadTransfer(runId: number): void {
  const entry = transfers.get(runId);
  if (entry?.snapshot.active) entry.controller.abort();
}

export function getUploadTransfer(runId: number): UploadTransfer | undefined {
  return transfers.get(runId)?.snapshot;
}

/** 화면이 종료 결과를 안내한 뒤 호출한다. 이어 보낼 수 있는 파일은 계속 보관한다. */
export function acknowledgeUploadTransfer(runId: number): void {
  const entry = transfers.get(runId);
  if (!entry || entry.snapshot.active || !entry.snapshot.outcome) return;
  const resumable = entry.snapshot.outcome.kind === "paused" || entry.snapshot.outcome.kind === "failed";
  if (resumable) publish(entry, { outcome: null });
  else forgetUploadTransfer(runId);
}

/** 업로드를 폐기했거나 다른 업로드로 바꿀 때 보관한 파일 참조를 버린다. */
export function forgetUploadTransfer(runId: number): void {
  const entry = transfers.get(runId);
  if (!entry || entry.snapshot.active) return;
  transfers.delete(runId);
  listeners.forEach(listener => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useUploadTransfer(runId: number): UploadTransfer | undefined {
  return useSyncExternalStore(subscribe, () => transfers.get(runId)?.snapshot, () => undefined);
}

/**
 * 전송 상태가 바뀔 때마다 알린다. 구독하는 시점의 상태(화면을 떠나 있는 동안 끝난 전송 포함)는
 * 구독 직후 한 번 전달하므로, 화면은 떠났다 돌아와도 같은 안내를 받을 수 있다.
 */
export function watchUploadTransfer(runId: number, onChange: (transfer: UploadTransfer) => void): () => void {
  let previous: UploadTransfer | undefined;
  let watching = true;
  const notify = () => {
    const current = transfers.get(runId)?.snapshot;
    if (!watching || !current || current === previous) return;
    previous = current;
    onChange(current);
  };
  listeners.add(notify);
  queueMicrotask(notify);
  return () => { watching = false; listeners.delete(notify); };
}

/** 테스트 사이에 전역 전송 상태가 남지 않게 한다. */
export function resetUploadTransfers(): void {
  transfers.forEach(entry => entry.controller.abort());
  transfers.clear();
  syncUnloadGuard();
  listeners.forEach(listener => listener());
}
