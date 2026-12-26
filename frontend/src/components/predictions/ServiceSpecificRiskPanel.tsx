import { AlertTriangle, Eye, HelpCircle, OctagonAlert, ShieldCheck } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ServiceRiskBreakdownItem } from "../../types/predictions";
import {
  classificationText,
  formatRiskDelta,
  formatRiskPercent,
  formatUtcTime,
  hasAvailableScore,
  presentationFor,
} from "./predictionFormat";

interface ServiceSpecificRiskPanelProps {
  items: ServiceRiskBreakdownItem[];
  apiAvailable: boolean;
}

const PRIORITY_LABEL = {
  critical: "High",
  normal: "Normal",
  background: "Low",
} as const;

export function ServiceSpecificRiskPanel({
  items,
  apiAvailable,
}: ServiceSpecificRiskPanelProps) {
  return (
    <section
      aria-label="Service-Specific Risk"
      className="flex flex-col rounded-[20px] border border-white/12 bg-[#0a0a0ce6] p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/12 pb-3">
        <div>
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.18em] text-zinc-400 uppercase">
            Service-Specific Risk
          </span>
          <h2 className="mt-1 font-['Space_Grotesk',sans-serif] text-lg font-medium tracking-[-0.02em] text-white">
            Per-service breakdown
          </h2>
        </div>
        <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
          {apiAvailable ? "Independent scores" : "Pending per-service predictions"}
        </span>
      </div>

      <div className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3">
        {items.map((item) => {
          const config = CONSTELLATION_SERVICES.find((service) => service.id === item.serviceKey);
          const latest = item.latest;
          const scored = hasAvailableScore(latest);
          const tone = presentationFor(latest);
          const width = scored ? `${Math.min(100, Math.max(0, latest.riskScore * 100))}%` : "0%";
          const labelTitle = scored ? classificationText(latest) : apiAvailable ? "Unavailable" : "Pending";
          const RiskIcon = !scored
            ? HelpCircle
            : labelTitle === "Critical"
              ? OctagonAlert
              : labelTitle === "Elevated"
                ? AlertTriangle
                : labelTitle === "Watch"
                  ? Eye
                  : ShieldCheck;

          return (
            <article
              key={item.serviceKey}
              data-service-risk-row={item.serviceKey}
              className="flex flex-col justify-between rounded-xl border border-white/12 bg-black/75 p-3.5"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="break-words text-sm font-semibold text-white">{item.displayName}</p>
                  <p className="mt-0.5 text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                    {item.serviceKey}
                    {config ? ` · ${PRIORITY_LABEL[config.priority]} priority` : ""}
                  </p>
                </div>
                <div className="text-right">
                  <p
                    className={`text-lg font-semibold tabular-nums ${tone ? tone.accent : "text-white/35"}`}
                  >
                    {scored ? formatRiskPercent(latest.riskScore) : "—"}
                  </p>
                  <p className="inline-flex items-center justify-end gap-1 text-[10px] font-medium tracking-[0.08em] text-zinc-300 uppercase">
                    <RiskIcon className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>{labelTitle}</span>
                  </p>
                </div>
              </div>

              <div className="mt-2 h-1 overflow-hidden rounded-full bg-white/5">
                <div
                  className="h-full rounded-full"
                  style={{
                    width,
                    backgroundColor: tone?.bar ?? "transparent",
                  }}
                />
              </div>

              <dl className="mt-3 divide-y divide-white/10 text-[11px] tabular-nums">
                <div className="flex items-baseline justify-between gap-2 py-1.5">
                  <dt className="text-zinc-400">Previous</dt>
                  <dd className="font-medium text-zinc-200">
                    {formatRiskPercent(item.previousRiskScore)}
                  </dd>
                </div>
                <div className="flex items-baseline justify-between gap-2 py-1.5">
                  <dt className="text-zinc-400">Change</dt>
                  <dd className="font-medium text-zinc-200">{formatRiskDelta(item.riskDelta)}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-2 pt-1.5">
                  <dt className="text-zinc-400">Updated</dt>
                  <dd className="font-medium text-zinc-200">{formatUtcTime(item.latest?.createdAt)}</dd>
                </div>
              </dl>
            </article>
          );
        })}
      </div>
    </section>
  );
}
