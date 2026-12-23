import { ArrowUp } from "lucide-react";
import { ScrollStorytelling } from "../components/ScrollStorytelling";
import { Sidebar, useSidebarSessionState } from "../components/Sidebar";

const CORE_PILLARS = [
  {
    index: "01",
    title: "Observe",
    heading: "Intelligent API traffic management.",
    detail:
      "Deterministic per-service Token Buckets and a bounded global priority queue coordinate admission without database latency on the request path.",
  },
  {
    index: "02",
    title: "Predict",
    heading: "Predictive infrastructure.",
    detail:
      "Calibrated ML risk estimates evaluate near-term degradation signals separately from policy enforcement and bounded adaptive rate-limit control.",
  },
  {
    index: "03",
    title: "Enforce & Evaluate",
    heading: "Real-time monitoring.",
    detail:
      "One-second rolling-window telemetry, auditable control events, and repeatable fixed-versus-adaptive experiment evidence.",
  },
] as const;

export interface OverviewPageProps {
  onNavigate?: (href: string) => void;
}

export function OverviewPage({ onNavigate }: OverviewPageProps = {}) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();

  const handleExplore = () => {
    const target = document.getElementById("platform-overview");
    target?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const handleBackToTop = () => {
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <div className="min-h-screen bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="overview"
        onNavigateTo={onNavigate}
      />

      <main
        className={`transition-[padding] duration-300 ease-out ${
          sidebarExpanded ? "lg:pl-[244px]" : "lg:pl-[72px]"
        }`}
      >
        <ScrollStorytelling onExplore={handleExplore} />

        {/* Clean, minimal destination for the Explore SentinelFlow CTA */}
        <section
          id="platform-overview"
          aria-label="SentinelFlow Core Loop"
          className="border-t border-white/10 bg-[#071318] px-6 py-24 sm:px-10 md:px-14 lg:py-32"
        >
          <div className="mx-auto max-w-5xl">
            <div className="flex flex-col justify-between gap-6 border-b border-white/10 pb-12 md:flex-row md:items-end">
              <div>
                <p className="text-[11px] font-medium tracking-[0.24em] text-[#00D6FF] uppercase">
                  Architecture Overview
                </p>
                <h2 className="mt-3 text-3xl font-semibold tracking-[-0.03em] text-white sm:text-4xl">
                  Observe. Predict. Decide. Enforce. Evaluate.
                </h2>
              </div>
              <p className="max-w-md text-sm leading-relaxed text-white/65">
                Designed with strict layer separation so monitoring, prediction,
                policy decisions, and gateway enforcement stay verifiable.
              </p>
            </div>

            <div className="mt-12 grid gap-8 md:grid-cols-3">
              {CORE_PILLARS.map((pillar) => (
                <article
                  key={pillar.index}
                  className="flex flex-col justify-between rounded-2xl border border-white/10 bg-white/[0.015] p-7 transition-colors duration-200 hover:border-white/20"
                >
                  <div>
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium tracking-[0.2em] text-[#00D6FF] uppercase">
                        {pillar.index} · {pillar.title}
                      </span>
                    </div>
                    <h3 className="mt-4 text-xl font-semibold tracking-[-0.02em] text-white">
                      {pillar.heading}
                    </h3>
                    <p className="mt-3 text-sm leading-relaxed text-white/65">
                      {pillar.detail}
                    </p>
                  </div>
                </article>
              ))}
            </div>

            <div className="mt-14 flex flex-wrap items-center justify-between gap-4 border-t border-white/10 pt-8">
              <p className="text-xs tracking-[0.12em] text-white/45 uppercase">
                SentinelFlow · Microservice API Rate Limiter &amp; Failure Predictor
              </p>
              <button
                type="button"
                onClick={handleBackToTop}
                className="inline-flex items-center gap-2 rounded-full border border-white/15 px-4 py-2 text-xs font-medium tracking-[0.06em] text-white/80 transition-colors hover:border-[#00D6FF]/50 hover:text-white"
              >
                <ArrowUp className="h-3.5 w-3.5 text-[#00D6FF]" />
                <span>Replay Sphere Sequence</span>
              </button>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
