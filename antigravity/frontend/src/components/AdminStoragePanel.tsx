import type { AdminResources } from "../adminApi";
import { formatBytes, formatKoreanTime } from "../lib/format";
import { observedBytes } from "../lib/jobResources";
import { Alert } from "./ui";
import { UsageMeter } from "./UsageMeter";

export function AdminStoragePanel({ storage }: { storage: AdminResources["storage"] }) {
  const known = storage?.state === "KNOWN";
  const free = storage?.filesystem_free_bytes;
  const total = storage?.filesystem_total_bytes;
  const admission = storage?.admission_available_bytes;
  // 새 업로드를 막는 원인이 한도인지 디스크인지 구분해 알려 준다.
  const diskLow = known && free != null && free <= (storage?.min_free_bytes ?? 0);
  const budgetFull = known && !diskLow && admission != null && admission <= 0;
  return <section aria-label="업로드 저장 공간" className="space-y-3 border-t border-line pt-4">
    <h4 className="text-body-sm font-bold">업로드 저장 공간</h4>
    {!known && <div role="status"><Alert tone="warning">저장소 관측을 확인하지 못했습니다. 미확인 값을 여유 공간으로 사용하지 않습니다.</Alert></div>}
    {diskLow && <Alert tone="danger" title="디스크 여유가 부족해 새 업로드를 받지 않습니다">현재 여유 {formatBytes(free)}가 항상 남겨 둘 여유 {formatBytes(storage?.min_free_bytes)} 이하입니다. 디스크를 정리하거나 용량을 늘려야 합니다.</Alert>}
    {budgetFull && <Alert tone="warning" title="업로드 임시 저장 한도가 가득 찼습니다">진행 중이거나 끝내지 않은 업로드가 한도를 모두 차지하고 있습니다. 해당 업로드가 끝나거나 보관 기한이 지나면 다시 받을 수 있습니다.</Alert>}
    <div className="grid gap-3 text-body-xs sm:grid-cols-2">
      <div className="space-y-2 rounded-lg border border-line p-3">
        <h5 className="font-bold">업로드 임시 저장 한도</h5>
        <UsageMeter label="업로드 임시 저장 한도 사용률" used={storage?.reserved_bytes} total={storage?.budget_bytes} />
        <dl className="grid gap-2 sm:grid-cols-2">
          <div><dt className="text-fg-subtle">한도</dt><dd className="mt-1">{observedBytes(storage?.budget_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">업로드가 잡아 둔 공간</dt><dd className="mt-1">{observedBytes(storage?.reserved_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">그중 아직 받지 않은 분량</dt><dd className="mt-1">{observedBytes(storage?.outstanding_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">새 업로드를 받을 수 있는 크기</dt><dd className="mt-1 font-medium">{observedBytes(admission)}</dd></div>
        </dl>
      </div>
      <div className="space-y-2 rounded-lg border border-line p-3">
        <h5 className="font-bold">저장 디스크</h5>
        <UsageMeter label="저장 디스크 사용률" used={free != null && total != null ? total - free : null} total={total} />
        <dl className="grid gap-2 sm:grid-cols-2">
          <div><dt className="text-fg-subtle">전체 크기</dt><dd className="mt-1">{observedBytes(total)}</dd></div>
          <div><dt className="text-fg-subtle">현재 디스크 여유</dt><dd className="mt-1">{observedBytes(free)}</dd></div>
          <div><dt className="text-fg-subtle">항상 남겨 둘 여유</dt><dd className="mt-1">{observedBytes(storage?.min_free_bytes)}</dd></div>
          <div><dt className="text-fg-subtle">끝내지 않은 업로드</dt><dd className="mt-1">{storage ? `${storage.reservation_count ?? "미확인"}건 · ${storage.session_ttl_seconds / 3600}시간 뒤 자동 정리` : "미확인"}</dd></div>
        </dl>
      </div>
    </div>
    <p className="text-body-xs text-fg-subtle">파일 하나의 크기 상한은 없습니다. 새 업로드는 임시 저장 한도와 디스크 여유 중 더 작은 쪽까지만 받습니다. 같은 디스크를 DB·모델·분석 산출물도 함께 사용합니다.</p>
    {storage?.checked_at && <p className="text-body-xs text-fg-muted">확인 시각 {formatKoreanTime(storage.checked_at)}</p>}
  </section>;
}
