import type { ReactNode } from "react";
import { motion } from "framer-motion";
import {
  EyebrowLabel,
  FlowChain,
  INNER_STAGGER_CONTAINER,
  ScrollRevealSection,
  SectionHead,
  SurfaceCard,
} from "../components/ui/InnerPagePrimitives";
import { CONSTELLATION_SERVICES } from "../types/constellation";

const PRIORITY_LABEL: Record<string, string> = {
  critical: "Critical priority",
  normal: "Normal priority",
  background: "Background priority",
};

const FEEDBACK_LOOP = [
  {
    step: "01",
    name: "Observe",
    detail:
      "Monitoring collects real gateway and service conditions. It does not choose policy.",
  },
  {
    step: "02",
    name: "Predict",
    detail:
      "The model estimates near-term degradation risk. It does not change policy.",
  },
  {
    step: "03",
    name: "Decide",
    detail:
      "A separate controller judges whether a limited change is appropriate. It does not forward requests.",
  },
  {
    step: "04",
    name: "Enforce",
    detail:
      "The gateway routes requests and applies the active rate limits and queueing.",
  },
  {
    step: "05",
    name: "Evaluate",
    detail:
      "Metrics and experiment records show what happened after the change.",
  },
] as const;

const PROBLEM_CARDS = [
  {
    title: "Fixed limits stay put",
    detail: "The same policy applies whether a service is comfortable or struggling.",
  },
  {
    title: "One service, wider effect",
    detail:
      "Requests waiting for a slow service can occupy shared queue space and affect other request processing.",
  },
  {
    title: "Late signals",
    detail: "By the time errors appear, users may already be waiting.",
  },
] as const;

const PREDICTIVE_POINTS = [
  {
    title: "Measured",
    detail: "Processor use, response time, request rate, error rate and queue depth.",
  },
  {
    title: "Predicted",
    detail: "An estimate of degradation risk. It is not a guarantee or a failure time.",
  },
  {
    title: "Unavailable",
    detail: "A missing or failed prediction is shown as such, never as low risk.",
  },
  {
    title: "Applied",
    detail: "Only the gateway’s active policy shows what is actually enforced.",
  },
] as const;

const CONTROL_CARDS = [
  {
    title: "Bounded reduction",
    detail: "Limits can be lowered in a controlled way and stay inside policy bounds.",
  },
  {
    title: "Cooldown and hold",
    detail: "A cooldown separates changes. With invalid or missing inputs, the policy is held.",
  },
  {
    title: "Gradual recovery",
    detail: "When risk stays low, limits move back step by step.",
  },
] as const;

const EVIDENCE_CARDS = [
  {
    title: "Metrics",
    detail: "Service and gateway measurements over each run.",
  },
  {
    title: "Request outcomes",
    detail: "What was admitted, queued, rejected or failed.",
  },
  {
    title: "History and comparison",
    detail: "Past runs side by side, with incomplete evidence marked.",
  },
] as const;

function StaggerGrid({
  children,
  className,
}: {
  children: ReactNode;
  className: string;
}) {
  const canAnimate = typeof IntersectionObserver !== "undefined";
  if (!canAnimate) {
    return <div className={className}>{children}</div>;
  }
  return (
    <motion.div
      variants={INNER_STAGGER_CONTAINER}
      initial="hidden"
      whileInView="visible"
      viewport={{ once: true, amount: 0.12 }}
      className={className}
    >
      {children}
    </motion.div>
  );
}

export interface OverviewPageProps {
  onNavigate?: (href: string) => void;
}

