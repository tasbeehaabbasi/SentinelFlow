export type NavItemId =
  | "overview"
  | "services"
  | "experiments"
  | "predictions"
  | "controller"
  | "analytics"
  | "results"
  | "comparisons"
  | "system-status";

export interface NavItem {
  id: NavItemId;
  label: string;
  href: string;
  active?: boolean;
  available: boolean;
}

export const SENTINELFLOW_NAV_ITEMS: readonly NavItem[] = [
  { id: "overview", label: "Overview", href: "/", active: true, available: true },
  { id: "services", label: "Services", href: "/services", available: true },
  { id: "experiments", label: "Experiments", href: "/experiments", available: true },
  { id: "predictions", label: "Predictions & Events", href: "/predictions", available: true },
  { id: "controller", label: "Controller Decisions", href: "/controller", available: true },
  { id: "analytics", label: "Analytics", href: "/analytics", available: true },
  { id: "results", label: "Experiment Results", href: "#results", available: false },
  { id: "comparisons", label: "Comparisons", href: "#comparisons", available: false },
  { id: "system-status", label: "System Status", href: "#system-status", available: false },
] as const;
