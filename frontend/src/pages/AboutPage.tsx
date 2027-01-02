import { ArrowUpRight } from "lucide-react";
import { ActionButton } from "../components/ui/InnerPagePrimitives";

const SIGNALS = [
  { code: "01", name: "CPU utilisation", detail: "Simulated service compute load (0–100%)" },
  { code: "02", name: "Response latency", detail: "Trailing 10s p95 response time (ms)" },
  { code: "03", name: "Request throughput", detail: "Incoming requests per second (RPS)" },
  { code: "04", name: "Error rate", detail: "Failed request ratio (0–1)" },
  { code: "05", name: "Queue depth", detail: "Current gateway waiting requests" },
] as const;

const STAGES = [
  {
    index: "01",
    title: "Observe",
    status: "Active monitoring",
    body: "SentinelFlow collects service-level telemetry through its monitoring system—tracking CPU utilisation, response latency, requests per second, error rate, and queue depth to establish a clear picture of current service conditions.",
  },
  {
    index: "02",
    title: "Predict",
    status: "ML risk estimation",
    body: "The machine learning component analyses operational features to estimate the probability of near-term service degradation. Each probability can be interpreted against configured risk thresholds (0.30, 0.45, and 0.70).",
  },
  {
    index: "03",
    title: "Respond",
    status: "Planned / bounded control",
    body: "Prediction information is designed to support controlled traffic-management decisions through the gateway—grounded in defined limits, validation, and cooldown intervals. Automated live adaptive enforcement is not yet active.",
  },
] as const;

const SERVICES = [
  { name: "Identity", baseline: "80 RPS", priority: "Critical", role: "Authentication & verification" },
  { name: "Core API", baseline: "60 RPS", priority: "Critical", role: "Primary application paths" },
  { name: "Query", baseline: "100 RPS", priority: "Normal", role: "Read & data retrieval" },
  { name: "Worker", baseline: "30 RPS", priority: "Background", role: "Asynchronous task processing" },
  { name: "Heavy Compute", baseline: "20 RPS", priority: "Background", role: "CPU-intensive workloads" },
] as const;

const DIFFERENTIATORS = [
  {
    index: "01",
    title: "Service-aware monitoring",
    body: "Operational signals are observed at the individual service level rather than averaged across the entire system.",
  },
  {
    index: "02",
    title: "Predictive insight",
    body: "Machine learning is used to estimate degradation risk rather than waiting until a service is visibly unhealthy.",
  },
  {
    index: "03",
    title: "Controlled traffic management",
    body: "Gateway-level traffic decisions are designed around service conditions, configured thresholds, and explicit operational limits.",
  },
  {
    index: "04",
    title: "Experiment-driven evaluation",
    body: "Controlled experiments and historical evaluation provide a way to examine system behaviour and compare operational outcomes.",
  },
] as const;

export interface AboutPageProps {
  onNavigate?: (href: string) => void;
}

