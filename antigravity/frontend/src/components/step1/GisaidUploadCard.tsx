import { useCallback, useEffect, useRef, useState } from "react";
import { Check, CheckCircle2, ShieldAlert, Trash2, Upload, XCircle } from "lucide-react";
import { ApiError, cancelJob, commitUploadSession, discardUpload, finishUploadSession, getUploadSession, listUploadSessions } from "../../api";
import { useRunWorkspace } from "../../context/runWorkspaceContext";
import { useToast } from "../../context/toastContext";
import { useNow } from "../../hooks/useNow";
import { usePolling } from "../../hooks/usePolling";
import { errorText, formatBytes, formatDuration, formatKoreanTime, secondsBetween } from "../../lib/format";
import { jobWaitReason, resourceReason, waitGuidance, waitSeconds } from "../../lib/jobResources";
import { isActiveJobStatus } from "../../lib/jobStatus";
import { tbl } from "../../lib/styles";
import { acknowledgeUploadTransfer, forgetUploadTransfer, getUploadTransfer, pauseUploadTransfer, startUploadTransfer, useUploadTransfer, watchUploadTransfer } from "../../lib/uploadTransfer";
import type { UploadSession, UploadSessionStatus } from "../../types";
import { Alert, Badge, Button, Card, ExpandControl, FileInput, HelpTooltip, ProgressBar } from "../ui";
import { DataBadge } from "../DataBadge";

const ACCEPT = ".fasta,.fa,.faa,.fas,.tsv,.csv,.txt";
const STATUS_LABEL: Record<UploadSessionStatus, string> = {
  RECEIVING: "전송 미완료", SEALED: "전송 완료", VALIDATING: "검증 중", VALIDATED: "검증 완료",
  COMMITTING: "적재 중", COMMITTED: "적재 완료", FAILED: "실패", DISCARDED: "폐기됨", EXPIRED: "만료됨",
};
const JOB_LABEL = { QUEUED: "대기 중", RUNNING: "실행 중", CANCEL_REQUESTED: "취소 요청 처리 중", SUCCEEDED: "완료", FAILED: "실패", CANCELLED: "취소됨" };
const CLOSED: UploadSessionStatus[] = ["COMMITTED", "DISCARDED", "EXPIRED"];
const STAGES = ["전송", "검증", "결과 확인", "적재"];
// 현재 진행 중인 단계의 위치. 적재를 마치면 모든 단계가 끝난 것으로 표시한다.
const STAGE_INDEX: Partial<Record<UploadSessionStatus, number>> = {
  RECEIVING: 0, SEALED: 0, VALIDATING: 1, FAILED: 1, VALIDATED: 2, COMMITTING: 3, COMMITTED: 4,
};

function sessionBusy(session: UploadSession | null) {
  return session?.status === "VALIDATING" || session?.status === "COMMITTING" || isActiveJobStatus(session?.job?.status);
}

function StageList({ status }: { status: UploadSessionStatus }) {
  const current = STAGE_INDEX[status];
  if (current === undefined) return null;
  return <ol aria-label="업로드 진행 단계" className="flex flex-wrap items-center gap-y-1 text-body-xs">
    {STAGES.map((stage, index) => {
      const done = index < current;
      const active = index === current;
      return <li key={stage} aria-current={active ? "step" : undefined}
        className={`flex items-center gap-1 ${active ? "font-bold text-fg-primary" : done ? "text-fg" : "text-fg-muted"}`}>
        {index > 0 && <span aria-hidden className="mx-1.5 text-fg-muted">›</span>}
        {done ? <Check aria-hidden className="size-3.5 text-success-50" /> : <span aria-hidden className="tabular-nums">{index + 1}</span>}
        {stage}{done && <span className="sr-only"> 완료</span>}
      </li>;
    })}
  </ol>;
}

