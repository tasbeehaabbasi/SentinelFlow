import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { ControllerDecisionDto } from "../../types/controller";
import { formatAction, formatRate, formatUtc } from "./controllerFormat";

interface DecisionHistoryTableProps {
  records: ControllerDecisionDto[];
  apiAvailable: boolean;
  error?: string | null;
}

export function DecisionHistoryTable({ records, apiAvailable, error }: DecisionHistoryTableProps) {
  return (
    <section aria-label="Decision History" className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Decision history
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">Control audit log</h2>
        </div>
        <span className="text-xs text-white/45 tabular-nums">{records.length} records</span>
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[880px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/10 text-[10px] tracking-[0.1em] text-white/45 uppercase">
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
                <td colSpan={8} className="py-8 text-center text-xs text-amber-300">
                  {error}
                </td>
              </tr>
            ) : records.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-2 py-8">
                  <div className="mx-auto max-w-lg rounded-xl border border-dashed border-white/15 bg-[#071318]/70 px-4 py-6 text-center">
                    <p className="text-sm font-medium text-white/75">
                      {apiAvailable ? "No controller decisions recorded yet" : "Awaiting controller integration"}
                    </p>
                    <p className="mt-1.5 text-xs leading-relaxed text-white/45">
                      Reduce, hold, increase, and recover rows will appear here after the controller persists them.
                      Nothing in this log is simulated.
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
                return (
                  <tr key={record.id} className="border-t border-white/[0.06]">
                    <td className="py-2.5 pr-3 text-white/80 tabular-nums">{formatUtc(record.createdAt)}</td>
                    <td className="py-2.5 pr-3 text-white">{service?.displayName ?? record.serviceId ?? "—"}</td>
                    <td className="py-2.5 pr-3 text-white">{formatAction(record.action)}</td>
                    <td className="py-2.5 pr-3 tabular-nums text-white/80">{formatRate(record.previousRateLimitRps)}</td>
                    <td className="py-2.5 pr-3 tabular-nums text-[#00D6FF]">{formatRate(record.proposedRateLimitRps)}</td>
                    <td className="py-2.5 pr-3 tabular-nums text-white/80">{applied}</td>
                    <td className="py-2.5 pr-3 text-white/80">{record.status ?? "—"}</td>
                    <td className="py-2.5 text-white/65">{record.reason ?? "—"}</td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
