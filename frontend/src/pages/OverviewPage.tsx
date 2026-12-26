import { useRef } from "react";
import { ArrowUp, ArrowUpRight } from "lucide-react";
import { motion, useReducedMotion, useScroll, useTransform } from "framer-motion";
import {
  ActionButton,
  EyebrowLabel,
  INNER_STAGGER_CONTAINER,
  ScrollRevealSection,
  SurfaceCard,
  WordReveal,
} from "../components/ui/InnerPagePrimitives";
import { CONSTELLATION_SERVICES } from "../types/constellation";

const PRIORITY_LABEL: Record<string, string> = {
  critical: "Critical priority",
  normal: "Normal priority",
  background: "Background priority",
};

const RESPONSE_STAGES = [
  {
    name: "Watch",
    sentence: "Tracks live request rate, response time, processor load, errors and queue depth across every service.",
  },
  {
    name: "Anticipate",
    sentence: "Estimates near-term degradation risk from recent conditions without altering traffic on its own.",
  },
  {
    name: "Adjust",
    sentence: "Lowers rate limits within configured bounds when risk rises, keeping critical paths responsive.",
  },
  {
    name: "Recover",
    sentence: "Raises limits step by step once conditions settle, rather than snapping back all at once.",
  },
] as const;

const SURGE_STAGES = [
  {
    step: "01",
    title: "Requests climb",
    detail: "Incoming traffic accelerates beyond steady-state demand.",
    level: 40,
  },
  {
    step: "02",
    title: "Queues grow",
    detail: "Requests wait in the priority queue as downstream capacity fills.",
    level: 68,
  },
  {
    step: "03",
    title: "Risk rises",
    detail: "Rising latency and queue depth signal growing degradation risk.",
    level: 88,
  },
  {
    step: "04",
    title: "Limits tighten",
    detail: "The gateway steps down rate limits within bounds to protect active services.",
    level: 52,
  },
  {
    step: "05",
    title: "Limits ease back",
    detail: "As pressure clears, limits gradually return toward baseline.",
    level: 26,
  },
] as const;

const CONTROL_CARDS = [
  {
    title: "Bounded changes",
    detail:
      "Every rate adjustment stays inside explicit minimum and maximum limits with cooldown intervals between changes.",
  },
  {
    title: "Recorded history",
    detail:
      "Proposals, validations, applied limits, and experiment metrics are logged so every decision can be inspected.",
  },
  {
    title: "No guessing when data is missing",
    detail:
      "When telemetry is unavailable or stale, SentinelFlow holds the current policy rather than inventing values.",
  },
] as const;

export interface OverviewPageProps {
  onNavigate?: (href: string) => void;
}

function AnimatedSurgePulse() {
  const trackRef = useRef<HTMLDivElement | null>(null);
  const { scrollYProgress } = useScroll({
    target: trackRef,
    offset: ["start 85%", "end 20%"],
  });
  const pulseLeft = useTransform(scrollYProgress, [0, 1], ["4%", "92%"]);

  return (
    <div
      ref={trackRef}
      className="relative mt-7 hidden h-2 overflow-hidden rounded-full bg-white/10 sm:block"
      aria-hidden="true"
    >
      <motion.span
        style={{ left: pulseLeft }}
        className="absolute top-0 h-full w-24 -translate-x-1/2 rounded-full bg-gradient-to-r from-transparent via-white to-transparent shadow-[0_0_16px_#ffffff]"
      />
    </div>
  );
}

