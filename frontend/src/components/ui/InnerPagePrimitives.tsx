import { useEffect, useRef, useState, type ButtonHTMLAttributes, type PointerEvent, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import { motion, useReducedMotion, useScroll, useTransform } from "framer-motion";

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
  accent = false,
}: {
  children: ReactNode;
  className?: string;
  accent?: boolean;
}) {
  return (
    <span
      className={`inline-flex items-center gap-2.5 font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.2em] uppercase ${
        accent ? "text-[#DCEDFF]" : "text-zinc-300"
      } ${className}`}
    >
      <span
        aria-hidden="true"
        className={`inline-block h-[7px] w-[7px] shrink-0 rounded-full ${
          accent
            ? "bg-[#DCEDFF] shadow-[0_0_10px_#8CC0FF]"
            : "bg-white shadow-[0_0_10px_#ffffff]"
        }`}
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
      className={`inline-flex items-center gap-1.5 rounded border bg-[rgba(48,51,55,0.62)] px-2 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10.5px] font-medium ${border} ${text} ${className}`}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

const DECODE_GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789·—";

export function WordReveal({
  text,
  className = "",
}: {
  text: string;
  className?: string;
}) {
  const reduced = useReducedMotion();
  const canAnimate = typeof IntersectionObserver !== "undefined" && !reduced;
  if (!canAnimate) {
    return <span className={className}>{text}</span>;
  }
  const words = text.split(" ");
  return (
    <span className={className}>
      {words.map((word, index) => (
        <motion.span
          key={`${index}-${word}`}
          initial={{ opacity: 0, y: 10 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true, amount: 0.25 }}
          transition={{
            duration: 0.36,
            delay: Math.min(0.45, index * 0.045),
            ease: EASE,
          }}
          className="inline-block"
        >
          {word}
          {index < words.length - 1 ? "\u00A0" : ""}
        </motion.span>
      ))}
    </span>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  accent = false,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
  accent?: boolean;
}) {
  const reduced = useReducedMotion();
  const [decoded, setDecoded] = useState<string>(title);
  const [decoding, setDecoding] = useState<boolean>(false);
  const lastDecodedTitleRef = useRef<string | null>(null);

  useEffect(() => {
    if (reduced || typeof window === "undefined") {
      setDecoding(false);
      setDecoded(title);
      return;
    }
    if (lastDecodedTitleRef.current === title) return;
    lastDecodedTitleRef.current = title;

    let rafId = 0;
    const durationMs = 420;
    const start = performance.now();
    setDecoding(true);

    const tick = (now: number) => {
      if (document.hidden) {
        setDecoding(false);
        setDecoded(title);
        return;
      }
      const p = Math.min(1, (now - start) / durationMs);
      const settledCount = Math.floor(p * title.length);
      let next = "";
      for (let i = 0; i < title.length; i++) {
        const ch = title[i];
        if (i < settledCount || ch === " ") {
          next += ch;
        } else {
          const idx = (i * 7 + Math.floor((now - start) / 36)) % DECODE_GLYPHS.length;
          next += DECODE_GLYPHS[idx];
        }
      }
      setDecoded(next);
      if (p < 1) {
        rafId = requestAnimationFrame(tick);
      } else {
        setDecoding(false);
        setDecoded(title);
      }
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [title, reduced]);

  return (
    <motion.header
      variants={INNER_STAGGER_ITEM}
      initial={reduced ? false : "hidden"}
      animate="visible"
      className="flex flex-wrap items-end justify-between gap-4 border-b border-white/10 pb-3.5"
    >
      <div>
        {eyebrow && <EyebrowLabel accent={accent}>{eyebrow}</EyebrowLabel>}
        <h1 className="relative mt-1 font-['Space_Grotesk',sans-serif] text-2xl leading-[1.08] font-medium tracking-[-0.025em] text-white sm:text-[30px]">
          <span className={decoding ? "opacity-0" : undefined}>{title}</span>
          {decoding && (
            <span aria-hidden="true" className="pointer-events-none absolute inset-0 select-none">
              {decoded}
            </span>
          )}
        </h1>
        {description && (
          <p className="mt-1 max-w-[68ch] text-[13px] leading-[1.5] text-zinc-400">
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

function CardOrnament(_props: { accent?: boolean }) {
  return null;
}

export function SurfaceCard({
  children,
  className = "",
  asMotion = true,
  interactive = false,
  accent = false,
  surface = "default",
  onClick,
  ...rest
}: {
  children: ReactNode;
  className?: string;
  asMotion?: boolean;
  interactive?: boolean;
  accent?: boolean;
  surface?: "default" | "deep";
  onClick?: () => void;
  "aria-label"?: string;
}) {
  const isClickable = interactive || typeof onClick === "function";
  const surfaceBg =
    surface === "deep"
      ? "bg-[rgba(8,9,11,0.88)] hover:bg-[rgba(14,16,19,0.90)]"
      : "bg-[rgba(37,40,43,0.76)] hover:bg-[rgba(48,51,55,0.78)]";
  const baseClass = `group relative block rounded-lg border border-[rgba(210,215,220,0.20)] ${surfaceBg} backdrop-blur-sm p-4 transition-[border-color,background-color] duration-200 ${
    accent
      ? "hover:border-[#DCEDFF]/40"
      : "hover:border-[rgba(210,215,220,0.34)]"
  } ${
    isClickable
      ? accent
        ? "cursor-pointer text-left hover:border-[#DCEDFF]/60 focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF]"
        : "cursor-pointer text-left hover:border-[rgba(210,215,220,0.5)] focus-visible:outline focus-visible:outline-1 focus-visible:outline-white"
      : ""
  } ${className}`;

  const style = undefined;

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
        <CardOrnament accent={accent} />
        {children}
      </motion.button>
    );
  }

  if (!asMotion) {
    return (
      <div onPointerMove={updatePointerSpotlight} style={style} className={baseClass} {...rest}>
        <CardOrnament accent={accent} />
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
      <CardOrnament accent={accent} />
      {children}
    </motion.article>
  );
}

function AnimatedScrollSection({
  children,
  className,
  "aria-label": ariaLabel,
}: {
  children: ReactNode;
  className: string;
  "aria-label"?: string;
}) {
  const ref = useRef<HTMLElement | null>(null);
  const { scrollYProgress } = useScroll({
    target: ref,
    offset: ["start end", "end start"],
  });
  const scrollOpacity = useTransform(scrollYProgress, [0, 0.14, 0.86, 1], [0.42, 1, 1, 0.42]);

  return (
    <motion.section
      ref={ref}
      aria-label={ariaLabel}
      style={{ opacity: scrollOpacity }}
      initial={{ y: 18 }}
      whileInView={{ y: 0 }}
      viewport={{ once: true, amount: 0.12 }}
      transition={{ duration: 0.5, ease: EASE }}
      className={className}
    >
      {children}
    </motion.section>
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
  const reduced = useReducedMotion();
  const canAnimate = typeof IntersectionObserver !== "undefined" && !reduced;

  if (!canAnimate) {
    return (
      <section aria-label={ariaLabel} className={className}>
        {children}
      </section>
    );
  }
  return (
    <AnimatedScrollSection aria-label={ariaLabel} className={className}>
      {children}
    </AnimatedScrollSection>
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
  accent = false,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { accent?: boolean }) {
  return (
    <button
      {...props}
      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-[rgba(210,215,220,0.24)] bg-[rgba(48,51,55,0.62)] px-3 py-1.5 font-['IBM_Plex_Mono',monospace] text-[11.5px] font-medium text-[#F1F2F3] transition-colors ${
        accent
          ? "hover:border-[#DCEDFF]/70 hover:bg-[rgba(65,68,72,0.78)] hover:text-[#DCEDFF] focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF]"
          : "hover:border-[rgba(210,215,220,0.5)] hover:bg-[rgba(65,68,72,0.70)] focus-visible:outline focus-visible:outline-1 focus-visible:outline-white"
      } disabled:cursor-not-allowed disabled:opacity-50 ${className}`}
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
    <div className={`overflow-x-auto rounded-lg border border-[rgba(210,215,220,0.20)] bg-[rgba(37,40,43,0.76)] backdrop-blur-sm ${className}`}>
      <table className="w-full border-collapse text-left font-['IBM_Plex_Sans',system-ui,sans-serif] text-xs">
        <thead>
          <tr className="border-b border-[rgba(210,215,220,0.20)] bg-[rgba(48,51,55,0.62)] font-['IBM_Plex_Mono',monospace] text-[10.5px] font-medium tracking-[0.04em] text-[#B2B5BA]">
            {headers.map((h) => (
              <th key={h} className="px-3.5 py-2">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[rgba(210,215,220,0.12)] text-[#F1F2F3] tabular-nums">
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
