import { useEffect, useId, useRef, type InputHTMLAttributes } from "react";
import { FolderOpen } from "lucide-react";
import { cn } from "../lib/cn";

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "defaultValue" | "onChange" | "multiple" | "children"> & {
  file: File | null;
  onFileChange: (file: File) => void;
  buttonLabel?: string;
};

/** 네이티브 파일 선택·키보드 동작을 유지하는 KRDS 토큰 기반 단일 파일 입력. */
export function FileInput({ file, onFileChange, buttonLabel = "파일 선택", disabled, className, "aria-describedby": describedBy, ...props }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const fileNameId = useId();
  useEffect(() => {
    // 부모 화면에서 선택을 취소하거나 검증을 마친 뒤 같은 파일을 다시 고를 수 있다.
    if (!file && inputRef.current) inputRef.current.value = "";
  }, [file]);

  return <span className={cn(
    "group relative flex min-h-11 w-full min-w-0 rounded-md border text-left transition-colors",
    "has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-focus",
    disabled ? "border-gray-30 bg-surface-disabled text-fg-disabled" : "border-line-dark bg-surface hover:border-primary-50",
    props["aria-invalid"] === true || props["aria-invalid"] === "true" ? "border-danger-50" : "",
    className,
  )}>
    <input {...props} ref={inputRef} type="file" disabled={disabled}
      aria-describedby={[describedBy, fileNameId].filter(Boolean).join(" ")}
      className="absolute inset-0 z-10 h-full w-full cursor-pointer opacity-0 disabled:cursor-not-allowed"
      onChange={event => {
        const selected = event.currentTarget.files?.[0];
        if (selected) onFileChange(selected);
      }} />
    <span aria-hidden="true" className={cn(
      "inline-flex shrink-0 items-center justify-center gap-2 self-stretch rounded-l-md border-r px-3 py-2 text-label-sm font-semibold",
      disabled ? "border-gray-30" : "border-primary-20 bg-primary-5 text-fg-primary group-hover:bg-primary-10",
    )}>
      <FolderOpen className="size-4 shrink-0" />{buttonLabel}
    </span>
    <span id={fileNameId} aria-live="polite" title={file?.name}
      className={cn("min-w-0 flex-1 self-center break-all px-3 py-2 text-body-xs font-normal", !disabled && (file ? "text-fg" : "text-fg-subtle"))}>
      {file?.name ?? "선택된 파일 없음"}
    </span>
  </span>;
}
