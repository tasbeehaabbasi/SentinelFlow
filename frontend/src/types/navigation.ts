export type NavItemId =
  | "overview"
  | "services"
  | "experiments"
  | "predictions"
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
  { id: "experiments", label: "Experiments", href: "#experiments", available: false },
  { id: "predictions", label: "Predictions & Events", href: "#predictions", available: false },
  { id: "results", label: "Experiment Results", href: "#results", available: false },
  { id: "comparisons", label: "Comparisons", href: "#comparisons", available: false },
  { id: "system-status", label: "System Status", href: "#system-status", available: false },
] as const;
