import { useState, type FormEvent } from "react";
import { RefreshCw } from "lucide-react";
import { ApiError } from "../api";
import { getAdminResources, setResourceDevice, setResourcePause, updateResourcePolicy, type AdminResources, type ResourcePolicyUpdate } from "../adminApi";
import { useLoader } from "../hooks/useLoader";
import { errorText, formatBytes, formatKoreanTime } from "../lib/format";
import { observedBytes, resourceReason } from "../lib/jobResources";
import { inputClass, tbl } from "../lib/styles";
import { Alert, Badge, Button } from "./ui";
import { UsageMeter } from "./UsageMeter";
import { LoadFeedback } from "./LoadFeedback";
import { AdminStoragePanel } from "./AdminStoragePanel";

type Pool = AdminResources["pool"];
const gib = 1024 ** 3;
/** 화면의 용량 표기(formatBytes)와 같은 1024 기반 GB로 입력값을 주고받는다. */
const toGb = (bytes: number) => Math.round(bytes / gib * 100) / 100;

function observationName(state: string) {
  return state === "KNOWN" || state === "READY" || state === "HEALTHY" ? "관측 확인" : state === "UNSUPPORTED" ? "지원되지 않음" : "미확인";
}

/** 지금 새 작업이 바로 시작될 수 있는지, 아니라면 무엇이 막고 있는지 한 문장으로 알린다. */
function limitingFactor(pool: Pool): { tone: "info" | "success" | "warning"; title: string; text: string } {
  const smallest = pool.grades.reduce<number | null>((low, grade) => low === null || grade.ram_bytes < low ? grade.ram_bytes : low, null);
  const freeRam = Math.max(0, pool.ram_capacity_bytes - pool.ram_reserved_bytes);
  if (pool.paused) return { tone: "warning", title: "새 작업 배정을 일시 중지한 상태입니다", text: "대기 중이거나 새로 등록되는 작업은 시작하지 않습니다. 실행 중인 작업은 계속됩니다." };
  if (pool.worker.reason === "WORKER_CONFIGURATION_MISMATCH") return { tone: "warning", title: resourceReason(pool.worker.reason), text: "배정 용량이 워커 컨테이너의 메모리 상한(운영 여유분 제외)이나 동시 실행 수보다 큽니다. 아래 정책을 허용 범위 안으로 낮춰야 새 작업을 배정합니다." };
  if (pool.worker.reason) return { tone: "warning", title: resourceReason(pool.worker.reason), text: "워커의 최근 상태 보고를 확인할 수 없어 새 작업을 배정하지 않습니다. 위 구성 요소 상태에서 워커 응답을 확인하세요." };
  if (pool.slots_reserved >= pool.slot_capacity) return { tone: "info", title: "실행 슬롯이 모두 사용 중입니다", text: "새 작업은 실행 중인 작업이 끝날 때까지 대기합니다." };
  if (smallest !== null && freeRam < smallest) return { tone: "info", title: "남은 메모리로는 새 작업을 시작할 수 없습니다", text: `남은 배정 용량 ${formatBytes(freeRam)}이 가장 작은 등급(${formatBytes(smallest)})보다 작습니다. 실행 중인 작업이 끝나면 대기 작업을 시작합니다.` };
  return { tone: "success", title: "새 작업을 바로 배정할 수 있습니다", text: `남은 메모리 ${formatBytes(freeRam)} · 남은 실행 슬롯 ${pool.slot_capacity - pool.slots_reserved}개` };
}