export function GisaidUploadCard() {
  const { run, jobs, refresh } = useRunWorkspace();
  const toast = useToast();
  const live = useUploadTransfer(run.id);
  const [session, setSession] = useState<UploadSession | null>(null);
  const [sessions, setSessions] = useState<UploadSession[]>([]);
  const [restoring, setRestoring] = useState(true);
  const [requestBusy, setRequestBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [transferError, setTransferError] = useState<{ text: string; storage: boolean } | null>(null);
  const [showWarnings, setShowWarnings] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const operation = useRef(false);
  const generation = useRef(0);
  const currentSession = useRef<UploadSession | null>(null);
  const notified = useRef(new Set<number>());
  const report = session?.report ?? null;
  const uploading = Boolean(live?.active);
  const serverBusy = sessionBusy(session);
  const busy = requestBusy || serverBusy || restoring || uploading;
  const paused = session?.status === "RECEIVING" && !uploading;
  // 같은 브라우저 세션에서 보내던 파일은 다시 선택하지 않아도 이어 보낼 수 있다.
  const retainedFile = live && !live.active && session !== null && live.session?.upload_id === session.upload_id ? live.file : null;
  const resumeFile = selectedFile ?? (paused ? retainedFile : null);
  const matchingFile = resumeFile !== null && session !== null && resumeFile.name === session.original_name && resumeFile.size === session.size_bytes;
  const serverJob = session?.job ? jobs.find(job => job.id === session.job?.job_id) : undefined;
  const now = useNow(5000, serverBusy);

  const acceptSession = useCallback((next: UploadSession) => {
    setSession(next);
    currentSession.current = next;
    setSessions(previous => [next, ...previous.filter(item => item.upload_id !== next.upload_id)]);
  }, []);

  useEffect(() => {
    const restoreController = new AbortController();
    const epoch = ++generation.current;
    operation.current = false;
    void (async () => {
      await Promise.resolve();
      if (generation.current !== epoch || restoreController.signal.aborted) return;
      // 다른 화면에 있는 동안에도 계속된 전송은 조회 결과를 기다리지 않고 바로 보여 준다.
      const ongoing = getUploadTransfer(run.id)?.session ?? null;
      setRequestBusy(false); setSelectedFile(null); setSession(ongoing); setSessions(ongoing ? [ongoing] : []);
      currentSession.current = ongoing;
      setMessage(null); setLoadError(null); setTransferError(null); setRestoring(true);
      try {
        const loaded = await listUploadSessions(run.id, restoreController.signal);
        if (generation.current !== epoch || restoreController.signal.aborted) return;
        const items = Array.isArray(loaded) ? loaded : [];
        items.filter(item => item.status === "COMMITTED").forEach(item => notified.current.add(item.upload_id));
        const transfer = getUploadTransfer(run.id);
        // 전송 중에는 방금 받은 위치가, 멈춘 뒤에는 서버 목록이 더 최신이다.
        const kept = transfer?.session
          ? transfer.active ? transfer.session : items.find(item => item.upload_id === transfer.session?.upload_id) ?? transfer.session
          : null;
        setSessions(kept ? [kept, ...items.filter(item => item.upload_id !== kept.upload_id)] : items);
        const restored = kept ?? items.find(item => !CLOSED.includes(item.status)) ?? null;
        setSession(restored);
        currentSession.current = restored;
      } catch (err) {
        if (generation.current === epoch && !restoreController.signal.aborted) setLoadError(`저장된 업로드 조회 실패: ${errorText(err)}`);
      } finally {
        if (generation.current === epoch && !restoreController.signal.aborted) setRestoring(false);
      }
    })();
    // 화면을 떠나도 전송은 중단하지 않는다. 조회 요청만 취소한다.
    return () => { generation.current = epoch + 1; restoreController.abort(); };
  }, [run.id]);

  // 전송 루프가 확인한 서버 수신 위치를 화면에 반영하고, 전송이 끝난 이유를 한 번만 안내한다.
  // 화면을 떠나 있는 동안 끝난 전송도 돌아왔을 때 같은 안내를 받는다.
  useEffect(() => watchUploadTransfer(run.id, transfer => {
    if (transfer.session) acceptSession(transfer.session);
    const outcome = transfer.outcome;
    if (!outcome) return;
    if (outcome.kind === "completed") setSelectedFile(null);
    else if (outcome.kind === "paused") setMessage("전송을 일시 중지했습니다. ‘업로드 계속’을 누르면 서버가 받은 위치부터 이어서 전송합니다.");
    else if (outcome.kind === "recovered") setMessage("서버의 최신 업로드 상태를 복구했습니다.");
    else {
      setTransferError({ text: errorText(outcome.error), storage: outcome.error instanceof ApiError && outcome.error.status === 507 });
      toast.error("업로드 전송·검증 실패", errorText(outcome.error));
    }
    acknowledgeUploadTransfer(run.id);
  }), [run.id, acceptSession, toast]);

  useEffect(() => {
    if (session?.status !== "COMMITTED" || notified.current.has(session.upload_id)) return;
    notified.current.add(session.upload_id);
    toast.success("GISAID 서열 적재 완료 (내보내기 제한)", "서버에서 적재 완료 상태를 확인했습니다.");
    void refresh().catch(err => toast.error("적재 결과 새로고침 실패", errorText(err)));
  }, [session, refresh, toast]);

  usePolling(async () => {
    if (!session || operation.current || uploading) return;
    const epoch = generation.current;
    try {
      const updated = await getUploadSession(run.id, session.upload_id);
      if (generation.current === epoch && currentSession.current?.upload_id === updated.upload_id) {
        acceptSession(updated);
        setLoadError(null);
      }
    } catch (err) {
      if (generation.current === epoch) setLoadError(`업로드 상태 조회 실패: ${errorText(err)}`);
    }
  }, 2000, serverBusy, { immediate: false });

  const startTransfer = (resume = false) => {
    const file = resume ? resumeFile : selectedFile;
    if (!file || operation.current || busy || (resume && !matchingFile)) return;
    setMessage(null); setLoadError(null); setTransferError(null);
    startUploadTransfer(run.id, file, resume ? session : null);
  };

  const submit = async (kind: "commit" | "finish" | "cancel") => {
    if (!session || operation.current || requestBusy || uploading || (kind !== "cancel" && serverBusy)) return;
    if (kind === "commit" && session.status !== "VALIDATED") return;
    const epoch = generation.current;
    operation.current = true; setRequestBusy(true); setMessage(null);
    try {
      let updated: UploadSession;
      if (kind === "cancel" && session.job) {
        await cancelJob(session.job.job_id);
        updated = await getUploadSession(run.id, session.upload_id);
      } else updated = await (kind === "commit" ? commitUploadSession : finishUploadSession)(run.id, session.upload_id);
      if (generation.current === epoch) acceptSession(updated);
    } catch (err) {
      if (generation.current !== epoch) return;
      try {
        const updated = await getUploadSession(run.id, session.upload_id);
        if (generation.current !== epoch) return;
        acceptSession(updated);
        if (sessionBusy(updated) || updated.status === "COMMITTED" || (kind === "finish" && updated.status === "VALIDATED")) return;
      } catch { /* 요청 결과를 확인할 수 없으면 재시도 전에 상태를 확인하도록 알린다. */ }
      if (generation.current === epoch) toast.error("업로드 작업 요청 실패", errorText(err));
    } finally {
      if (generation.current === epoch) { operation.current = false; setRequestBusy(false); }
    }
  };

  const discard = async () => {
    if (!session || operation.current || busy) return;
    const epoch = generation.current;
    operation.current = true; setRequestBusy(true);
    try {
      await discardUpload(session.upload_id);
      if (getUploadTransfer(run.id)?.session?.upload_id === session.upload_id) forgetUploadTransfer(run.id);
      if (generation.current !== epoch) return;
      setSessions(previous => previous.filter(item => item.upload_id !== session.upload_id));
      setSession(null); currentSession.current = null; setSelectedFile(null); setMessage(null); setTransferError(null);
    } catch (err) {
      if (generation.current === epoch) toast.error("업로드 폐기 실패", errorText(err));
    } finally {
      if (generation.current === epoch) { operation.current = false; setRequestBusy(false); }
    }
  };

  const startAnotherUpload = () => {
    if (operation.current || busy) return;
    setSession(null); currentSession.current = null; setSelectedFile(null);
    setShowWarnings(false); setMessage(null); setLoadError(null); setTransferError(null);
  };

  const transferPhase = session?.status === "RECEIVING" || session?.status === "SEALED";
  const percent = session ? Math.floor(Math.min(session.received_bytes, session.size_bytes) / Math.max(session.size_bytes, 1) * 100) : 0;
  const rate = uploading ? live?.bytesPerSecond ?? null : null;
  const remaining = session && rate ? (session.size_bytes - session.received_bytes) / rate : null;
  const phase = session?.status === "COMMITTING" ? "적재" : "검증";
  const jobStatus = session?.job?.status;
  const jobText = `${phase} 작업 ${jobStatus ? JOB_LABEL[jobStatus] : "상태 확인 중"}`;
  const waitReason = serverJob ? jobWaitReason(serverJob) : null;
  const waited = serverJob ? waitSeconds(serverJob) : null;
  const elapsed = jobStatus === "RUNNING" ? secondsBetween(serverJob?.started_at, now) : null;
  // 끝나지 않은 업로드는 폐기하거나 만료될 때까지 임시 저장 공간을 차지한다.
  const unfinished = sessions.filter(item => !CLOSED.includes(item.status));
  const unfinishedBytes = unfinished.reduce((total, item) => total + item.size_bytes, 0);
  const holdsSpace = session !== null && !CLOSED.includes(session.status);
  const resumeReady = paused && matchingFile;

  return (
    <Card className="flex flex-col gap-2 p-3 md:p-3 lg:max-h-full lg:overflow-auto" labelledBy="gisaid-title"
      expandTitle={report ? "업로드 검증 미리보기 표" : undefined}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-label-xs font-bold text-warning-60 uppercase tracking-wide flex items-center gap-1.5">
          <Upload aria-hidden className="size-4" /> GISAID
        </span>
        <div className="flex items-center gap-2">
          <DataBadge kind="restricted" className="shrink-0" />
          <ExpandControl />
        </div>
      </div>
      <div>
        <h2 id="gisaid-title" className="flex items-center gap-1 text-heading-xs font-bold text-fg-bolder">
          GISAID 파일 업로드 · 검증
          <HelpTooltip label="GISAID 파일 업로드" content="단백질(아미노산) 서열 FASTA(EpiFlu 표준 헤더 3~6필드 지원) 또는 sequence 열이 있는 CSV/TSV를 선택합니다. 핵산(DNA/RNA) 서열은 검증 단계에서 걸러지며, 통과 행만 적재합니다. 내보내기 제한 자료와 그 파생 산출물은 다운로드·내보내기가 차단됩니다." />
        </h2>
        <p id="gisaid-desc" className="mt-2 text-body-xs text-fg-subtle">
          단백질(아미노산) FASTA·CSV·TSV·TXT 파일을 서버로 전송해 검증하고, 결과를 확인한 뒤 적재합니다. 전송 중에 다른 화면으로 이동해도 계속되며, 중단되면 서버가 받은 위치부터 이어서 보낼 수 있습니다.
          <span className="block mt-1">파일 크기 상한은 없습니다. 서버의 임시 저장 공간이 부족하면 전송을 시작하기 전에 알려 드립니다.</span>
        </p>
      </div>

      {loadError && <p role="alert" className="text-body-xs text-fg-danger">{loadError}</p>}
      {restoring && <p role="status" className="text-body-xs text-fg-subtle">저장된 업로드를 확인하고 있습니다.</p>}
      {sessions.length > 0 && <label className="space-y-1 text-body-xs text-fg">
        저장된 업로드
        <select aria-label="저장된 업로드" value={session?.upload_id ?? ""} disabled={busy}
          className="block w-full rounded-md border border-line-dark bg-surface px-3 py-2"
          onChange={event => {
            const selected = sessions.find(item => item.upload_id === Number(event.target.value));
            if (!selected) return;
            setMessage(null); setSelectedFile(null); setShowWarnings(false); setTransferError(null);
            // 저장된 항목을 선택할 때도 서버의 최신 상태를 다시 확인한다.
            const epoch = generation.current;
            operation.current = true; setRequestBusy(true);
            void getUploadSession(run.id, selected.upload_id).then(updated => {
              if (generation.current === epoch) acceptSession(updated);
            }).catch(err => {
              if (generation.current === epoch) toast.error("업로드 상태 조회 실패", errorText(err));
            }).finally(() => {
              if (generation.current === epoch) { operation.current = false; setRequestBusy(false); }
            });
          }}>
          {!session && <option value="">업로드 선택</option>}
          {sessions.map(item => <option key={item.upload_id} value={item.upload_id}>{item.original_name} · {STATUS_LABEL[item.status]} · #{item.upload_id}</option>)}
        </select>
      </label>}
      {session && <div className="rounded-lg border border-line bg-surface p-3 space-y-2">
        <p className="break-all text-label-sm font-bold text-fg-bolder">{session.original_name} · {uploading ? "전송 중" : STATUS_LABEL[session.status]}</p>
        <StageList status={session.status} />
        {transferPhase && <>
          <ProgressBar label="파일 전송 진행률" value={Math.min(session.received_bytes, session.size_bytes)} max={Math.max(session.size_bytes, 1)}
            valueText={`${percent}% · ${formatBytes(session.received_bytes)} / ${formatBytes(session.size_bytes)}`} />
          <p className="text-body-xs font-mono text-fg-subtle">
            서버 수신 {formatBytes(session.received_bytes)} / {formatBytes(session.size_bytes)} · {percent}%
            {rate !== null && ` · ${formatBytes(rate)}/s`}{remaining !== null && ` · 약 ${formatDuration(remaining)} 남음`}
          </p>
        </>}
        {paused && <>
          <p className="text-body-xs text-fg">{matchingFile
            ? "‘업로드 계속’을 누르면 서버가 받은 위치부터 이어서 전송합니다."
            : "이어서 전송하려면 아래에서 같은 파일(이름·크기 동일)을 다시 선택하세요."}</p>
          <p className="text-body-xs text-fg-subtle">보관 기한 {formatKoreanTime(session.expires_at)} · 기한이 지나면 받은 부분을 삭제합니다.</p>
        </>}
        {serverBusy && <>
          <ProgressBar label={`${phase} 작업 진행`} valueText={jobText} />
          <p role="status" className="text-body-xs text-fg-primary">
            {jobText}
            {jobStatus === "QUEUED" && waitReason && ` · ${resourceReason(waitReason)}`}
            {jobStatus === "QUEUED" && waited !== null && waited >= 1 && ` · 대기 ${formatDuration(waited)}`}
            {elapsed !== null && ` · ${formatDuration(elapsed)} 경과`}
          </p>
          <p className="text-body-xs text-fg-subtle">{jobStatus === "QUEUED"
            ? serverJob ? waitGuidance(waitReason) : "앞선 작업이 끝나면 자동으로 시작합니다. 대기 중에는 취소할 수 있습니다."
            : "파일이 크면 시간이 걸립니다. 다른 화면으로 이동해도 서버에서 계속 진행합니다."}</p>
        </>}
        {(session.error || session.job?.error_message) && <p role="alert" className="text-body-xs text-fg-danger">{session.error || session.job?.error_message}</p>}
        <div className="flex flex-wrap gap-2">
          {session.status === "COMMITTED" && <Button disabled={busy} onClick={startAnotherUpload} icon={<Upload />}>다른 파일 업로드</Button>}
          {uploading && <Button variant="tertiary" onClick={() => { setMessage("전송을 일시 중지하고 서버 수신 위치를 확인합니다."); pauseUploadTransfer(run.id); }}>전송 일시 중지</Button>}
          {paused && <Button disabled={busy || !matchingFile} onClick={() => startTransfer(true)} icon={<Upload />}>업로드 계속</Button>}
          {session.status === "SEALED" && !serverBusy && <Button disabled={busy} onClick={() => void submit("finish")}>검증 시작</Button>}
          {serverBusy && session.job && <Button variant="tertiary" disabled={requestBusy || session.job.status === "CANCEL_REQUESTED"} onClick={() => void submit("cancel")}>작업 취소 요청</Button>}
          {!report && !CLOSED.includes(session.status) && <Button variant="tertiary" disabled={busy} onClick={() => void discard()} icon={<Trash2 />}>업로드 폐기</Button>}
        </div>
      </div>}
      {message && <p role="status" className="text-body-xs text-fg-subtle">{message}</p>}
      {transferError && <Alert tone="danger" live="assertive" compact
        title={transferError.storage ? "임시 저장 공간이 부족해 전송을 시작하지 못했습니다" : "전송을 완료하지 못했습니다"}>
        {transferError.text}
        <span className="mt-1 block">{transferError.storage
          ? unfinished.length
            ? `이 분석 회차에 끝나지 않은 업로드 ${unfinished.length}건(${formatBytes(unfinishedBytes)})이 공간을 차지하고 있습니다. ‘저장된 업로드’에서 필요 없는 항목을 골라 폐기한 뒤 다시 시도하세요.`
            : "다른 전송이 끝나거나 보관 기한이 지나면 공간이 확보됩니다. 급하면 관리자에게 저장 용량을 문의하세요."
          : paused ? "서버가 받은 부분은 보존됩니다. ‘업로드 계속’으로 이어서 전송하세요." : "연결 상태를 확인한 뒤 다시 시도하세요."}</span>
      </Alert>}

      {!report && !serverBusy && <div className="space-y-3">
        <FileInput aria-label="서열 파일 선택" accept={ACCEPT} disabled={busy} aria-describedby="gisaid-desc"
          file={selectedFile} onFileChange={file => { setSelectedFile(file); setTransferError(null); }} />
        {selectedFile && <div className="space-y-2">
          <p role="status" className="break-all text-body-sm text-fg">선택한 파일: {selectedFile.name} · {formatBytes(selectedFile.size)}</p>
          {paused && !matchingFile && <p role="alert" className="text-body-xs text-fg-danger">미완료 업로드와 파일명 또는 크기가 다릅니다. 이어서 전송하려면 같은 파일을 선택하세요.</p>}
          {resumeReady && <p className="text-body-xs text-fg-subtle">파일명과 크기만 비교합니다. 이전에 전송하던 것과 같은 파일인지 확인한 뒤 ‘업로드 계속’을 누르세요.</p>}
          {!paused && <p className="text-body-xs text-fg-subtle">버튼을 누르면 전송을 시작합니다. 파일 선택만으로는 전송하지 않습니다.</p>}
          {holdsSpace && !resumeReady && <p className="text-body-xs text-fg-subtle">새 업로드를 시작해도 위의 미완료 업로드는 폐기하기 전까지 임시 저장 공간을 차지합니다.</p>}
          <div className="flex flex-wrap gap-2">
            {!resumeReady && <Button variant={session ? "tertiary" : "primary"} busy={uploading} disabled={busy} onClick={() => startTransfer()} icon={<Upload />}>{session ? "새 업로드 시작" : "업로드 시작"}</Button>}
            <Button variant="tertiary" disabled={busy} onClick={() => setSelectedFile(null)}>선택 취소</Button>
          </div>
        </div>}
      </div>}
      {report && (
        <div className="rounded-lg bg-warning-5 border border-warning-20 p-3 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-label-sm font-bold text-fg-bolder break-all">
              <ShieldAlert aria-hidden className="size-5 text-warning-50 shrink-0" /> {report.original_name}
            </span>
            <span className="text-body-xs font-mono text-fg">
              유효 {report.valid_rows} / 전체 {report.total_rows} · {formatBytes(report.size_bytes)}
            </span>
          </div>
          <p className="text-body-xs font-mono text-fg-subtle">SHA-256 {report.sha256.slice(0, 24)}…</p>
          <div className={`${tbl.wrap} max-h-52`} tabIndex={0} role="region" aria-label="업로드 검증 미리보기">
            <table className={`${tbl.table} text-body-xs`}>
              <caption className="sr-only">업로드 파일 행별 검증 결과</caption>
              <thead className={`${tbl.thead} sticky top-0`}>
                <tr>
                  <th scope="col" className={tbl.th}>행</th>
                  <th scope="col" className={tbl.th}>ID</th>
                  <th scope="col" className={tbl.th}>숙주 → 정규화</th>
                  <th scope="col" className={`${tbl.th} text-right`}>길이</th>
                  <th scope="col" className={tbl.th}>검증</th>
                </tr>
              </thead>
              <tbody>
                {report.preview_items.map((r) => (
                  <tr key={r.row} className={`${tbl.tr} ${r.valid ? "" : "bg-danger-5"}`}>
                    <td className={`${tbl.td} py-1.5 font-mono`}>{r.row}</td>
                    <td className={`${tbl.td} py-1.5 font-mono truncate max-w-[120px]`} title={r.accession}>{r.accession}</td>
                    <td className={`${tbl.td} py-1.5`}>{r.host_raw || "—"} → {r.host_normalized}</td>
                    <td className={`${tbl.td} py-1.5 text-right font-mono`}>{r.length}</td>
                    <td className={`${tbl.td} py-1.5`}>
                      {r.valid
                        ? (r.issues.length ? <Badge tone="warning">경고</Badge> : <Badge tone="success">통과</Badge>)
                        : <span className="inline-flex items-start gap-1 text-fg-danger font-medium"><XCircle aria-hidden className="size-4 shrink-0 mt-px" /><span className="sr-only">실패: </span>{r.issues.join("; ")}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {report.warnings.length > 0 && (
            <Button variant="text" size="xs" onClick={() => setShowWarnings((v) => !v)} aria-expanded={showWarnings} aria-controls="gisaid-warnings"
              className="-ml-2.5 text-fg-warning">
              경고 {report.warnings.length}건 {showWarnings ? "숨기기" : "보기"}
            </Button>
          )}
          {showWarnings && (
            <ul id="gisaid-warnings" className="text-body-xs text-fg-subtle max-h-28 overflow-auto list-disc pl-5 focus-inset" tabIndex={0} aria-label="경고 목록">
              {report.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => void submit("commit")} busy={requestBusy && session?.status === "VALIDATED"} disabled={busy || session?.status !== "VALIDATED" || report.validation_status !== "VALIDATED"}
              icon={<CheckCircle2 />}>
              검증 통과 {report.valid_rows}건 적재
            </Button>
            <Button variant="tertiary" disabled={busy || CLOSED.includes(session?.status ?? "EXPIRED")} onClick={() => void discard()} icon={<Trash2 />}>업로드 폐기</Button>
          </div>
        </div>
      )}
    </Card>
  );
}
