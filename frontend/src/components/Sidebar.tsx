import { useEffect, useState } from "react";
import { Menu, PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import { SENTINELFLOW_NAV_ITEMS, type NavItemId } from "../types/navigation";
import { SidebarNavigation } from "./SidebarNavigation";

const SIDEBAR_SESSION_KEY = "sentinelflow.sidebar.expanded";

function readInitialExpanded(): boolean {
  if (typeof window === "undefined") return true;
  try {
    const stored = window.sessionStorage.getItem(SIDEBAR_SESSION_KEY);
    if (stored === "false") return false;
    if (stored === "true") return true;
  } catch {
    // Ignore storage access errors in restricted contexts.
  }
  return true;
}

function BrandWordmark({
  expanded,
  onNavigateTo,
}: {
  expanded: boolean;
  onNavigateTo?: (href: string) => void;
}) {
  return (
    <a
      href="/"
      onClick={(event) => {
        if (onNavigateTo) {
          event.preventDefault();
          onNavigateTo("/");
        }
      }}
      className="flex items-center gap-2.5 overflow-hidden focus:outline-none focus-visible:ring-1 focus-visible:ring-[#00D6FF]"
      aria-label="SentinelFlow Overview"
    >
      <span
        aria-hidden="true"
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-white/15 bg-[#0050FF]/15"
      >
        <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none">
          <circle cx="12" cy="12" r="7.5" stroke="rgba(255,255,255,0.75)" strokeWidth="1.4" />
          <circle cx="12" cy="12" r="2.6" fill="#00D6FF" />
        </svg>
      </span>
      {expanded && (
        <span className="truncate text-[15px] font-semibold tracking-[-0.02em] text-white">
          Sentinel<span className="text-[#00D6FF]">Flow</span>
        </span>
      )}
    </a>
  );
}

interface SidebarProps {
  expanded: boolean;
  onToggleExpanded: () => void;
  activeId?: NavItemId;
  onNavigateTo?: (href: string) => void;
}

export function useSidebarSessionState(): [boolean, () => void] {
  const [expanded, setExpanded] = useState<boolean>(readInitialExpanded);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(SIDEBAR_SESSION_KEY, String(expanded));
    } catch {
      // Ignore storage errors.
    }
  }, [expanded]);

  return [expanded, () => setExpanded((prev) => !prev)];
}

export function Sidebar({
  expanded,
  onToggleExpanded,
  activeId = "overview",
  onNavigateTo,
}: SidebarProps) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const footerLabel = activeId === "services" ? "Services" : "Overview";

  return (
    <>
      {/* Desktop persistent collapsible sidebar */}
      <aside
        aria-label="Primary sidebar"
        className={`fixed top-0 bottom-0 left-0 z-40 hidden flex-col border-r border-white/10 bg-[#0A1419]/90 backdrop-blur-md transition-[width] duration-300 ease-out lg:flex ${
          expanded ? "w-[244px]" : "w-[72px]"
        }`}
      >
        <div
          className={`flex h-16 items-center border-b border-white/10 ${
            expanded ? "justify-between px-4" : "justify-center px-2"
          }`}
        >
          {expanded && <BrandWordmark expanded onNavigateTo={onNavigateTo} />}
          <button
            type="button"
            onClick={onToggleExpanded}
            aria-label={expanded ? "Collapse sidebar" : "Expand sidebar"}
            aria-expanded={expanded}
            className="flex h-8 w-8 items-center justify-center rounded-md border border-transparent text-white/65 transition-colors hover:border-white/10 hover:bg-white/[0.05] hover:text-white focus:outline-none focus-visible:ring-1 focus-visible:ring-[#00D6FF]"
          >
            {expanded ? (
              <PanelLeftClose className="h-4 w-4" strokeWidth={1.75} />
            ) : (
              <PanelLeftOpen className="h-4 w-4" strokeWidth={1.75} />
            )}
          </button>
        </div>

        <SidebarNavigation
          items={SENTINELFLOW_NAV_ITEMS}
          expanded={expanded}
          activeId={activeId}
          onNavigateTo={onNavigateTo}
        />

        <div className="border-t border-white/10 px-4 py-3.5">
          {expanded ? (
            <div className="flex items-center justify-between text-[11px] tracking-[0.12em] text-white/40 uppercase">
              <span>Gateway v1</span>
              <span className="flex items-center gap-1.5 text-white/60">
                <span className="h-1.5 w-1.5 rounded-full bg-[#00D6FF]" />
                {footerLabel}
              </span>
            </div>
          ) : (
            <div className="flex justify-center" title={`Gateway v1 — ${footerLabel}`}>
              <span className="h-1.5 w-1.5 rounded-full bg-[#00D6FF]" />
            </div>
          )}
        </div>
      </aside>

      {/* Mobile / tablet minimal top bar */}
      <header className="fixed top-0 right-0 left-0 z-40 flex h-14 items-center justify-between border-b border-white/10 bg-[#0A1419]/85 px-4 backdrop-blur-md lg:hidden">
        <BrandWordmark expanded onNavigateTo={onNavigateTo} />
        <button
          type="button"
          onClick={() => setMobileOpen(true)}
          aria-label="Open navigation menu"
          className="flex h-9 w-9 items-center justify-center rounded-md border border-white/10 text-white/80 transition-colors hover:bg-white/[0.06] hover:text-white"
        >
          <Menu className="h-4 w-4" />
        </button>
      </header>

      {/* Mobile slide-over navigation drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div
            aria-hidden="true"
            onClick={() => setMobileOpen(false)}
            className="absolute inset-0 bg-[#071318]/80 backdrop-blur-sm"
          />
          <aside className="relative flex h-full w-64 flex-col border-r border-white/10 bg-[#0A1419]">
            <div className="flex h-14 items-center justify-between border-b border-white/10 px-4">
              <BrandWordmark expanded onNavigateTo={onNavigateTo} />
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                aria-label="Close navigation menu"
                className="flex h-8 w-8 items-center justify-center rounded-md text-white/65 hover:bg-white/[0.06] hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <SidebarNavigation
              items={SENTINELFLOW_NAV_ITEMS}
              expanded
              activeId={activeId}
              onNavigateTo={onNavigateTo}
              onNavigate={() => setMobileOpen(false)}
            />
          </aside>
        </div>
      )}
    </>
  );
}
