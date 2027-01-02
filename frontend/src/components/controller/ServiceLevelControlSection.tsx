import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ServiceControlStateDto } from "../../types/controller";
import { DataTable, EyebrowLabel, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatAction, formatRate, formatUtc } from "./controllerFormat";

interface ServiceLevelControlSectionProps {
  states: ServiceControlStateDto[];
}

const PRIORITY_LABEL = { critical: "High", normal: "Normal", background: "Low" } as const;

export function ServiceLevelControlSection({ states }: ServiceLevelControlSectionProps) {
  return (
    <SurfaceCard accent asMotion={false} aria-label="Service-Level Control">
      <div className="mb-4 border-b border-white/12 pb-3">
        <EyebrowLabel accent>Service-level control</EyebrowLabel>
        <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-xl font-medium tracking-[-0.02em] text-white">
          Five service control slots
        </h2>
        <p className="mt-0.5 text-xs text-zinc-400">
          Profile baselines are the seeded configuration. Applied and proposed limits stay blank until the controller reports them.
        </p>
      </div>

      <DataTable
        headers={[
          "Service",
          "Priority",
          "Baseline",
          "Current limit",
          "Proposed limit",
          "Action",
          "Status",
          "Last decision",
        ]}
      >
        {states.map((state) => {
          const profile = CONSTELLATION_SERVICES.find((service) => service.id === state.serviceKey);
          return (
            <tr key={state.serviceKey} data-control-service={state.serviceKey}>
              <td className="px-4 py-3">
                <div className="font-medium text-white">{state.displayName || profile?.displayName}</div>
                <div className="font-['IBM_Plex_Mono',monospace] text-[10px] text-zinc-400">{state.serviceKey}</div>
              </td>
              <td className="px-4 py-3 text-zinc-300">
                {profile ? PRIORITY_LABEL[profile.priority] : "—"}
              </td>
              <td className="px-4 py-3 text-zinc-200">
                {profile ? `${profile.baselineRps} RPS` : "—"}
              </td>
              <td className="px-4 py-3 font-medium text-white">{formatRate(state.currentRateLimitRps)}</td>
              <td className="px-4 py-3 font-medium text-white">{formatRate(state.proposedRateLimitRps)}</td>
              <td className="px-4 py-3 text-zinc-200">{formatAction(state.action)}</td>
              <td className="px-4 py-3">
                <span className="rounded-full border border-white/15 px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] text-zinc-300 uppercase">
                  {state.controlStatus ?? "Pending"}
                </span>
              </td>
              <td className="px-4 py-3 text-zinc-400">{formatUtc(state.lastDecisionAt)}</td>
            </tr>
          );
        })}
      </DataTable>
    </SurfaceCard>
  );
}
