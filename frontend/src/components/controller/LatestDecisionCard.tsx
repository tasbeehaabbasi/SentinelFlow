import { Ban, CheckCircle2, Clock, HelpCircle, XCircle } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ControllerDecisionDto } from "../../types/controller";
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

  return (
    <section
      aria-label="Latest Controller Decision"
      className="relative overflow-hidden rounded-2xl border border-white/25 bg-[#0a0a0ad9] p-6 sm:p-7"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] font-medium tracking-[0.2em] text-white uppercase">
          Latest controller decision
        </span>
        <span className="rounded-full border border-white/35 bg-white/35 px-2.5 py-0.5 text-[10px] font-medium tracking-[0.08em] text-white uppercase">
          {hasDecision ? formatAction(decision.action) : "Awaiting controller integration"}
        </span>
      </div>

      <p
        data-testid="latest-decision-action"
        className={`mt-3 text-4xl font-semibold tracking-[-0.04em] sm:text-5xl ${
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

      <dl className="mt-5 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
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
        <div className="rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
          <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">Result</dt>
          <dd className="mt-1 flex items-center gap-1.5 truncate text-sm font-semibold text-white">
            <OutcomeIcon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{outcomeLabel}</span>
          </dd>
        </div>
      </dl>
    </section>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
      <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{label}</dt>
      <dd className="mt-1 truncate text-sm font-semibold text-white">{value}</dd>
    </div>
  );
}