function CapacityForm({ pool, busy, onSubmit }: { pool: Pool; busy: boolean; onSubmit: (payload: ResourcePolicyUpdate) => void }) {
  const [ram, setRam] = useState(String(toGb(pool.ram_capacity_bytes)));
  const [slots, setSlots] = useState(String(pool.slot_capacity));
  const [defaultGradeName, setDefaultGradeName] = useState(pool.default_grade);
  const [gradeInputs, setGradeInputs] = useState<Record<string, string>>(() =>
    Object.fromEntries(pool.grades.map(grade => [grade.name, String(toGb(grade.ram_bytes))])),
  );
  const { worker } = pool;
  const observed = worker.state === "KNOWN" && worker.memory_limit_bytes != null && worker.concurrency != null;
  const minGradeBytes = 16 * 1024 ** 2;
  const parsedGrades: Record<string, number> = {};
  const gradeErrors: Record<string, string | null> = {};
  for (const grade of pool.grades) {
    const raw = (gradeInputs[grade.name] ?? "").trim();
    const val = Math.round(Number(raw) * gib);
    parsedGrades[grade.name] = val;
    gradeErrors[grade.name] = raw === "" || !Number.isSafeInteger(val) || val < minGradeBytes
      ? `${grade.name} 등급 용량을 ${formatBytes(minGradeBytes)} 이상의 숫자로 입력하세요.`
      : null;
  }
  const hasGradeError = Object.values(gradeErrors).some(Boolean);
  const defaultGrade = parsedGrades[defaultGradeName] ?? 0;
  // 서버가 저장을 거부하는 조건과 같은 범위를 입력 전에 보여 준다. 최종 판단은 서버가 한다.
  const minRam = Math.max(pool.ram_reserved_bytes, defaultGrade);
  const maxRam = observed && worker.headroom_bytes != null ? worker.memory_limit_bytes! - worker.headroom_bytes : null;
  const minSlots = Math.max(1, pool.slots_reserved);
  const maxSlots = observed ? worker.concurrency! : null;
  const bytes = Math.round(Number(ram) * gib);
  const slotCount = Number(slots);
  const ramError = ram.trim() === "" || !Number.isSafeInteger(bytes) || bytes <= 0 ? "메모리 용량을 숫자로 입력하세요."
    : bytes < minRam ? `${formatBytes(minRam)}보다 작게 저장할 수 없습니다. 현재 사용 중인 양과 기본 등급(${defaultGradeName})을 수용해야 합니다.`
    : maxRam !== null && bytes > maxRam ? `${formatBytes(maxRam)}보다 크게 저장할 수 없습니다. 워커 컨테이너 상한에서 운영 여유분을 뺀 값입니다.` : null;
  const slotError = slots.trim() === "" || !Number.isSafeInteger(slotCount) || slotCount <= 0 ? "실행 슬롯 수를 1 이상의 정수로 입력하세요."
    : slotCount < minSlots ? `현재 사용 중인 ${minSlots}개보다 작게 저장할 수 없습니다.`
    : maxSlots !== null && slotCount > maxSlots ? `워커 동시 실행 수 ${maxSlots}개보다 크게 저장할 수 없습니다.` : null;
  const valid = observed && !ramError && !slotError && !hasGradeError;
  const gradesChanged = pool.grades.some(grade => parsedGrades[grade.name] !== grade.ram_bytes);
  const defaultChanged = defaultGradeName !== pool.default_grade;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    onSubmit({
      expected_version: pool.policy_version,
      ram_capacity_bytes: bytes,
      slot_capacity: slotCount,
      ...(gradesChanged ? { grades_json: parsedGrades } : {}),
      ...(defaultChanged ? { default_grade: defaultGradeName } : {}),
    });
  };
  return <form aria-label="자원 배정 정책" className="space-y-3 rounded-lg bg-surface-subtle p-3" onSubmit={submit}>
    <div className="grid items-start gap-3 sm:grid-cols-3">
      <div className="text-body-xs">
        <label className="block font-medium">메모리 배정 용량 (GB)<input type="number" min={toGb(minRam)} max={maxRam === null ? undefined : toGb(maxRam)} step="any" required disabled={busy}
          aria-invalid={Boolean(ramError) || undefined} aria-describedby="capacity-ram-range" className={`${inputClass} mt-1 w-full`} value={ram} onChange={event => setRam(event.target.value)} /></label>
        <p id="capacity-ram-range" className={`mt-1 ${ramError ? "text-fg-danger" : "text-fg-subtle"}`}>
          {ramError ?? `저장 가능 범위 ${formatBytes(minRam)} ~ ${maxRam === null ? "미확인" : formatBytes(maxRam)}`}</p>
      </div>
      <div className="text-body-xs">
        <label className="block font-medium">실행 슬롯 수<input type="number" min={minSlots} max={maxSlots ?? undefined} step="1" required disabled={busy}
          aria-invalid={Boolean(slotError) || undefined} aria-describedby="capacity-slot-range" className={`${inputClass} mt-1 w-full`} value={slots} onChange={event => setSlots(event.target.value)} /></label>
        <p id="capacity-slot-range" className={`mt-1 ${slotError ? "text-fg-danger" : "text-fg-subtle"}`}>
          {slotError ?? `저장 가능 범위 ${minSlots} ~ ${maxSlots ?? "미확인"}개`}</p>
      </div>
      <div className="text-body-xs">
        <label className="block font-medium">기본 RAM 등급
          <select disabled={busy} className={`${inputClass} mt-1 w-full`} value={defaultGradeName} onChange={event => setDefaultGradeName(event.target.value)}>
            {pool.grades.map(grade => <option key={grade.name} value={grade.name}>{grade.name} ({formatBytes(parsedGrades[grade.name] || grade.ram_bytes)})</option>)}
          </select>
        </label>
        <p className="mt-1 text-fg-subtle">신규 작업의 기본 메모리 예약 등급</p>
      </div>
    </div>
    <div className="grid items-start gap-3 border-t border-line pt-3 sm:grid-cols-[repeat(3,1fr)_auto]">
      {pool.grades.map(grade => {
        const err = gradeErrors[grade.name];
        const valBytes = parsedGrades[grade.name] || 0;
        const exceedsPool = !err && Number.isSafeInteger(bytes) && bytes > 0 && valBytes > bytes;
        return <div key={grade.name} className="text-body-xs">
          <label className="block font-medium">{grade.name} 등급 용량 (GB)
            <input type="number" min={toGb(minGradeBytes)} step="any" required disabled={busy}
              aria-invalid={Boolean(err) || undefined}
              className={`${inputClass} mt-1 w-full`}
              value={gradeInputs[grade.name] ?? ""}
              onChange={event => setGradeInputs(prev => ({ ...prev, [grade.name]: event.target.value }))} />
          </label>
          <p className={`mt-1 ${err ? "text-fg-danger" : exceedsPool ? "text-fg-warning" : "text-fg-subtle"}`}>
            {err ?? (exceedsPool ? `배정 용량(${formatBytes(bytes)}) 초과 시 대기` : `작업당 최대 ${formatBytes(valBytes)}`)}
          </p>
        </div>;
      })}
      <Button type="submit" busy={busy} disabled={!valid} className="sm:mt-5">배정 정책 저장</Button>
    </div>
    {!observed && <p className="text-body-xs text-fg-warning">워커의 메모리 상한과 동시 실행 수를 확인할 수 없어 지금은 정책을 저장할 수 없습니다. 워커가 응답한 뒤 다시 조회하세요.</p>}
    <p className="text-body-xs text-fg-subtle">
      {maxRam !== null && <>메모리 최댓값은 워커 컨테이너 강제 상한 {observedBytes(worker.memory_limit_bytes)}에서 운영 여유분 {formatBytes(worker.headroom_bytes)}을 뺀 값이고, 슬롯 최댓값은 워커 동시 실행 수입니다. </>}
      변경은 다음 배정부터 적용되며 실행 중인 작업에는 영향을 주지 않습니다.
    </p>
  </form>;
}

