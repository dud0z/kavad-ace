import { useEffect, useRef, useState } from "react";

/** 현재 요소를 유지한 채 화면에 넓혀 표시하고, 키보드 포커스를 확장 영역 안에 둔다. */
export function useExpanded<T extends HTMLElement>() {
  const [expanded, setExpanded] = useState(false);
  const ref = useRef<T>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!expanded) return;
    const previousOverflow = document.body.style.overflow;
    const button = buttonRef.current;
    document.body.style.overflow = "hidden";
    button?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      // 확장한 표 안에서 차트를 다시 크게 연 경우 가장 안쪽 창만 키보드를 처리한다.
      if (ref.current?.querySelector('dialog[open], [aria-modal="true"]')) return;
      if (event.key === "Escape") {
        event.preventDefault();
        setExpanded(false);
      }
      if (event.key !== "Tab" || !ref.current) return;
      const focusable = Array.from(ref.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )).filter((element) => element.getClientRects().length > 0);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", onKeyDown);
      button?.focus();
    };
  }, [expanded]);

  return { expanded, setExpanded, ref, buttonRef };
}
