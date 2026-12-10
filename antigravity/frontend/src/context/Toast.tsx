import { useCallback, useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { ToastContext, type ToastApi } from "./toastContext";

type ToastKind = "success" | "error" | "info";
interface ToastItem {
  id: number;
  kind: ToastKind;
  title: string;
  detail?: string;
}

// KRDS 알림 색 계열. 아이콘 모양 + 스크린리더용 유형 라벨로 상태를 함께 전달한다
const STYLES: Record<ToastKind, { icon: typeof Info; bar: string; iconColor: string; label: string }> = {
  success: { icon: CheckCircle2, bar: "border-l-success-50", iconColor: "text-success-50", label: "완료" },
  error: { icon: AlertTriangle, bar: "border-l-danger-50", iconColor: "text-danger-50", label: "오류" },
  info: { icon: Info, bar: "border-l-info-50", iconColor: "text-info-50", label: "안내" },
};

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const [portalHost, setPortalHost] = useState<HTMLElement>(document.body);

  useLayoutEffect(() => {
    const syncHost = () => {
      const dialogs = document.querySelectorAll<HTMLDialogElement>("dialog[open]");
      setPortalHost(dialogs[dialogs.length - 1] ?? document.body);
    };
    // 네이티브 모달의 상위 레이어·접근성 범위 안에서 알림을 제공하고, 닫힌 뒤 본문으로 옮긴다.
    const observer = new MutationObserver(syncHost);
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["open"] });
    syncHost();
    return () => observer.disconnect();
  }, []);

  const dismiss = useCallback((id: number) => setItems((list) => list.filter((t) => t.id !== id)), []);
  const push = useCallback((kind: ToastKind, title: string, detail?: string) => {
    const id = Date.now() + Math.random();
    setItems((list) => [...list.slice(-3), { id, kind, title, detail }]);
    window.setTimeout(() => dismiss(id), kind === "error" ? 9000 : 4500);
  }, [dismiss]);

  const api = useMemo<ToastApi>(() => ({
    success: (t, d) => push("success", t, d),
    error: (t, d) => push("error", t, d),
    info: (t, d) => push("info", t, d),
  }), [push]);

  return (
    <ToastContext.Provider value={api}>
      {children}
      {createPortal(<div className="pointer-events-none fixed bottom-4 right-4 z-[210] flex flex-col gap-2 w-[min(400px,calc(100vw-2rem))]" aria-live="polite" aria-label="작업 알림">
        {items.map((t) => {
          const s = STYLES[t.kind];
          const Icon = s.icon;
          return (
            <div key={t.id} role={t.kind === "error" ? "alert" : "status"}
              className={`pointer-events-auto flex items-start gap-3 rounded-lg border border-line-strong border-l-4 ${s.bar} bg-surface px-4 py-3 shadow-lg`}>
              <Icon aria-hidden className={`size-5 mt-0.5 shrink-0 ${s.iconColor}`} />
              <div className="flex-1 min-w-0">
                <p className="text-label-sm font-bold text-fg-bolder"><span className="sr-only">{s.label}: </span>{t.title}</p>
                {t.detail && <p className="text-body-xs text-fg-subtle mt-0.5 break-words">{t.detail}</p>}
              </div>
              <button type="button" onClick={() => dismiss(t.id)} aria-label="알림 닫기"
                className="-m-1.5 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-fg-subtle hover:bg-gray-5 hover:text-fg">
                <X aria-hidden className="size-4" />
              </button>
            </div>
          );
        })}
      </div>, portalHost)}
    </ToastContext.Provider>
  );
}