type Confirmation = { kind: "pause" } | { kind: "device"; uuid: string; name: string };

export function AdminResourcePanel() {
  const state = useLoader(getAdminResources, []);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Confirmation | null>(null);
  const [editingDevice, setEditingDevice] = useState<{ uuid: string; name: string } | null>(null);
  const data = state.data;
  const mutate = async (request: () => Promise<AdminResources>, message: string) => {
    if (busy || state.loading || state.error) return;
    setBusy(true); setNotice(""); setError(null);
    try { await request(); await state.reload(); setNotice(message); setConfirming(null); setEditingDevice(null); }
    catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(`저장하지 못했습니다. 다른 관리자가 정책을 바꿨거나 허용 범위를 벗어난 값입니다. 최신 상태를 다시 조회했습니다. 값을 확인한 뒤 다시 요청해 주세요. (${errorText(err)})`);
        await state.reload(); setConfirming(null);
      } else setError(errorText(err));
    } finally { setBusy(false); }
  };
  const pool = data?.pool;
  const unavailable = busy || state.loading || Boolean(state.error);
  const waitingTotal = data ? Object.values(data.queue_counts).reduce((sum, count) => sum + count, 0) : 0;
  const limit = pool ? limitingFactor(pool) : null;
  return <section aria-label="자원 배정 용량과 정책" className="space-y-4 border-t border-line pt-5">
    <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="text-heading-xs font-bold">자원 배정 용량과 정책</h3><Button size="xs" variant="tertiary" busy={state.loading} disabled={busy} icon={<RefreshCw />} onClick={() => void state.reload()}>자원 상태 새로고침</Button></div>
    <LoadFeedback resource={state} label="자원 상태" />
    {error && <Alert tone="danger" live="assertive">{error}</Alert>}
    {notice && <p role="status" className="text-body-sm text-fg-success">{notice}</p>}
    {data && pool && limit && <>
      <div className="flex flex-wrap items-center justify-between gap-3"><p className="text-body-xs text-fg-subtle">정책 버전 {pool.policy_version} · 기본 등급 {pool.default_grade}</p><Badge tone={pool.paused ? "warning" : "success"}>{pool.paused ? "새 배정 일시 중지" : "새 배정 허용"}</Badge></div>
      <Alert tone={limit.tone} compact title={limit.title}>{limit.text}</Alert>
      <div className={tbl.wrap}><table className={tbl.table}><caption className="sr-only">작업에 배정하는 메모리·실행 슬롯의 사용량과 남은 용량</caption><thead className={tbl.thead}><tr>{["배정 자원", "사용 중 / 전체", "남음", "사용률"].map(label => <th key={label} className={tbl.th} scope="col">{label}</th>)}</tr></thead><tbody>
        <tr className={tbl.tr}><th scope="row" className={tbl.td}>메모리</th><td className={tbl.td}>{formatBytes(pool.ram_reserved_bytes)} / {formatBytes(pool.ram_capacity_bytes)}</td><td className={tbl.td}>{formatBytes(Math.max(0, pool.ram_capacity_bytes - pool.ram_reserved_bytes))}</td><td className={tbl.td}><UsageMeter label="메모리 배정 사용률" used={pool.ram_reserved_bytes} total={pool.ram_capacity_bytes} /></td></tr>
        <tr className={tbl.tr}><th scope="row" className={tbl.td}>실행 슬롯</th><td className={tbl.td}>{pool.slots_reserved}개 / {pool.slot_capacity}개</td><td className={tbl.td}>{Math.max(0, pool.slot_capacity - pool.slots_reserved)}개</td><td className={tbl.td}><UsageMeter label="실행 슬롯 사용률" used={pool.slots_reserved} total={pool.slot_capacity} /></td></tr>
      </tbody></table></div>
      <p className="text-body-xs text-fg-subtle">사용 중인 양은 작업에 배정한 등급의 합계이며 실제 메모리 사용량이 아닙니다. 종료 미확인 작업도 사용 중에 포함됩니다.</p>
      <div className="space-y-2 rounded-lg border border-line p-3 text-body-xs">
        <dl aria-label="워커 컨테이너 관측" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div><dt className="text-fg-subtle">워커 관측</dt><dd className="mt-1 font-medium">{observationName(pool.worker.state)}</dd></div>
          <div><dt className="text-fg-subtle">컨테이너 강제 메모리 상한</dt><dd className="mt-1">{observedBytes(pool.worker.memory_limit_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">컨테이너 현재 메모리</dt><dd className="mt-1">{observedBytes(pool.worker.memory_current_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">워커 동시 실행 수</dt><dd className="mt-1">{pool.worker.concurrency == null ? "미확인" : `${pool.worker.concurrency}개`}</dd></div>
        </dl>
        {pool.worker.memory_current_bytes != null && pool.worker.memory_limit_bytes != null && <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="shrink-0 text-fg-subtle">컨테이너 실제 메모리 사용률</span>
          <span className="min-w-40 flex-1"><UsageMeter label="워커 컨테이너 실제 메모리 사용률" used={pool.worker.memory_current_bytes} total={pool.worker.memory_limit_bytes} /></span>
        </div>}
        <p className="text-fg-muted">{pool.worker.observed_at ? `워커 관측 시각 ${formatKoreanTime(pool.worker.observed_at)}` : "워커가 아직 상태를 보고하지 않았습니다"} · 컨테이너 상한을 넘으면 운영체제가 워커를 강제 종료합니다.</p>
      </div>
      <p className="text-body-xs text-fg-subtle">메모리 등급: {pool.grades.map(grade => `${grade.name} (${formatBytes(grade.ram_bytes)})`).join(" · ")}</p>
      <CapacityForm key={`${pool.policy_version}:${pool.ram_capacity_bytes}:${pool.slot_capacity}:${pool.default_grade}:${pool.grades.map(g => `${g.name}=${g.ram_bytes}`).join(",")}`} pool={pool} busy={unavailable} onSubmit={payload => void mutate(() => updateResourcePolicy(payload), "배정 정책을 저장했습니다. 실행 중인 작업에는 영향을 주지 않습니다.")} />
      <div className="space-y-2">
        {confirming?.kind === "pause"
          ? <div className="space-y-3 rounded-lg border border-warning-20 bg-warning-5 p-4">
            <p className="text-body-sm">새 작업 배정을 일시 중지합니다. {waitingTotal > 0 ? `지금 대기 중인 작업 ${waitingTotal}건과 ` : ""}이후 등록되는 작업이 다시 허용할 때까지 시작하지 않습니다. 실행 중인 작업은 중단하지 않습니다.</p>
            <div className="flex flex-wrap gap-2"><Button autoFocus variant="tertiary" disabled={busy} onClick={() => setConfirming(null)}>돌아가기</Button><Button busy={busy} disabled={unavailable} onClick={() => void mutate(() => setResourcePause(true, pool.policy_version), "새 작업 배정을 일시 중지했습니다. 실행 중인 작업은 계속됩니다.")}>일시 중지 확인</Button></div>
          </div>
          : <Button variant="tertiary" busy={busy && !confirming} disabled={unavailable} onClick={() => pool.paused ? void mutate(() => setResourcePause(false, pool.policy_version), "새 작업 배정을 다시 허용했습니다. 대기 중인 작업을 순서대로 시작합니다.") : setConfirming({ kind: "pause" })}>{pool.paused ? "새 작업 배정 허용" : "새 작업 배정 일시 중지"}</Button>}
        <p className="text-body-xs text-fg-subtle">점검이나 종료 미확인 작업을 정리할 때 사용합니다. 일시 중지해도 실행 중인 작업은 끝까지 실행됩니다.</p>
      </div>
      <div className="space-y-2"><h4 className="mb-2 text-body-sm font-bold">GPU 장치</h4>
        {data.devices.some(device => !device.enabled) && (
          <Alert tone="warning" compact title="승인 대기 중이거나 배정 제외된 물리 GPU가 있습니다">
            새로 감지된 물리 GPU는 기본적으로 배정 제외 상태로 등록됩니다. 아래 표에서 장치 이름을 확인·설정한 뒤 [새 배정 허용]을 눌러 승인하세요.
          </Alert>
        )}
        {data.devices.length ? <div className={tbl.wrap}><table className={tbl.table}><caption className="sr-only">장치별 GPU 사용 작업과 VRAM 관측</caption><thead className={tbl.thead}><tr>{["GPU 장치", "새 배정", "사용 중 / 작업", "VRAM 사용 / 전체 (관측)", "설정"].map(label => <th scope="col" className={tbl.th} key={label}>{label}</th>)}</tr></thead><tbody>{data.devices.map(device => <tr key={device.uuid} className={tbl.tr}>
        <td className={tbl.td}>
          {editingDevice?.uuid === device.uuid ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <input
                type="text"
                aria-label={`${device.uuid} 장치 표시 이름`}
                maxLength={200}
                disabled={busy}
                className={`${inputClass} w-48 py-1 text-body-xs`}
                value={editingDevice.name}
                onChange={event => setEditingDevice({ uuid: device.uuid, name: event.target.value })}
              />
              <Button size="xs" busy={busy} disabled={unavailable || !editingDevice.name.trim()} onClick={() => void mutate(() => setResourceDevice(device.uuid, device.enabled, pool.policy_version, editingDevice.name), "GPU 장치 이름을 저장했습니다.")}>이름 저장</Button>
              <Button size="xs" variant="tertiary" disabled={busy} onClick={() => setEditingDevice(null)}>취소</Button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span>{device.name}</span>
              <Button size="xs" variant="tertiary" disabled={unavailable} aria-label={`${device.name} 이름 설정`} onClick={() => setEditingDevice({ uuid: device.uuid, name: device.name })}>이름 설정</Button>
            </div>
          )}
          <span className="mt-1 block max-w-64 break-all font-mono text-body-xs">{device.uuid}</span>
        </td>
        <td className={tbl.td}>{device.enabled ? "허용" : "제외"}</td><td className={tbl.td}>{device.reserved_slots} / 1<span className="block break-all text-body-xs">{device.job_id ?? "사용 중인 작업 없음"}</span></td>
        <td className={tbl.td}>{device.telemetry_state === "KNOWN" ? <>{observedBytes(device.vram_used_bytes)} / {observedBytes(device.vram_total_bytes)}<span className="mt-1 block"><UsageMeter label={`${device.name} VRAM 사용률`} used={device.vram_used_bytes} total={device.vram_total_bytes} /></span></> : observationName(device.telemetry_state)}<span className="mt-1 block text-body-xs text-fg-muted">{device.observed_at ? formatKoreanTime(device.observed_at) : "관측 시각 미확인"}</span></td>
        <td className={tbl.td}>{confirming?.kind === "device" && confirming.uuid === device.uuid
          ? <span className="flex flex-wrap gap-2"><Button autoFocus size="xs" variant="tertiary" disabled={busy} onClick={() => setConfirming(null)}>돌아가기</Button><Button size="xs" busy={busy} disabled={unavailable} aria-label={`${device.name} 새 배정 제외 확인`} onClick={() => void mutate(() => setResourceDevice(device.uuid, false, pool.policy_version), "GPU를 새 배정에서 제외했습니다. 사용 중인 작업은 계속됩니다.")}>제외 확인</Button></span>
          : <Button size="xs" variant="tertiary" disabled={unavailable} aria-label={`${device.name} ${device.enabled ? "새 배정 제외" : "새 배정 허용"}`} onClick={() => device.enabled ? setConfirming({ kind: "device", uuid: device.uuid, name: device.name }) : void mutate(() => setResourceDevice(device.uuid, true, pool.policy_version), "GPU를 새 배정에 다시 허용했습니다.")}>{device.enabled ? "새 배정 제외" : "새 배정 허용"}</Button>}</td>
      </tr>)}</tbody></table></div> : <p className="text-body-sm text-fg-subtle">등록된 GPU 장치가 없습니다. GPU가 필요한 작업은 장치가 관측될 때까지 대기합니다.</p>}
        {confirming?.kind === "device" && <p role="status" className="mt-2 text-body-xs text-fg-warning">{confirming.name}을(를) 새 배정에서 제외하면, 다른 허용된 GPU가 없을 때 GPU가 필요한 작업이 대기합니다. 지금 이 장치를 쓰는 작업은 계속됩니다.</p>}
        <p className="mt-2 text-body-xs text-fg-subtle">GPU는 장치당 한 작업만 사용합니다. VRAM은 관측값이며 고정 용량 예약이나 가용 용량 보장이 아닙니다.</p></div>
      <div><h4 className="text-body-sm font-bold">대기 중인 작업 {waitingTotal > 0 && <span className="font-normal">· 모두 {waitingTotal}건</span>}</h4>{waitingTotal > 0 ? <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-body-xs">{Object.entries(data.queue_counts).map(([reason, count]) => <div className="flex gap-2" key={reason}><dt className="text-fg-subtle">{resourceReason(reason)}</dt><dd>{count}건</dd></div>)}</dl> : <p className="mt-2 text-body-xs text-fg-subtle">자원을 기다리는 작업이 없습니다.</p>}</div>
      {data.storage && <AdminStoragePanel storage={data.storage} />}
    </>}
  </section>;
}
