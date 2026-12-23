import { useEffect, useRef, useState } from "react";
import {
  AnimatePresence,
  motion,
  useMotionValueEvent,
  useReducedMotion,
  useScroll,
  useTransform,
} from "framer-motion";
import { FinalCallToAction } from "./FinalCallToAction";
import { SphereCanvas } from "./SphereCanvas";
import { StoryHeadline } from "./StoryHeadline";

export type HeroStage = "stage1" | "stage2" | "stage3" | "gap" | "final";

// Non-overlapping scroll ranges tuned to the 200-frame sphere sequence:
// [0.00, 0.16) (frames 001-032): Assembled sphere -> opening
// [0.16, 0.43) (frames 032-086): Disassembly -> 5 service conduits emerging
// [0.43, 0.74) (frames 086-148): Fully exploded operational composition
// [0.74, 0.83) (frames 148-166): Reassembly breath (no overlay text)
// [0.83, 1.00] (frames 166-200): Final reassembled sphere + CTA
export function getHeroStageForProgress(progress: number): HeroStage {
  if (!Number.isFinite(progress) || progress < 0.16) return "stage1";
  if (progress < 0.43) return "stage2";
  if (progress < 0.74) return "stage3";
  if (progress < 0.83) return "gap";
  return "final";
}

interface ScrollStorytellingProps {
  onExplore: () => void;
}

export function ScrollStorytelling({ onExplore }: ScrollStorytellingProps) {
  const containerRef = useRef<HTMLElement | null>(null);
  const prefersReducedMotion = Boolean(useReducedMotion());

  const { scrollYProgress } = useScroll({
    target: containerRef,
    offset: ["start start", "end end"],
  });

  const [activeStage, setActiveStage] = useState<HeroStage>(() =>
    getHeroStageForProgress(scrollYProgress.get()),
  );

  // Sync stage immediately after hydration/layout in case scroll starts mid-page.
  useEffect(() => {
    const initialStage = getHeroStageForProgress(scrollYProgress.get());
    setActiveStage((prev) => (prev === initialStage ? prev : initialStage));
  }, [scrollYProgress]);

  useMotionValueEvent(scrollYProgress, "change", (latest) => {
    const nextStage = getHeroStageForProgress(latest);
    setActiveStage((prev) => (prev === nextStage ? prev : nextStage));
  });

  const hintOpacity = useTransform(scrollYProgress, [0, 0.05], [1, 0]);
  const progressBarScaleY = useTransform(scrollYProgress, [0, 1], [0.02, 1]);

  if (prefersReducedMotion) {
    return (
      <section
        id="hero-overview"
        aria-label="SentinelFlow Overview Hero"
        className="relative min-h-screen bg-[#071318] px-6 pt-20 pb-16 sm:px-10 md:px-14"
      >
        <div className="mx-auto flex max-w-5xl flex-col items-center text-center">
          <p className="mb-3 text-[11px] font-medium tracking-[0.24em] text-[#00D6FF] uppercase">
            SentinelFlow Gateway
          </p>
          <h1 className="text-4xl leading-[1.05] font-semibold tracking-[-0.035em] text-white sm:text-5xl">
            Control complexity. Enable intelligence.
          </h1>
          <p className="mt-4 max-w-2xl text-base leading-relaxed text-white/65">
            SentinelFlow brings intelligent traffic management, predictive infrastructure,
            and real-time visibility together.
          </p>

          <div className="mt-8 aspect-[848/480] w-full max-w-3xl overflow-hidden rounded-2xl border border-white/10">
            <SphereCanvas progress={scrollYProgress} reducedMotion />
          </div>

          <div className="mt-10 grid w-full max-w-4xl gap-6 text-left md:grid-cols-3">
            <div className="rounded-xl border border-white/10 p-5">
              <p className="text-[11px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
                01
              </p>
              <h2 className="mt-2 text-lg font-semibold tracking-[-0.02em] text-white">
                Intelligent API traffic management.
              </h2>
            </div>
            <div className="rounded-xl border border-white/10 p-5">
              <p className="text-[11px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
                02
              </p>
              <h2 className="mt-2 text-lg font-semibold tracking-[-0.02em] text-white">
                Predictive infrastructure.
              </h2>
            </div>
            <div className="rounded-xl border border-white/10 p-5">
              <p className="text-[11px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
                03
              </p>
              <h2 className="mt-2 text-lg font-semibold tracking-[-0.02em] text-white">
                Real-time monitoring.
              </h2>
            </div>
          </div>

          <button
            type="button"
            onClick={onExplore}
            className="mt-8 rounded-full border border-[#00D6FF]/40 bg-[#0050FF] px-7 py-3.5 text-sm font-medium text-white hover:bg-[#0050FF]/90"
          >
            Explore SentinelFlow
          </button>
        </div>
      </section>
    );
  }

  return (
    <section
      id="hero-overview"
      ref={containerRef}
      aria-label="SentinelFlow Scroll Storytelling Hero"
      className="relative h-[420vh] bg-[#071318]"
    >
      <div className="sticky top-0 h-screen w-full overflow-hidden bg-[#071318] pt-14 lg:pt-0">
        <SphereCanvas progress={scrollYProgress} reducedMotion={false} />

        {/* Single active storytelling slide — AnimatePresence mode="wait" guarantees no overlap */}
        <AnimatePresence mode="wait" initial={false}>
          {activeStage === "stage1" && (
            <StoryHeadline
              key="stage1"
              eyebrow="01 · Rate Limiting & Admission"
              title="Intelligent API traffic management."
              description="Per-service token buckets and priority-aware queuing protect critical workloads under sudden load."
              align="center"
            />
          )}

          {activeStage === "stage2" && (
            <StoryHeadline
              key="stage2"
              eyebrow="02 · Near-Term Risk Estimation"
              title="Predictive infrastructure."
              description="Continuous telemetry feeds calibrated classifiers to anticipate service degradation before cascading failures."
              align="left"
            />
          )}

          {activeStage === "stage3" && (
            <StoryHeadline
              key="stage3"
              eyebrow="03 · Continuous Observability"
              title="Real-time monitoring."
              description="One-second sampling across gateway and microservices keeps latency, throughput, and queue depth verifiable."
              align="left"
            />
          )}

          {activeStage === "final" && (
            <FinalCallToAction key="final" onExplore={onExplore} />
          )}
        </AnimatePresence>

        {/* Restrained initial scroll cue (stage 1 only) */}
        {activeStage === "stage1" && (
          <motion.div
            style={{ opacity: hintOpacity }}
            aria-hidden="true"
            className="pointer-events-none absolute bottom-12 left-1/2 z-20 flex -translate-x-1/2 flex-col items-center gap-2"
          >
            <span className="text-[11px] font-medium tracking-[0.22em] text-white/55 uppercase">
              Scroll to explore
            </span>
            <span className="h-5 w-[1px] bg-gradient-to-b from-[#00D6FF] to-transparent" />
          </motion.div>
        )}

        {/* Minimal vertical scroll-progress rail on desktop */}
        <div
          aria-hidden="true"
          className="pointer-events-none fixed top-1/2 right-5 z-30 hidden h-28 w-[2px] -translate-y-1/2 overflow-hidden rounded-full bg-white/10 md:block"
        >
          <motion.div
            style={{ scaleY: progressBarScaleY, transformOrigin: "top" }}
            className="h-full w-full bg-[#00D6FF]"
          />
        </div>
      </div>
    </section>
  );
}
