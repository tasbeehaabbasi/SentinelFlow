import { Ban, CheckCircle2, Clock, HelpCircle, XCircle } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ControllerDecisionDto } from "../../types/controller";
import { EyebrowLabel, FlowChain, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatAction, formatRate, formatUtc } from "./controllerFormat";

interface LatestDecisionCardProps {
  decision: ControllerDecisionDto | null;
  apiAvailable: boolean;
}

export function LatestDecisionCard({ decision, apiAvailable }: LatestDecisionCardProps) {
  const service = decision
    ? CONSTELLATION_SERVICES.find(
        (item) => item.id === decision.serviceKey || item.backendServiceId === decision.serviceId,
      )
    : undefined;
  const hasDecision = decision !== null;
  const statusNorm = (decision?.status ?? "").toLowerCase();
  const OutcomeIcon =
    statusNorm === "applied"
      ? CheckCircle2
      : statusNorm === "rejected"
        ? Ban
        : statusNorm === "failed"
          ? XCircle
          : statusNorm === "proposed"
            ? Clock
            : HelpCircle;
  const outcomeLabel = statusNorm ? statusNorm.charAt(0).toUpperCase() + statusNorm.slice(1) : "—";
  const terminalStep =
    statusNorm === "applied"
      ? "Applied"
      : statusNorm === "rejected"
        ? "Rejected"
        : statusNorm === "failed"
          ? "Failed"
          : "Applied / Rejected / Failed";

  return (
    <SurfaceCard accent asMotion={false} aria-label="Latest Controller Decision" className="h-full">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <EyebrowLabel accent>Latest controller decision</EyebrowLabel>
        <span className="rounded-full border border-white/25 bg-white/10 px-3 py-1 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.12em] text-white uppercase">
          {hasDecision ? formatAction(decision.action) : "Awaiting controller integration"}
        </span>
      </div>

      <p
        data-testid="latest-decision-action"
        className={`mt-4 font-['Space_Grotesk',sans-serif] text-4xl font-semibold tracking-[-0.04em] sm:text-5xl ${
          hasDecision ? "text-white" : "text-white/35"
        }`}
      >
        {hasDecision ? formatAction(decision.action) : "—"}
      </p>
      <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-400">
        {hasDecision
          ? (decision.reason ?? "The controller returned a decision without a reason string.")
          : apiAvailable
            ? "No controller decision has been recorded yet."
            : "No decision is shown until the controller API confirms one. Experiment policy mode is not treated as a decision."}
      </p>

      <div className="mt-5 rounded-xl border border-white/10 bg-black/60 p-4">
        <p className="mb-3 font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.16em] text-zinc-400 uppercase">
          Decision enforcement flow
        </p>
        <FlowChain steps={["Proposed", "Validated", terminalStep]} />
      </div>

      <dl className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
        <Field label="Target service" value={service?.displayName ?? "—"} />
        <Field label="Decision timestamp" value={formatUtc(decision?.createdAt)} />
        <Field
          label="Associated risk"
          value={
            decision?.riskScore === null || decision?.riskScore === undefined || !Number.isFinite(decision.riskScore)
              ? "—"
              : decision.riskScore.toFixed(2)
          }
        />
        <Field label="Previous rate limit" value={formatRate(decision?.previousRateLimitRps)} />
        <Field label="Proposed rate limit" value={formatRate(decision?.proposedRateLimitRps)} />
        <div className="min-w-0 rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
          <dt className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
            Result
          </dt>
          <dd className="mt-1 flex items-center gap-1.5 break-words text-sm font-semibold text-white">
            <OutcomeIcon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{outcomeLabel}</span>
          </dd>
        </div>
      </dl>
    </SurfaceCard>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
      <dt className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
        {label}
      </dt>
      <dd className="mt-1 break-words text-sm font-semibold text-zinc-100 tabular-nums">{value}</dd>
    </div>
  );
}
