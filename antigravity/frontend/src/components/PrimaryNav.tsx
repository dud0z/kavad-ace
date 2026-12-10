import { useContext } from "react";
import { AuthContext } from "../context/authContext";
import { cn } from "../lib/cn";
import { useAppPath } from "../lib/navigation";
import { isWorkspacePath } from "../lib/workspaceRoute";
import { PageLink } from "./PageLink";

/**
 * 홈·작업대·관리자 화면이 함께 쓰는 주요 메뉴. 어느 화면에 있든 같은 자리에서 같은 이름으로 이동한다.
 * 작업대의 주소는 프로젝트·회차·모듈에 따라 달라지므로 그 전체를 "내 작업"으로 표시한다.
 */
export function PrimaryNav({ className }: { className?: string }) {
  const auth = useContext(AuthContext);
  const path = useAppPath();
  const pages = auth ? [{ href: "/", label: "홈" }, { href: "/work", label: "내 작업" },
    ...(auth.user.role === "admin" ? [{ href: "/admin", label: "관리자 페이지" }] : [])]
    : [{ href: "/", label: "홈" }, ...(path === "/" ? [] : [{ href: "/login", label: "로그인" }, { href: "/register", label: "계정 생성" }])];
  const current = (href: string) => href === "/work" ? isWorkspacePath(path) : path === href;
  return <nav aria-label="주요 페이지" className={cn("flex flex-wrap items-center gap-x-4 gap-y-1 text-label-sm font-medium", className)}>
    {pages.map(page => <PageLink key={page.href} href={page.href} aria-current={current(page.href) ? "page" : undefined}
      className={`inline-flex min-h-10 items-center rounded-sm px-1 whitespace-nowrap hover:bg-secondary-5 ${current(page.href) ? "font-bold text-fg-primary underline decoration-2 underline-offset-8" : "text-fg"}`}>{page.label}</PageLink>)}
  </nav>;
}
