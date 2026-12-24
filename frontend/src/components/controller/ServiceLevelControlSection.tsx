import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ServiceControlStateDto } from "../../types/controller";
import { formatAction, formatRate, formatUtc } from "./controllerFormat";

interface ServiceLevelControlSectionProps {
  states: ServiceControlStateDto[];
}

const PRIORITY_LABEL = { critical: "High", normal: "Normal", background: "Low" } as const;

export function ServiceLevelControlSection({ states }: ServiceLevelControlSectionProps) {
  return (
    <section aria-label="Service-Level Control" className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5">
      <div className="border-b border-white/10 pb-3">
        <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
          Service-level control
        </span>
        <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">Five service control slots</h2>
        <p className="mt-0.5 text-xs text-white/55">
          Profile baselines are the seeded configuration. Applied and proposed limits stay blank until the controller reports them.
        </p>
      </div>
      <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {states.map((state) => {
          const profile = CONSTELLATION_SERVICES.find((service) => service.id === state.serviceKey);
          return (
            <article
              key={state.serviceKey}
              data-control-service={state.serviceKey}
              className="rounded-xl border border-white/10 bg-[#071318]/80 p-3.5"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white">{state.displayName || profile?.displayName}</h3>
                  <p className="mt-0.5 text-[10px] tracking-[0.08em] text-white/40 uppercase">
                    {state.serviceKey}
                    {profile ? ` · ${PRIORITY_LABEL[profile.priority]}` : ""}
                  </p>
                </div>
                <span className="rounded border border-white/10 px-2 py-0.5 text-[10px] text-white/55 uppercase">
                  {state.controlStatus ?? "Pending"}
                </span>
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
                <div>
                  <dt className="text-white/40">Profile baseline</dt>
                  <dd className="font-medium text-white/80">
                    {profile ? `${profile.baselineRps} RPS` : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-white/40">Current rate limit</dt>
                  <dd className="font-medium text-white">{formatRate(state.currentRateLimitRps)}</dd>
                </div>
                <div>
                  <dt className="text-white/40">Proposed rate limit</dt>
                  <dd className="font-medium text-[#00D6FF]">{formatRate(state.proposedRateLimitRps)}</dd>
                </div>
                <div>
                  <dt className="text-white/40">Controller action</dt>
                  <dd className="font-medium text-white">{formatAction(state.action)}</dd>
                </div>
                <div className="col-span-2">
                  <dt className="text-white/40">Last decision</dt>
                  <dd className="font-medium text-white/80">{formatUtc(state.lastDecisionAt)}</dd>
                </div>
              </dl>
            </article>
          );
        })}
      </div>
    </section>
  );
}
