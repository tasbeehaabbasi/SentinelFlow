import type { ButtonHTMLAttributes, PointerEvent, ReactNode } from "react";
import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import { motion } from "framer-motion";

const EASE = [0.22, 1, 0.36, 1] as const;

export const INNER_STAGGER_CONTAINER = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: 0.07,
      delayChildren: 0.04,
    },
  },
};

export const INNER_STAGGER_ITEM = {
  hidden: { opacity: 0, y: 16 },
  visible: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.45, ease: EASE },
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

export function EyebrowLabel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-2.5 font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.2em] text-zinc-300 uppercase ${className}`}
    >
      <span
        aria-hidden="true"
        className="inline-block h-[7px] w-[7px] shrink-0 rounded-full bg-white shadow-[0_0_10px_#ffffff]"
      />
      <span>{children}</span>
    </span>
  );
}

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
      className={`inline-flex items-center gap-1.5 rounded-full border bg-[#0a0a0ce6] px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium ${border} ${text} ${className}`}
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
      className="flex flex-wrap items-end justify-between gap-4 border-b border-white/10 pb-6"
    >
      <div>
        {eyebrow && <EyebrowLabel>{eyebrow}</EyebrowLabel>}
        <h1 className="mt-2 font-['Space_Grotesk',sans-serif] text-2xl leading-[1.12] font-medium tracking-[-0.02em] text-white sm:text-4xl">
          {title}
        </h1>
        {description && (
          <p className="mt-2 max-w-[65ch] text-sm leading-relaxed text-zinc-400">
            {description}
          </p>
        )}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </motion.header>
  );
}

function updatePointerSpotlight(e: PointerEvent<HTMLElement>) {
  const rect = e.currentTarget.getBoundingClientRect();
  e.currentTarget.style.setProperty("--x", `${e.clientX - rect.left}px`);
  e.currentTarget.style.setProperty("--y", `${e.clientY - rect.top}px`);
}

function CardOrnament() {
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute top-[18px] right-[18px] flex items-center"
    >
      <span className="h-[6px] w-[6px] rounded-full bg-white" />
      <span className="h-[1px] w-[20px] bg-white/35" />
    </span>
  );
}

export function SurfaceCard({
  children,
  className = "",
  asMotion = true,
  interactive = false,
  onClick,
  ...rest
}: {
  children: ReactNode;
  className?: string;
  asMotion?: boolean;
  interactive?: boolean;
  onClick?: () => void;
  "aria-label"?: string;
}) {
  const isClickable = interactive || typeof onClick === "function";
  const baseClass = `relative block rounded-[20px] border border-white/12 bg-[#0a0a0ce6] p-6 transition-[border-color,transform] duration-300 ${
    isClickable
      ? "cursor-pointer text-left hover:-translate-y-[3px] hover:border-white/40 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white"
      : ""
  } ${className}`;

  const style = {
    backgroundImage:
      "radial-gradient(260px at var(--x, 100%) var(--y, 0%), rgba(255,255,255,0.09), transparent)",
  };

  if (onClick) {
    return (
      <motion.button
        type="button"
        variants={asMotion ? INNER_STAGGER_ITEM : undefined}
        onClick={onClick}
        onPointerMove={updatePointerSpotlight}
        style={style}
        className={baseClass}
        {...rest}
      >
        <CardOrnament />
        {children}
      </motion.button>
    );
  }

  if (!asMotion) {
    return (
      <div onPointerMove={updatePointerSpotlight} style={style} className={baseClass} {...rest}>
        <CardOrnament />
        {children}
      </div>
    );
  }

  return (
    <motion.article
      variants={INNER_STAGGER_ITEM}
      onPointerMove={updatePointerSpotlight}
      style={style}
      className={baseClass}
      {...rest}
    >
      <CardOrnament />
      {children}
    </motion.article>
  );
}

export function ScrollRevealSection({
  children,
  className = "",
  "aria-label": ariaLabel,
}: {
  children: ReactNode;
  className?: string;
  "aria-label"?: string;
}) {
  if (typeof IntersectionObserver === "undefined") {
    return (
      <section aria-label={ariaLabel} className={className}>
        {children}
      </section>
    );
  }
  return (
    <motion.section
      aria-label={ariaLabel}
      initial={{ opacity: 0, y: 24 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, amount: 0.14 }}
      transition={{ duration: 0.55, ease: EASE }}
      className={className}
    >
      {children}
    </motion.section>
  );
}

export function SectionHead({
  eyebrow,
  title,
  summary,
}: {
  eyebrow: string;
  title: string;
  summary: string;
}) {
  return (
    <div className="mb-8 grid grid-cols-1 items-end gap-6 border-b border-white/10 pb-7 md:grid-cols-[1.2fr_1fr] md:gap-10">
      <div>
        <EyebrowLabel>{eyebrow}</EyebrowLabel>
        <h2 className="mt-2.5 font-['Space_Grotesk',sans-serif] text-[28px] leading-[1.12] font-medium tracking-[-0.02em] text-white sm:text-[38px]">
          {title}
        </h2>
      </div>
      <p className="max-w-[65ch] text-[15px] leading-[1.65] text-zinc-400">
        {summary}
      </p>
    </div>
  );
}

export function FlowChain({
  steps,
  className = "",
}: {
  steps: readonly string[];
  className?: string;
}) {
  const canAnimate = typeof IntersectionObserver !== "undefined";
  return (
    <div className={`flex flex-wrap items-center gap-y-3 ${className}`}>
      {steps.map((step, idx) => (
        <div key={step} className="flex items-center">
          {idx > 0 && (
            <motion.span
              aria-hidden="true"
              initial={canAnimate ? { scaleX: 0 } : false}
              whileInView={canAnimate ? { scaleX: 1 } : undefined}
              viewport={{ once: true, amount: 0.3 }}
              transition={{ duration: 0.4, delay: idx * 0.08, ease: EASE }}
              style={{ transformOrigin: "left" }}
              className="hidden h-[1px] w-7 bg-gradient-to-r from-white/10 to-white sm:inline-block"
            />
          )}
          <span className="rounded-full border border-white/25 bg-[#0a0a0ce6] px-4 py-2 font-['IBM_Plex_Mono',monospace] text-[13px] text-white">
            {step}
          </span>
        </div>
      ))}
    </div>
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
      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-white/25 bg-[#0a0a0ce6] px-4 py-2 font-['IBM_Plex_Mono',monospace] text-xs font-medium text-white transition-colors hover:border-white hover:bg-white/10 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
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
    <div className={`overflow-x-auto rounded-[20px] border border-white/12 bg-[#0a0a0ce6] ${className}`}>
      <table className="w-full border-collapse text-left font-['IBM_Plex_Sans',system-ui,sans-serif] text-xs">
        <thead>
          <tr className="border-b border-white/12 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium text-zinc-400">
            {headers.map((h) => (
              <th key={h} className="px-4 py-3">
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
