import type { AnchorHTMLAttributes } from "react";
import { navigate } from "../lib/navigation";

export function PageLink({ href, onClick, ...props }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return <a {...props} href={href} onClick={event => {
    onClick?.(event);
    if (!event.defaultPrevented && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && !props.target) {
      event.preventDefault(); navigate(href);
    }
  }} />;
}