export function OverviewPage({ onNavigate }: OverviewPageProps = {}) {
  return (
    <div
      id="ov"
      aria-label="SentinelFlow Overview"
      className="relative z-10 mx-auto max-w-[1180px] px-6 pb-28 font-['IBM_Plex_Sans',system-ui,sans-serif] text-[15px] leading-[1.65] text-zinc-200"
    >
      {/* Hero Lead-In */}
      <header className="max-w-[760px] pt-[12vh] pb-[6vh]">
        <EyebrowLabel>SentinelFlow</EyebrowLabel>
        <h1 className="mt-3 font-['Space_Grotesk',sans-serif] text-[38px] leading-[1.12] font-medium tracking-[-0.02em] text-white sm:text-[56px]">
          Traffic changes.
          <br />
          The gateway pays attention.
        </h1>
        <p className="mt-4 max-w-[65ch] text-base leading-[1.65] text-zinc-400">
          An academic prototype of an adaptive API gateway for five simulated
          microservices. It applies rate limits and priority queueing, watches
          service conditions and estimates the risk of degradation.
        </p>
      </header>

      {/* 01 · The Problem */}
      <ScrollRevealSection aria-label="The Problem" className="pt-20">
        <SectionHead
          eyebrow="01 · The problem"
          title="When traffic outruns a fixed limit"
          summary="A limit chosen for calm conditions may not suit a burst or a long overload. Not every burst causes a failure, but pressure can build in stages."
        />
        <div className="mb-8 space-y-3 text-[15px] leading-[1.7] text-zinc-300">
          <p className="max-w-[65ch]">
            Static token buckets treat every request interval identically, even as
            downstream latency climbs or queue space fills. Because the five
            simulated services share a bounded global priority queue, slowness in
            one dependency can tie up shared admission capacity before errors
            become obvious.
          </p>
        </div>
        <FlowChain
          steps={[
            "Burst or sustained load",
            "Queue builds up",
            "Latency rises",
            "Errors increase",
          ]}
          className="mb-7"
        />
        <StaggerGrid className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
          {PROBLEM_CARDS.map((card) => (
            <SurfaceCard key={card.title}>
              <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                {card.title}
              </h3>
              <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                {card.detail}
              </p>
            </SurfaceCard>
          ))}
        </StaggerGrid>
      </ScrollRevealSection>

      {/* 02 · The Feedback Loop */}
      <ScrollRevealSection aria-label="The Feedback Loop" className="pt-24">
        <SectionHead
          eyebrow="02 · The feedback loop"
          title="Observe. Predict. Decide. Enforce. Evaluate."
          summary="Each stage has one job, so it is always clear who measured, who estimated, who decided and who applied."
        />
        <StaggerGrid className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3.5">
          {FEEDBACK_LOOP.map((item) => (
            <SurfaceCard key={item.step}>
              <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.2em] text-zinc-400 uppercase">
                {item.step}
              </span>
              <h3 className="mt-2 font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                {item.name}
              </h3>
              <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                {item.detail}
              </p>
            </SurfaceCard>
          ))}
        </StaggerGrid>
      </ScrollRevealSection>

      {/* 03 · Architecture: Gateway to Five Services */}
      <ScrollRevealSection aria-label="Architecture" className="pt-24">
        <SectionHead
          eyebrow="03 · Architecture"
          title="One entry point, five services"
          summary="Every request enters the gateway, which finds the target service and enforces its current policy."
        />
        <div className="grid grid-cols-1 items-center gap-8 md:grid-cols-[1fr_1.3fr] md:gap-14">
          <div className="space-y-4">
            <SurfaceCard asMotion={false}>
              <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                API Gateway
              </h3>
              <p className="mt-2 font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400">
                Route · limit · queue
              </p>
              <p className="mt-3 max-w-[65ch] text-sm leading-relaxed text-zinc-400">
                Resolves each route through the service registry, checks the
                service token bucket, and admits excess requests to the bounded
                priority queue when capacity permits.
              </p>
            </SurfaceCard>
          </div>

          <StaggerGrid className="grid gap-2.5">
            {CONSTELLATION_SERVICES.map((svc) => (
              <div key={svc.id} className="relative flex items-center">
                <span
                  aria-hidden="true"
                  className="hidden h-[1px] w-12 shrink-0 bg-white/25 md:block"
                />
                <SurfaceCard
                  onClick={() => onNavigate?.("/services")}
                  aria-label={`Open Services for ${svc.displayName}`}
                  className="w-full py-4"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-2 pr-8">
                    <h3 className="font-['Space_Grotesk',sans-serif] text-lg font-medium text-white">
                      {svc.displayName}
                    </h3>
                    <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-300 tabular-nums">
                      {svc.baselineRps} RPS baseline
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-zinc-400">
                    {PRIORITY_LABEL[svc.priority] ?? svc.priority}
                  </p>
                </SurfaceCard>
              </div>
            ))}
          </StaggerGrid>
        </div>
      </ScrollRevealSection>

      {/* 04 · Predictive Intelligence */}
      <ScrollRevealSection aria-label="Predictive Intelligence" className="pt-24">
        <SectionHead
          eyebrow="04 · Predictive intelligence"
          title="A risk estimate, not a command"
          summary="The model reads observed conditions and estimates the risk of degradation in the near term. The estimate informs the controller and never changes a limit itself."
        />
        <div className="mb-8 space-y-3 text-[15px] leading-[1.7] text-zinc-300">
          <p className="max-w-[65ch]">
            Monitoring records CPU utilization, p95 latency, throughput, error
            ratio and queue depth without altering traffic policy. When samples
            are missing or stale, the predictor reports an unavailable state
            rather than substituting zero values.
          </p>
        </div>
        <StaggerGrid className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
          {PREDICTIVE_POINTS.map((item) => (
            <SurfaceCard key={item.title}>
              <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                {item.title}
              </h3>
              <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                {item.detail}
              </p>
            </SurfaceCard>
          ))}
        </StaggerGrid>
      </ScrollRevealSection>

      {/* 05 · Adaptive Control */}
      <ScrollRevealSection aria-label="Adaptive Control" className="pt-24">
        <SectionHead
          eyebrow="05 · Adaptive control"
          title="Change carefully, recover gradually"
          summary="The controller proposes bounded changes. The gateway validates them and remains responsible for enforcement."
        />
        <div className="mb-6 space-y-3 text-[15px] leading-[1.7] text-zinc-300">
          <p className="max-w-[65ch]">
            Because a proposal is distinct from an applied policy, the gateway
            remains the single enforcement boundary. Unacknowledged, rejected or
            failed proposals never count as completed changes.
          </p>
        </div>
        <FlowChain
          steps={["Proposed", "Validated", "Applied, rejected or failed"]}
          className="mb-7"
        />
        <StaggerGrid className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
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
        </StaggerGrid>
      </ScrollRevealSection>

      {/* 06 · Evaluation & Evidence */}
      <ScrollRevealSection aria-label="Evaluation and Evidence" className="pt-24">
        <SectionHead
          eyebrow="06 · Evidence"
          title="Compare, then conclude"
          summary="Fixed and adaptive modes are run on compatible traffic scenarios. No improvement is claimed without recorded evidence."
        />
        <FlowChain
          steps={[
            "Normal",
            "Ramp-up",
            "Burst",
            "Sustained",
            "Degradation",
            "Recovery",
          ]}
          className="mb-7"
        />
        <StaggerGrid className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
          {EVIDENCE_CARDS.map((card) => (
            <SurfaceCard key={card.title}>
              <h3 className="font-['Space_Grotesk',sans-serif] text-xl font-medium text-white">
                {card.title}
              </h3>
              <p className="mt-2.5 text-sm leading-relaxed text-zinc-400">
                {card.detail}
              </p>
            </SurfaceCard>
          ))}
        </StaggerGrid>
      </ScrollRevealSection>
    </div>
  );
}
