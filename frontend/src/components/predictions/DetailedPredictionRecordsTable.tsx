import { AlertTriangle, Eye, HelpCircle, OctagonAlert, ShieldCheck } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { PredictionResultDto } from "../../types/predictions";
import { SCENARIO_TITLE_BY_KEY } from "../../types/simulation";
import {
  classificationText,
  formatRiskPercent,
  formatUtc,
  hasAvailableScore,
} from "./predictionFormat";

interface DetailedPredictionRecordsTableProps {
  records: PredictionResultDto[];
  apiAvailable: boolean;
}

export function DetailedPredictionRecordsTable({
  records,
  apiAvailable,
}: DetailedPredictionRecordsTableProps) {
  return (
    <section
      aria-label="Detailed Prediction Records"
      className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Detailed Prediction Records
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Prediction audit log
          </h2>
        </div>
        <span className="text-xs text-zinc-400 tabular-nums">{records.length} records</span>
      </div>

      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[760px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/15 text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
              <th className="py-2.5 pr-3 font-medium">Timestamp</th>
              <th className="py-2.5 pr-3 font-medium">Service</th>
              <th className="py-2.5 pr-3 font-medium">Risk probability</th>
              <th className="py-2.5 pr-3 font-medium">Risk classification</th>
              <th className="py-2.5 pr-3 font-medium">Scenario</th>
              <th className="py-2.5 pr-3 font-medium">Model version</th>
              <th className="py-2.5 font-medium">Prediction status</th>
            </tr>
          </thead>
          <tbody>
            {records.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-2 py-10">
                  <div className="mx-auto max-w-lg rounded-xl border border-dashed border-white/15 bg-black/75 px-4 py-6 text-center">
                    <p className="text-sm font-medium text-zinc-200">
                      {apiAvailable
                        ? "No prediction records have been persisted yet"
                        : "Audit log ready, records not available"}
                    </p>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                      {apiAvailable
                        ? "Rows appear after the predictor persists PredictionResult records."
                        : "The predictions table and GET /api/v1/predictions are still being implemented. This log stays empty until those records exist."}
                    </p>
                  </div>
                </td>
              </tr>
            ) : (
              records.map((record) => {
                const service = CONSTELLATION_SERVICES.find(
                  (item) =>
                    item.backendServiceId === record.serviceId || item.id === record.serviceKey,
                );
                const scored = hasAvailableScore(record);
                const riskText = scored ? classificationText(record) : "Unavailable";
                const RiskIcon = !scored
                  ? HelpCircle
                  : riskText === "Critical"
                    ? OctagonAlert
                    : riskText === "Elevated"
                      ? AlertTriangle
                      : riskText === "Watch"
                        ? Eye
                        : ShieldCheck;
                return (
                  <tr key={record.id} className="border-t border-white/15 hover:bg-white/5">
                    <td className="py-2.5 pr-3 text-zinc-200 tabular-nums">{formatUtc(record.createdAt)}</td>
                    <td className="py-2.5 pr-3 font-medium text-white">
                      {service ? service.displayName : record.serviceId}
                    </td>
                    <td className="py-2.5 pr-3 font-semibold text-white tabular-nums">
                      {scored ? formatRiskPercent(record.riskScore) : "—"}
                    </td>
                    <td className="py-2.5 pr-3 text-zinc-200">
                      <span className="inline-flex items-center gap-1.5">
                        <RiskIcon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{scored ? riskText : "—"}</span>
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 text-zinc-300">
                      {record.scenarioKey ? SCENARIO_TITLE_BY_KEY[record.scenarioKey] : "—"}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-[11px] text-zinc-300">
                      {record.modelVersion ?? "—"}
                    </td>
                    <td className="py-2.5 text-zinc-200">{record.status}</td>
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
