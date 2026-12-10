import { Button, HelpTooltip, Alert, Spinner } from "./ui";
import { RefreshCw } from "lucide-react";

interface LoadState {
  data: unknown;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
}

/** 실패를 빈 결과로 표시하지 않고, 상세 오류와 재시도 동작을 공통으로 제공한다. */
export function LoadFeedback({ resource, label }: { resource: LoadState; label: string }) {
  if (resource.error) return (
    <Alert tone="danger" live="assertive" title={`${label} 조회에 실패했습니다.`}
      action={<Button variant="secondary" size="xs" busy={resource.loading} onClick={() => void resource.reload()} icon={<RefreshCw />}>다시 시도</Button>}>
      <div className="flex items-center gap-1">
        <span>{resource.data != null ? "표시된 정보는 마지막으로 불러온 내용입니다." : "연결 상태를 확인한 뒤 다시 시도해주세요."}</span>
        <HelpTooltip label={`${label} 조회 오류`} content={<span className="break-words">{resource.error}</span>} />
      </div>
    </Alert>
  );
  if (resource.loading && resource.data == null) return <Spinner label={`${label} 불러오는 중…`} className="py-6" />;
  if (resource.loading) return <p role="status" className="py-1 text-body-xs text-fg-muted">{label} 갱신 중…</p>;
  return null;
}
