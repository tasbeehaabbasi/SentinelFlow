import type { ControllerDecisionDto } from "../../types/controller";
import { formatRate } from "./controllerFormat";

interface ProposedAppliedPanelProps {
  decision: ControllerDecisionDto | null;
}

export function ProposedAppliedPanel({ decision }: ProposedAppliedPanelProps) {
  const applied = decision?.appliedRateLimitRps;
  const confirmed = decision?.status === "applied" && applied !== null && applied !== undefined && Number.isFinite(applied);

  const stages = [
    { label: "Previous", value: formatRate(decision?.previousRateLimitRps), tone: "text-white" },
    { label: "Proposed", value: formatRate(decision?.proposedRateLimitRps), tone: "text-[#00D6FF]" },
    { label: "Validated", value: formatRate(decision?.validatedRateLimitRps), tone: "text-violet-200" },
    {
      label: "Applied",
      value: confirmed ? formatRate(applied) : "—",
      tone: confirmed ? "text-emerald-300" : "text-white/40",
    },
  ];

  return (
    <section aria-label="Proposed versus Applied Rate Limits" className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5">
      <div className="border-b border-white/10 pb-3">
        <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
          Proposal and application
        </span>
        <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
          Proposed versus applied rate limits
        </h2>
        <p className="mt-0.5 text-xs text-white/55">
          A proposal stays separate from an applied limit. Applied is shown only when the result status is applied.
        </p>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-2.5 lg:grid-cols-4">
        {stages.map((stage) => (
          <div key={stage.label} className="rounded-xl border border-white/10 bg-[#071318]/80 px-3 py-3">
            <p className="text-[10px] tracking-[0.1em] text-white/40 uppercase">{stage.label}</p>
            <p className={`mt-2 text-lg font-semibold tabular-nums ${stage.tone}`}>{stage.value}</p>
          </div>
        ))}
      </div>
      <p className="mt-3 text-xs text-white/50">
        {decision?.status
          ? `Validation result: ${decision.status}${decision.reason ? ` — ${decision.reason}` : ""}`
          : "Validation result awaiting controller integration."}
      </p>
    </section>
  );
}
