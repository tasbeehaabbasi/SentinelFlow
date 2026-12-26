import type { ButtonHTMLAttributes, ReactNode } from "react";
import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import { motion } from "framer-motion";

const EASE = [0.22, 1, 0.36, 1] as const;

export const INNER_STAGGER_CONTAINER = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: 0.06,
      delayChildren: 0.04,
    },
  },
};

export const INNER_STAGGER_ITEM = {
  hidden: { opacity: 0, y: 12 },
  visible: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.38, ease: EASE },
  },
};

export type BadgeTone = "healthy" | "warning" | "danger" | "neutral";

const BADGE_META: Record<
  BadgeTone,
  { Icon: typeof CheckCircle2; border: string; text: string }
> = {
  healthy: {
    Icon: CheckCircle2,
    border: "border-white/30",
    text: "text-white",
  },
  warning: {
    Icon: AlertTriangle,
    border: "border-zinc-400/50",
    text: "text-zinc-200",
  },
  danger: {
    Icon: XCircle,
    border: "border-white/45",
    text: "text-white",
  },
  neutral: {
    Icon: HelpCircle,
    border: "border-white/15",
    text: "text-zinc-400",
  },
};

export function StatusBadge({
  tone,
  label,
  className = "",
}: {
  tone: BadgeTone;
  label: string;
  className?: string;
}) {
  const { Icon, border, text } = BADGE_META[tone];
  return (
    <span
      className={`inline-flex items-center gap-1.5 border bg-[#0a0a0ad9] px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium ${border} ${text} ${className}`}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <motion.header
      variants={INNER_STAGGER_ITEM}
      initial="hidden"
      animate="visible"
      className="flex flex-wrap items-end justify-between gap-4 border-b border-white/15 pb-5"
    >
      <div>
        {eyebrow && (
          <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            {eyebrow}
          </p>
        )}
        <h1 className="mt-1 font-['IBM_Plex_Sans',system-ui,sans-serif] text-2xl font-medium tracking-[-0.02em] text-white sm:text-3xl">
          {title}
        </h1>
        {description && (
          <p className="mt-1.5 max-w-2xl text-sm leading-relaxed font-light text-zinc-300">
            {description}
          </p>
        )}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </motion.header>
  );
}

export function SurfaceCard({
  children,
  className = "",
  asMotion = true,
}: {
  children: ReactNode;
  className?: string;
  asMotion?: boolean;
}) {
  const baseClass = `border border-white/15 bg-[#0a0a0ad9] ${className}`;
  if (!asMotion) {
    return <div className={baseClass}>{children}</div>;
  }
  return (
    <motion.div variants={INNER_STAGGER_ITEM} className={baseClass}>
      {children}
    </motion.div>
  );
}

export function ActionButton({
  children,
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...props}
      className={`inline-flex cursor-pointer items-center gap-1.5 border border-white/25 bg-[#0a0a0ad9] px-3 py-1.5 font-['IBM_Plex_Mono',monospace] text-xs font-medium text-white transition-colors hover:border-white hover:bg-white/10 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
    >
      {children}
    </button>
  );
}

export function DataTable({
  headers,
  children,
  className = "",
}: {
  headers: readonly string[];
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`overflow-x-auto border border-white/15 bg-[#0a0a0ad9] ${className}`}>
      <table className="w-full border-collapse text-left font-['IBM_Plex_Sans',system-ui,sans-serif] text-xs">
        <thead>
          <tr className="border-b border-white/15 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium text-zinc-400">
            {headers.map((h) => (
              <th key={h} className="px-3.5 py-2.5">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10 text-zinc-200 tabular-nums">
          {children}
        </tbody>
      </table>
    </div>
  );
}

export const MONOCHROME_CHART_COLORS = {
  primary: "#f4f4f5",
  secondary: "#a1a1aa",
  tertiary: "#d4d4d8",
  stale: "#71717a",
} as const;
