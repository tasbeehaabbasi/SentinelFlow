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
      className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Detailed Prediction Records
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Prediction audit log
          </h2>
        </div>
        <span className="text-xs text-white/45 tabular-nums">{records.length} records</span>
      </div>

      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[760px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/10 text-[10px] tracking-[0.1em] text-white/45 uppercase">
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
                  <div className="mx-auto max-w-lg rounded-xl border border-dashed border-white/15 bg-[#071318]/70 px-4 py-6 text-center">
                    <p className="text-sm font-medium text-white/75">
                      {apiAvailable
                        ? "No prediction records have been persisted yet"
                        : "Audit log ready, records not available"}
                    </p>
                    <p className="mt-1.5 text-xs leading-relaxed text-white/45">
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
                return (
                  <tr key={record.id} className="border-t border-white/[0.06] hover:bg-white/[0.02]">
                    <td className="py-2.5 pr-3 text-white/80 tabular-nums">{formatUtc(record.createdAt)}</td>
                    <td className="py-2.5 pr-3 font-medium text-white">
                      {service ? service.displayName : record.serviceId}
                    </td>
                    <td className="py-2.5 pr-3 font-semibold text-[#00D6FF] tabular-nums">
                      {hasAvailableScore(record) ? formatRiskPercent(record.riskScore) : "—"}
                    </td>
                    <td className="py-2.5 pr-3 text-white/80">
                      {hasAvailableScore(record) ? classificationText(record) : "—"}
                    </td>
                    <td className="py-2.5 pr-3 text-white/70">
                      {record.scenarioKey ? SCENARIO_TITLE_BY_KEY[record.scenarioKey] : "—"}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-[11px] text-white/65">
                      {record.modelVersion ?? "—"}
                    </td>
                    <td className="py-2.5 text-white/80">{record.status}</td>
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
