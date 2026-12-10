import { useContext } from "react";
import { AuthContext } from "../context/authContext";
import { PLATFORM_KOREAN_NAME } from "../lib/brand";
import { AccountControls } from "./AccountControls";
import { BrandLogo } from "./BrandLogo";
import { PageLink } from "./PageLink";
import { PrimaryNav } from "./PrimaryNav";

export function PortalHeader({ compact = false }: { compact?: boolean }) {
  const auth = useContext(AuthContext);
  return <header className="border-b border-line bg-surface">
    <div className="mx-auto flex w-full max-w-[1600px] flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3 md:px-6">
      <PageLink href="/" aria-label="프로젝트 홈" className="inline-flex shrink-0 items-center rounded-md"><span className="flex sm:hidden"><BrandLogo compact /></span><span className="hidden sm:flex"><BrandLogo compact={compact} /></span></PageLink>
      <PrimaryNav className="order-last w-full md:order-none md:w-auto" />
      <div className="ml-auto">{auth ? <AccountControls hideNavigation compact /> : <span className="hidden text-body-xs text-fg-subtle lg:inline">{PLATFORM_KOREAN_NAME}</span>}</div>
    </div>
  </header>;
}