export function AboutPage({ onNavigate }: AboutPageProps = {}) {
  return (
    <div className="min-h-screen bg-transparent font-['Manrope',system-ui,sans-serif] text-[#F1F2F3]">
      <main className="mx-auto w-full max-w-[1280px] px-6 pt-6 pb-20 sm:px-12 lg:px-16">
        {/* SECTION 01 — INTRODUCTION */}
        <section aria-label="Introduction" className="min-h-[68dvh] flex flex-col justify-center pb-14">
          <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-[#858A91] uppercase">
            01 · Introduction
          </p>
          <h1 className="mt-4 max-w-[18ch] font-['Bricolage_Grotesque',sans-serif] text-[42px] leading-[1.02] font-medium tracking-[-0.03em] text-[#F1F2F3] sm:text-[62px]">
            Infrastructure should not wait for failure.
          </h1>
          <p className="mt-5 max-w-[34ch] font-['Bricolage_Grotesque',sans-serif] text-[20px] leading-[1.35] font-normal tracking-[-0.015em] text-[#DCEDFF] sm:text-[24px]">
            It should recognise the signals before performance breaks down.
          </p>
          <div className="mt-8 grid max-w-[720px] grid-cols-1 gap-4 text-[15.5px] leading-[1.7] text-[#B2B5BA]">
            <p>
              SentinelFlow is an adaptive API gateway designed to bring
              monitoring, machine learning-based degradation prediction, and
              controlled traffic management into one intelligent infrastructure
              system.
            </p>
            <p>
              Modern distributed applications depend on multiple services
              operating together. When one service experiences increasing load,
              rising latency, or growing queue pressure, the effects can spread
              across the system. SentinelFlow makes these conditions visible,
              identifies early warning signals, and provides a foundation for
              more responsive traffic management.
            </p>
          </div>
        </section>

        {/* SECTION 02 — THE CHALLENGE */}
        <section
          aria-label="The Challenge"
          className="grid grid-cols-1 gap-12 border-t border-[rgba(210,215,220,0.18)] py-16 lg:grid-cols-12 lg:gap-16"
        >
          <div className="lg:col-span-6">
            <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-[#858A91] uppercase">
              02 · The Challenge
            </p>
            <h2 className="mt-3 font-['Bricolage_Grotesque',sans-serif] text-[30px] leading-[1.1] font-medium tracking-[-0.025em] text-[#F1F2F3] sm:text-[40px]">
              When one service struggles, the entire system feels it.
            </h2>
            <p className="mt-5 max-w-[54ch] text-[15px] leading-[1.7] text-[#B2B5BA]">
              An API gateway receives and distributes incoming requests across
              backend services, yet service conditions are never constant. If
              operational signals are not monitored and interpreted properly,
              degradation can ripple across the wider application.
              SentinelFlow connects service-level telemetry with predictive
              analysis and gateway-level traffic management.
            </p>
          </div>
          <div className="lg:col-span-6 lg:self-end">
            <p className="mb-3 font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.12em] text-[#858A91] uppercase">
              Operational signals monitored
            </p>
            <ul className="divide-y divide-[rgba(210,215,220,0.15)] border-y border-[rgba(210,215,220,0.15)]">
              {SIGNALS.map((sig) => (
                <li key={sig.code} className="flex items-baseline justify-between gap-4 py-3.5">
                  <div className="flex items-baseline gap-3">
                    <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-[#DCEDFF]">
                      {sig.code}
                    </span>
                    <span className="text-[15px] font-medium text-[#F1F2F3]">
                      {sig.name}
                    </span>
                  </div>
                  <span className="hidden text-right font-['IBM_Plex_Mono',monospace] text-[11.5px] text-[#858A91] sm:inline">
                    {sig.detail}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* SECTION 03 — HOW SENTINELFLOW WORKS */}
        <section
          aria-label="How SentinelFlow Works"
          className="border-t border-[rgba(210,215,220,0.18)] py-16"
        >
          <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-[#858A91] uppercase">
            03 · How SentinelFlow Works
          </p>
          <h2 className="mt-3 max-w-[22ch] font-['Bricolage_Grotesque',sans-serif] text-[30px] leading-[1.1] font-medium tracking-[-0.025em] text-[#F1F2F3] sm:text-[42px]">
            From live signals to intelligent decisions.
          </h2>

          <div className="mt-12 grid grid-cols-1 gap-10 md:grid-cols-3 md:gap-8">
            {STAGES.map((stage, idx) => (
              <div key={stage.index} className="relative flex flex-col">
                <div className="flex items-center gap-3">
                  <span className="font-['Bricolage_Grotesque',sans-serif] text-[44px] leading-none font-normal text-[rgba(220,237,255,0.85)]">
                    {stage.index}
                  </span>
                  <span
                    aria-hidden="true"
                    className="h-[1px] flex-1 bg-gradient-to-r from-[rgba(220,237,255,0.45)] to-transparent"
                  />
                  {idx < STAGES.length - 1 && (
                    <span
                      aria-hidden="true"
                      className="hidden h-1.5 w-1.5 rounded-full bg-[#DCEDFF]/60 md:inline-block"
                    />
                  )}
                </div>
                <h3 className="mt-4 font-['Bricolage_Grotesque',sans-serif] text-2xl font-medium tracking-[-0.02em] text-[#F1F2F3]">
                  {stage.title}
                </h3>
                <span className="mt-1 font-['IBM_Plex_Mono',monospace] text-[11px] text-[#DCEDFF]/80">
                  {stage.status}
                </span>
                <p className="mt-3 text-[14.5px] leading-[1.68] text-[#B2B5BA]">
                  {stage.body}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* SECTION 04 — THE SYSTEM ARCHITECTURE */}
        <section
          aria-label="System Architecture"
          className="border-t border-[rgba(210,215,220,0.18)] py-16"
        >
          <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-[#858A91] uppercase">
            04 · System Architecture
          </p>
          <h2 className="mt-3 font-['Bricolage_Grotesque',sans-serif] text-[30px] leading-[1.1] font-medium tracking-[-0.025em] text-[#F1F2F3] sm:text-[40px]">
            One gateway. Five services. A connected system.
          </h2>
          <p className="mt-4 max-w-[64ch] text-[15px] leading-[1.7] text-[#B2B5BA]">
            SentinelFlow brings five distinct backend services under a shared
            API gateway and monitoring environment. Each service has its own
            operational profile, baseline rate limit, and priority level rather
            than being treated as one undifferentiated system.
          </p>

          <div className="mt-10 grid grid-cols-1 divide-y divide-[rgba(210,215,220,0.15)] border-y border-[rgba(210,215,220,0.15)] md:grid-cols-5 md:divide-x md:divide-y-0">
            {SERVICES.map((svc) => (
              <div key={svc.name} className="flex flex-col justify-between py-5 md:px-4 md:first:pl-0 md:last:pr-0">
                <div>
                  <span className="font-['IBM_Plex_Mono',monospace] text-[10.5px] text-[#858A91] uppercase">
                    {svc.priority}
                  </span>
                  <h3 className="mt-1.5 font-['Bricolage_Grotesque',sans-serif] text-lg font-medium text-[#F1F2F3]">
                    {svc.name}
                  </h3>
                  <p className="mt-1 text-[13px] leading-relaxed text-[#B2B5BA]">
                    {svc.role}
                  </p>
                </div>
                <p className="mt-4 font-['IBM_Plex_Mono',monospace] text-xs text-[#DCEDFF]">
                  {svc.baseline} baseline
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* SECTION 05 — WHAT MAKES SENTINELFLOW DIFFERENT */}
        <section
          aria-label="What Makes SentinelFlow Different"
          className="border-t border-[rgba(210,215,220,0.18)] py-16"
        >
          <p className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-[#858A91] uppercase">
            05 · Differentiation
          </p>
          <h2 className="mt-3 font-['Bricolage_Grotesque',sans-serif] text-[30px] leading-[1.1] font-medium tracking-[-0.025em] text-[#F1F2F3] sm:text-[40px]">
            Beyond monitoring. Towards anticipation.
          </h2>

          <div className="mt-10 grid grid-cols-1 gap-x-12 gap-y-8 md:grid-cols-2">
            {DIFFERENTIATORS.map((item) => (
              <div
                key={item.index}
                className="flex gap-4 border-t border-[rgba(210,215,220,0.14)] pt-5"
              >
                <span className="font-['IBM_Plex_Mono',monospace] text-xs text-[#DCEDFF]">
                  {item.index}
                </span>
                <div>
                  <h3 className="font-['Bricolage_Grotesque',sans-serif] text-xl font-medium text-[#F1F2F3]">
                    {item.title}
                  </h3>
                  <p className="mt-2 text-[14.5px] leading-[1.65] text-[#B2B5BA]">
                    {item.body}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Footer Navigation */}
        <div className="flex flex-wrap items-center gap-4 border-t border-[rgba(210,215,220,0.15)] pt-8">
          <ActionButton
            accent
            type="button"
            onClick={() => onNavigate?.("/services")}
          >
            <span>Enter platform</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </ActionButton>
          <ActionButton type="button" onClick={() => onNavigate?.("/")}>
            <span>Back to home</span>
          </ActionButton>
        </div>
      </main>
    </div>
  );
}