export function OverviewPage({ onNavigate }: OverviewPageProps = {}) {
  const reduced = useReducedMotion();
  const canAnimate = typeof IntersectionObserver !== "undefined" && !reduced;

  const scrollToTop = () => {
    if (typeof window === "undefined") return;
    const prefersReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: prefersReduced ? "auto" : "smooth" });
  };

  return (
    <div
      id="ov"
      aria-label="SentinelFlow Overview"
      className="relative z-10 mx-auto max-w-[1180px] px-4 pb-20 font-['IBM_Plex_Sans',system-ui,sans-serif] text-[15px] leading-[1.65] text-zinc-200 sm:px-6"
    >
      {/* 1. Opening */}
      <header className="max-w-[780px] pt-[12vh] pb-[8vh]">
        <EyebrowLabel>SentinelFlow</EyebrowLabel>
        <h1 className="mt-3 font-['Space_Grotesk',sans-serif] text-[34px] leading-[1.1] font-medium tracking-[-0.025em] text-white sm:text-[54px]">
          <WordReveal text="Traffic spikes shouldn't take your services down." />
        </h1>
        <p className="mt-5 max-w-[62ch] text-base leading-[1.7] text-zinc-300 sm:text-lg">
          SentinelFlow is an API gateway that watches your services, anticipates
          trouble and adjusts limits before pressure builds further.
        </p>
      </header>

      {/* 2. Problem — large short editorial statement */}
      <ScrollRevealSection aria-label="The Problem" className="border-t border-white/10 pt-16 pb-16">
        <EyebrowLabel>The problem</EyebrowLabel>
        <p className="mt-4 max-w-[30ch] font-['Space_Grotesk',sans-serif] text-2xl leading-[1.28] font-medium tracking-[-0.02em] text-white sm:text-4xl">
          A fixed limit can&apos;t tell a calm hour from an overloaded one, and by
          the time errors appear, users are already waiting.
        </p>
      </ScrollRevealSection>

      {/* 3. How it responds — Watch -> Anticipate -> Adjust -> Recover as one connected line */}
      <ScrollRevealSection aria-label="How It Responds" className="border-t border-white/10 pt-16 pb-16">
        <EyebrowLabel>How it responds</EyebrowLabel>
        <h2 className="mt-2.5 font-['Space_Grotesk',sans-serif] text-[26px] leading-[1.15] font-medium tracking-[-0.02em] text-white sm:text-[36px]">
          <WordReveal text="Watch, anticipate, adjust, recover." />
        </h2>

        <div className="relative mt-10">
          {/* Self-drawing horizontal connector line on desktop */}
          {canAnimate ? (
            <motion.div
              aria-hidden="true"
              initial={{ scaleX: 0 }}
              whileInView={{ scaleX: 1 }}
              viewport={{ once: true, amount: 0.3 }}
              transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
              style={{ transformOrigin: "left" }}
              className="pointer-events-none absolute top-3.5 right-6 left-6 hidden h-[1px] bg-gradient-to-r from-white/30 via-white/60 to-white/25 lg:block"
            />
          ) : (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute top-3.5 right-6 left-6 hidden h-[1px] bg-gradient-to-r from-white/30 via-white/60 to-white/25 lg:block"
            />
          )}
          <ol className="grid grid-cols-1 gap-8 lg:grid-cols-4 lg:gap-6">
            {RESPONSE_STAGES.map((stage, index) => (
              <li key={stage.name} className="relative min-w-0 pl-7 lg:pl-0 lg:pt-8">
                {/* Vertical connector on mobile/tablet */}
                {index < RESPONSE_STAGES.length - 1 && (
                  <span
                    aria-hidden="true"
                    className="absolute top-5 bottom-[-2rem] left-[11px] w-[1px] bg-white/20 lg:hidden"
                  />
                )}
                <span
                  aria-hidden="true"
                  className="absolute top-1.5 left-1.5 h-3 w-3 rounded-full border border-white bg-black lg:top-2 lg:left-0"
                />
                <div className="flex items-baseline gap-2">
                  <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
                    0{index + 1}
                  </span>
                  <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                    {stage.name}
                  </h3>
                </div>
                <p className="mt-2 text-sm leading-relaxed text-zinc-400">
                  {stage.sentence}
                </p>
              </li>
            ))}
          </ol>
        </div>
      </ScrollRevealSection>

      {/* 4. During a surge — readable 5-stage illustration with travelling light pulse, no scroll-jacking */}
      <ScrollRevealSection aria-label="During a Surge" className="border-t border-white/10 pt-16 pb-16">
        <div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <EyebrowLabel>During a surge</EyebrowLabel>
              <h2 className="mt-2.5 font-['Space_Grotesk',sans-serif] text-[26px] leading-[1.15] font-medium tracking-[-0.02em] text-white sm:text-[36px]">
                <WordReveal text="How traffic pressure is absorbed" />
              </h2>
            </div>
            <span className="rounded-full border border-white/20 bg-black/70 px-3 py-1 font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.14em] text-zinc-300 uppercase">
              Illustration
            </span>
          </div>

          <p className="mt-3 max-w-[62ch] text-sm text-zinc-400">
            Each stage below shows how SentinelFlow responds across a demand spike
            without locking or hijacking page scroll.
          </p>

          {/* Light-pulse track across the 5 stages */}
          {canAnimate ? (
            <AnimatedSurgePulse />
          ) : (
            <div className="relative mt-7 hidden h-2 overflow-hidden rounded-full bg-white/10 sm:block" aria-hidden="true">
              <span className="block h-full w-full bg-white/25" />
            </div>
          )}

          <div className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(190px,1fr))] gap-4">
          {SURGE_STAGES.map((stage) => (
            <div
              key={stage.step}
              className="flex min-w-0 flex-col justify-between rounded-2xl border border-white/12 bg-[#0a0a0ce6] p-4"
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
                    {stage.step}
                  </span>
                  <span className="h-1.5 w-12 overflow-hidden rounded-full bg-white/10" aria-hidden="true">
                    <span
                      className="block h-full rounded-full bg-white/80"
                      style={{ width: `${stage.level}%` }}
                    />
                  </span>
                </div>
                <h3 className="mt-3 font-['Space_Grotesk',sans-serif] text-lg font-medium text-white">
                  {stage.title}
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                  {stage.detail}
                </p>
              </div>
            </div>
          ))}
          </div>
        </div>
      </ScrollRevealSection>

      {/* 5. What gets protected first — simple priority rows */}
      <ScrollRevealSection aria-label="What Gets Protected First" className="border-t border-white/10 pt-16 pb-16">
        <EyebrowLabel>What gets protected first</EyebrowLabel>
        <h2 className="mt-2.5 font-['Space_Grotesk',sans-serif] text-[26px] leading-[1.15] font-medium tracking-[-0.02em] text-white sm:text-[36px]">
          <WordReveal text="Priority order across five services" />
        </h2>
        <p className="mt-3 max-w-[62ch] text-sm text-zinc-400">
          When capacity tightens, critical services keep priority in the shared
          queue ahead of normal and background workloads. Select any service to
          inspect its live dashboard.
        </p>

        <ul className="mt-8 divide-y divide-white/12 border-y border-white/12">
          {CONSTELLATION_SERVICES.map((svc) => (
            <li key={svc.id}>
              <button
                type="button"
                onClick={() => onNavigate?.(`/services?service=${svc.id}`)}
                aria-label={`Open Services for ${svc.displayName}`}
                className="group flex w-full cursor-pointer flex-wrap items-center justify-between gap-3 px-2 py-4 text-left transition-colors hover:bg-white/[0.04] focus-visible:outline focus-visible:outline-1 focus-visible:outline-white sm:px-4"
              >
                <div className="min-w-0">
                  <span className="font-['Space_Grotesk',sans-serif] text-lg font-medium text-white">
                    {svc.displayName}
                  </span>
                  <span className="mt-0.5 block text-xs text-zinc-400">
                    {svc.responsibility}
                  </span>
                </div>
                <div className="flex items-center gap-4">
                  <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-300">
                    {PRIORITY_LABEL[svc.priority] ?? svc.priority}
                  </span>
                  <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400 tabular-nums">
                    {svc.baselineRps} RPS baseline
                  </span>
                  <ArrowUpRight
                    className="h-4 w-4 shrink-0 text-zinc-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-white"
                    aria-hidden="true"
                  />
                </div>
              </button>
            </li>
          ))}
        </ul>
      </ScrollRevealSection>

      {/* 6. You stay in control — three cards */}
      <ScrollRevealSection aria-label="You Stay in Control" className="border-t border-white/10 pt-16 pb-16">
        <EyebrowLabel>You stay in control</EyebrowLabel>
        <h2 className="mt-2.5 font-['Space_Grotesk',sans-serif] text-[26px] leading-[1.15] font-medium tracking-[-0.02em] text-white sm:text-[36px]">
          <WordReveal text="Predictable boundaries at every step" />
        </h2>

        {typeof IntersectionObserver !== "undefined" ? (
          <motion.div
            variants={INNER_STAGGER_CONTAINER}
            initial="hidden"
            whileInView="visible"
            viewport={{ once: true, amount: 0.12 }}
            className="mt-8 grid grid-cols-1 gap-4 md:grid-cols-3"
          >
            {CONTROL_CARDS.map((card) => (
              <SurfaceCard key={card.title}>
                <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                  {card.title}
                </h3>
                <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                  {card.detail}
                </p>
              </SurfaceCard>
            ))}
          </motion.div>
        ) : (
          <div className="mt-8 grid grid-cols-1 gap-4 md:grid-cols-3">
            {CONTROL_CARDS.map((card) => (
              <SurfaceCard key={card.title} asMotion={false}>
                <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                  {card.title}
                </h3>
                <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                  {card.detail}
                </p>
              </SurfaceCard>
            ))}
          </div>
        )}
      </ScrollRevealSection>

      {/* 7. Closing + 8. Footer line */}
      <ScrollRevealSection aria-label="Explore the Network" className="border-t border-white/10 pt-14">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <ActionButton type="button" onClick={scrollToTop}>
            <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Explore the network</span>
          </ActionButton>
          <p className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-500">
            Demonstration environment with simulated services.
          </p>
        </div>
      </ScrollRevealSection>
    </div>
  );
}
