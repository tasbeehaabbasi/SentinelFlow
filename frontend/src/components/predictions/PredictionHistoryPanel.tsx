import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type {
  PredictionHistoryFilters,
  PredictionRiskLabel,
  PredictionResultDto,
} from "../../types/predictions";
import { SIMULATION_SCENARIOS, type BackendScenarioKey } from "../../types/simulation";
import { hasAvailableScore } from "./predictionFormat";

interface PredictionHistoryPanelProps {
  predictions: PredictionResultDto[];
  filters: PredictionHistoryFilters;
  onChangeFilters: (next: PredictionHistoryFilters) => void;
  apiAvailable: boolean;
}

const BANDS = [
  { value: 0.3, label: "0.30" },
  { value: 0.45, label: "0.45" },
  { value: 0.7, label: "0.70" },
];

const selectClass =
  "rounded-lg border border-white/10 bg-[#071318] px-2.5 py-1.5 text-xs text-white/85 focus:border-[#00D6FF] focus:outline-none";

export function PredictionHistoryPanel({
  predictions,
  filters,
  onChangeFilters,
  apiAvailable,
}: PredictionHistoryPanelProps) {
  const validPoints = predictions.filter((row) => hasAvailableScore(row));
  const modelVersions = Array.from(
    new Set(
      predictions
        .map((row) => row.modelVersion)
        .filter((version): version is string => Boolean(version)),
    ),
  );

  return (
    <section
      aria-label="Prediction History"
      className="flex h-full flex-col rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Prediction History
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Degradation risk over time
          </h2>
        </div>
        <span className="rounded-full border border-violet-400/30 bg-violet-500/10 px-2.5 py-1 text-[10px] font-medium tracking-[0.08em] text-violet-200 uppercase">
          Predicted series
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
        <select
          aria-label="Filter by time range"
          value={filters.timeRange}
          onChange={(event) =>
            onChangeFilters({
              ...filters,
              timeRange: event.target.value as PredictionHistoryFilters["timeRange"],
            })
          }
          className={selectClass}
        >
          <option value="15m">Last 15m</option>
          <option value="1h">Last 1h</option>
          <option value="6h">Last 6h</option>
          <option value="24h">Last 24h</option>
          <option value="all">All time</option>
        </select>

        <select
          aria-label="Filter by service"
          value={filters.serviceId}
          onChange={(event) => onChangeFilters({ ...filters, serviceId: event.target.value })}
          className={selectClass}
        >
          <option value="all">All services</option>
          {CONSTELLATION_SERVICES.map((service) => (
            <option key={service.id} value={service.backendServiceId}>
              {service.displayName}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by scenario"
          value={filters.scenarioKey}
          onChange={(event) =>
            onChangeFilters({
              ...filters,
              scenarioKey: event.target.value as BackendScenarioKey | "all",
            })
          }
          className={selectClass}
        >
          <option value="all">All scenarios</option>
          {SIMULATION_SCENARIOS.map((scenario) => (
            <option key={scenario.key} value={scenario.key}>
              {scenario.title}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by risk level"
          value={filters.riskLabel}
          onChange={(event) =>
            onChangeFilters({
              ...filters,
              riskLabel: event.target.value as PredictionRiskLabel | "all",
            })
          }
          className={selectClass}
        >
          <option value="all">All risk levels</option>
          <option value="low">Low (&lt; 0.30)</option>
          <option value="watch">Watch (0.30–0.44)</option>
          <option value="elevated">Elevated (0.45–0.69)</option>
          <option value="critical">Critical (≥ 0.70)</option>
        </select>

        <select
          aria-label="Filter by model version"
          value={filters.modelVersion}
          onChange={(event) => onChangeFilters({ ...filters, modelVersion: event.target.value })}
          className={`${selectClass} col-span-2 sm:col-span-1`}
        >
          <option value="all">All model versions</option>
          {modelVersions.map((version) => (
            <option key={version} value={version}>
              {version}
            </option>
          ))}
        </select>
      </div>

      <div className="relative mt-4 min-h-[280px] flex-1 overflow-hidden rounded-xl border border-white/[0.08] bg-[#071318]/80">
        <svg
          viewBox="0 0 640 240"
          className="h-full min-h-[280px] w-full"
          role="img"
          aria-label="Predicted degradation risk chart frame"
        >
          {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
            const y = 20 + (1 - tick) * 180;
            return (
              <g key={tick}>
                <line x1="46" x2="620" y1={y} y2={y} stroke="rgba(255,255,255,0.06)" />
                <text x="40" y={y + 3} textAnchor="end" fontSize="10" fill="rgba(255,255,255,0.38)">
                  {tick.toFixed(2)}
                </text>
              </g>
            );
          })}
          {BANDS.map((band) => {
            const y = 20 + (1 - band.value) * 180;
            return (
              <g key={band.value}>
                <line
                  x1="46"
                  x2="620"
                  y1={y}
                  y2={y}
                  stroke="rgba(167,139,250,0.45)"
                  strokeDasharray="4 4"
                />
                <text x="624" y={y - 4} textAnchor="end" fontSize="9" fill="rgba(196,181,253,0.8)">
                  {band.label}
                </text>
              </g>
            );
          })}
          <text x="46" y="228" fontSize="10" fill="rgba(255,255,255,0.35)">
            Reference bands 0.30 / 0.45 / 0.70
          </text>
          {validPoints.length > 0 && (
            <path
              d={validPoints
                .map((point, index) => {
                  const x =
                    validPoints.length <= 1 ? 333 : 46 + (index / (validPoints.length - 1)) * 574;
                  const y = 20 + (1 - point.riskScore) * 180;
                  return `${index === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
                })
                .join(" ")}
              fill="none"
              stroke="#00D6FF"
              strokeWidth="2.4"
              strokeLinejoin="round"
              strokeLinecap="round"
            />
          )}
        </svg>

        {validPoints.length === 0 && (
          <div className="absolute inset-0 flex items-center justify-center p-6">
            <div className="max-w-sm rounded-xl border border-violet-400/25 bg-[#0A171E]/90 px-5 py-4 text-center shadow-lg">
              <p className="text-sm font-medium text-white/80">
                {apiAvailable
                  ? "No prediction samples match these filters"
                  : "Prediction series awaiting backend API"}
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-white/50">
                {apiAvailable
                  ? "Recorded risk scores will plot on this frame. Empty results are not drawn as zero."
                  : "GET /api/v1/predictions is not mounted yet. The axis is a scale only — no risk values are invented."}
              </p>
            </div>
          </div>
        )}
      </div>
      <p className="mt-2 text-[11px] text-white/40">
        {validPoints.length} predicted samples
        {apiAvailable ? "" : " · filters are armed for the history endpoint"}
      </p>
    </section>
  );
}
