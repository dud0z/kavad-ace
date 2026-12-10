import { jobErrorGuide } from "../lib/jobErrors";
import { Alert } from "./ui";

/** 실패 원인을 읽을 수 있는 제목·서버 메시지·다음 행동 순서로 보여 준다. 오류 코드는 문의용으로 남긴다. */
export function JobFailureAlert({ errorClass, message, className }: { errorClass?: string | null; message?: string | null; className?: string }) {
  const guide = jobErrorGuide(errorClass);
  return <Alert tone="danger" compact title={guide?.title ?? "작업 실패"} className={className}>
    {message || "실행 로그에서 오류를 확인하세요."}
    {guide && <span className="mt-1 block">{guide.action}</span>}
    {errorClass && <span className="mt-1 block text-fg-subtle">오류 코드 <span className="font-mono">{errorClass}</span></span>}
  </Alert>;
}
