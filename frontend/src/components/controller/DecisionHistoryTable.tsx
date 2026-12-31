import { Ban, CheckCircle2, Clock, HelpCircle, XCircle } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ControllerDecisionDto } from "../../types/controller";
import { EyebrowLabel, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatAction, formatRate, formatUtc } from "./controllerFormat";

interface DecisionHistoryTableProps {
  records: ControllerDecisionDto[];
  apiAvailable: boolean;
  error?: string | null;
}

export function DecisionHistoryTable({ records, apiAvailable, error }: DecisionHistoryTableProps) {
  return (
    <SurfaceCard accent asMotion={false} aria-label="Decision History">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/12 pb-3">
        <div>
          <EyebrowLabel accent>Decision history</EyebrowLabel>
          <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-xl font-medium tracking-[-0.02em] text-white">
            Recorded control events
          </h2>
        </div>
        <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400 tabular-nums">
          {records.length} records
        </span>
      </div>
      <p className="mt-3 text-xs text-zinc-400">
        Historical records describe the recorded outcome, not the current active policy.
        {records.length === 500 && " The latest 500 records are shown. Earlier records may exist."}
      </p>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[880px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/15 text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
              <th className="py-2.5 pr-3 font-medium">Timestamp</th>
              <th className="py-2.5 pr-3 font-medium">Service</th>
              <th className="py-2.5 pr-3 font-medium">Action</th>
              <th className="py-2.5 pr-3 font-medium">Previous rate</th>
              <th className="py-2.5 pr-3 font-medium">Proposed rate</th>
              <th className="py-2.5 pr-3 font-medium">Applied rate</th>
              <th className="py-2.5 pr-3 font-medium">Result</th>
              <th className="py-2.5 font-medium">Reason</th>
            </tr>
          </thead>
          <tbody>
            {error ? (
              <tr>
                <td colSpan={8} className="py-8 text-center text-xs text-zinc-200">
                  {error}
                </td>
              </tr>
            ) : records.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-2 py-8">
                  <div className="mx-auto max-w-lg rounded-xl border border-dashed border-white/15 bg-black/75 px-4 py-6 text-center">
                    <p className="text-sm font-medium text-zinc-200">
                      {apiAvailable ? "No controller decisions recorded yet" : "Awaiting controller integration"}
                    </p>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                      No events were returned for this selection. This does not establish current controller activity.
                    </p>
                  </div>
                </td>
              </tr>
            ) : (
              records.map((record) => {
                const service = CONSTELLATION_SERVICES.find(
                  (item) => item.id === record.serviceKey || item.backendServiceId === record.serviceId,
                );
                const applied =
                  record.status === "applied" ? formatRate(record.appliedRateLimitRps) : "—";
                const st = (record.status ?? "").toLowerCase();
                const OutcomeIcon =
                  st === "applied"
                    ? CheckCircle2
                    : st === "rejected"
                      ? Ban
                      : st === "failed"
                        ? XCircle
                        : st === "proposed"
                          ? Clock
                          : HelpCircle;
                return (
                  <tr key={record.id} className="border-t border-white/15">
                    <td className="py-2.5 pr-3 text-zinc-200 tabular-nums">{formatUtc(record.createdAt)}</td>
                    <td className="py-2.5 pr-3 text-white">{service?.displayName ?? record.serviceId ?? "—"}</td>
                    <td className="py-2.5 pr-3 text-white">{formatAction(record.action)}</td>
                    <td className="py-2.5 pr-3 tabular-nums text-zinc-200">{formatRate(record.previousRateLimitRps)}<Version value={record.previousPolicyVersion} /></td>
                    <td className="py-2.5 pr-3 tabular-nums text-white">{formatRate(record.proposedRateLimitRps)}<Version value={record.proposedPolicyVersion} /></td>
                    <td className="py-2.5 pr-3 tabular-nums text-zinc-200">{applied}{record.status === "applied" && <Version value={record.appliedPolicyVersion} />}</td>
                    <td className="py-2.5 pr-3 text-zinc-200">
                      <span className="inline-flex items-center gap-1.5">
                        <OutcomeIcon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{record.status ?? "—"}</span>
                      </span>
                    </td>
                    <td className="py-2.5 text-zinc-300">{record.reason ?? "—"}</td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </SurfaceCard>
  );
}

function Version({ value }: { value?: number | null }) {
  return value === null || value === undefined ? null : (
    <span className="ml-1 text-[10px] text-zinc-400">v{value}</span>
  );
}
