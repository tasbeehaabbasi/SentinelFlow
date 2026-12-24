import {
  Activity,
  BarChart3,
  Cpu,
  FlaskConical,
  GitCompare,
  Layers,
  LineChart,
  Server,
  SlidersHorizontal,
} from "lucide-react";
import type { NavItem, NavItemId } from "../types/navigation";

const NAV_ICONS: Record<NavItemId, typeof Layers> = {
  overview: Layers,
  services: Server,
  experiments: FlaskConical,
  predictions: Cpu,
  controller: SlidersHorizontal,
  analytics: LineChart,
  results: BarChart3,
  comparisons: GitCompare,
  "system-status": Activity,
};

interface SidebarNavigationProps {
  items: readonly NavItem[];
  expanded: boolean;
  activeId?: NavItemId;
  onNavigate?: () => void;
  onNavigateTo?: (href: string) => void;
}

export function SidebarNavigation({
  items,
  expanded,
  activeId,
  onNavigate,
  onNavigateTo,
}: SidebarNavigationProps) {
  return (
    <nav aria-label="SentinelFlow navigation" className="flex-1 px-3 py-4">
      <ul className="space-y-1.5">
        {items.map((item) => {
          const Icon = NAV_ICONS[item.id];
          const isActive = activeId ? item.id === activeId : Boolean(item.active);

          if (!item.available) {
            return (
              <li key={item.id}>
                <div
                  aria-disabled="true"
                  title={expanded ? undefined : `${item.label} (Upcoming)`}
                  className={`group flex h-10 items-center rounded-lg border border-transparent text-sm text-white/35 select-none ${
                    expanded ? "justify-between px-3" : "justify-center px-0"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-3">
                    <Icon className="h-4 w-4 shrink-0 text-white/30" strokeWidth={1.75} />
                    {expanded && (
                      <span className="truncate font-normal tracking-[-0.01em]">
                        {item.label}
                      </span>
                    )}
                  </span>
                  {expanded && (
                    <span className="rounded border border-white/10 px-1.5 py-0.5 text-[10px] font-medium tracking-[0.08em] text-white/35 uppercase">
                      Soon
                    </span>
                  )}
                </div>
              </li>
            );
          }

          return (
            <li key={item.id}>
              <a
                href={item.href}
                aria-current={isActive ? "page" : undefined}
                onClick={(event) => {
                  if (onNavigateTo && item.href.startsWith("/")) {
                    event.preventDefault();
                    onNavigateTo(item.href);
                  }
                  onNavigate?.();
                }}
                title={expanded ? undefined : item.label}
                className={`relative flex h-10 items-center rounded-lg border text-sm transition-colors duration-200 ${
                  expanded ? "gap-3 px-3" : "justify-center px-0"
                } ${
                  isActive
                    ? "border-[#0050FF]/45 bg-[#0050FF]/15 text-white"
                    : "border-transparent text-white/65 hover:border-white/10 hover:bg-white/[0.04] hover:text-white"
                }`}
              >
                {isActive && (
                  <span
                    aria-hidden="true"
                    className="absolute top-2 bottom-2 left-0 w-[2px] rounded-full bg-[#00D6FF]"
                  />
                )}
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    isActive ? "text-[#00D6FF]" : "text-white/65"
                  }`}
                  strokeWidth={1.85}
                />
                {expanded && (
                  <span className="truncate font-medium tracking-[-0.01em]">
                    {item.label}
                  </span>
                )}
              </a>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
