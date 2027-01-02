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
  "rounded-lg border border-white/15 bg-black px-2.5 py-1.5 text-xs text-zinc-100 focus:border-white focus:outline-none";

export function PredictionHistoryPanel({
  predictions,
  filters,
  onChangeFilters,
  apiAvailable,
}: PredictionHistoryPanelProps) {
  const validPoints = predictions.filter(hasAvailableScore)
    .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt));
  const services = [...new Set(validPoints.map((row) => row.serviceId))];
  const firstTime = validPoints.length ? Date.parse(validPoints[0].createdAt) : 0;
  const lastTime = validPoints.length ? Date.parse(validPoints[validPoints.length - 1].createdAt) : 0;
  const xAt = (time: string) => lastTime === firstTime ? 333 :
    46 + ((Date.parse(time) - firstTime) / (lastTime - firstTime)) * 574;
  const colors = ["#f4f4f5", "#b7c9df", "#93b4c9", "#c8b9db", "#a9c9be"];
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
      className="flex h-full flex-col rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Prediction History
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Degradation risk over time
          </h2>
        </div>
        <span className="rounded-full border border-white/35 bg-white/35 px-2.5 py-1 text-[10px] font-medium tracking-[0.08em] text-white uppercase">
          Predicted series
        </span>
      </div>

      <div className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2">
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

      <div className="relative mt-4 min-h-[280px] flex-1 overflow-hidden rounded-xl border border-white/15 bg-black/75">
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
                <line x1="46" x2="620" y1={y} y2={y} stroke="rgba(244, 244, 245,0.06)" />
                <text x="40" y={y + 3} textAnchor="end" fontSize="10" fill="rgba(244, 244, 245,0.38)">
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
                  stroke="rgba(244, 244, 245,0.45)"
                  strokeDasharray="4 4"
                />
                <text x="624" y={y - 4} textAnchor="end" fontSize="9" fill="rgba(244, 244, 245,0.85)">
                  {band.label}
                </text>
              </g>
            );
          })}
          <text x="46" y="228" fontSize="10" fill="rgba(244, 244, 245,0.35)">
            Reference bands 0.30 / 0.45 / 0.70
          </text>
          {services.map((serviceId, index) => {
            const points = validPoints.filter((row) => row.serviceId === serviceId);
            const color = colors[index % colors.length];
            return (
              <g key={serviceId}>
                <path
                  d={points.map((point, i) =>
                    `${i === 0 ? "M" : "L"}${xAt(point.createdAt).toFixed(1)},${(20 + (1 - point.riskScore) * 180).toFixed(1)}`,
                  ).join(" ")}
                  fill="none" stroke={color} strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round"
                />
                {points.map((point) => (
                  <circle key={point.id} cx={xAt(point.createdAt)} cy={20 + (1 - point.riskScore) * 180}
                    r="2.5" fill={color} />
                ))}
              </g>
            );
          })}
        </svg>

        {validPoints.length === 0 && (
          <div className="absolute inset-0 flex items-center justify-center p-6">
            <div className="max-w-sm rounded-xl border border-white/35 bg-[#0a0a0ad9] px-5 py-4 text-center shadow-lg">
              <p className="text-sm font-medium text-zinc-200">
                {apiAvailable
                  ? "No prediction samples match these filters"
                  : "Prediction service not connected"}
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                {apiAvailable
                  ? "Recorded risk scores will plot on this frame. Empty results are not drawn as zero."
                  : "The axis is a scale only — no risk values are invented until predictions connect."}
              </p>
            </div>
          </div>
        )}
      </div>
      <p className="mt-2 text-[11px] text-zinc-400">
        {validPoints.length} predicted samples · up to 500 records from the selected experiment
        {apiAvailable ? "" : " · filters ready when predictions connect"}
      </p>
      {services.length > 0 && <div className="flex flex-wrap gap-3 text-[11px] text-zinc-400">
        {services.map((id, index) => (
          <span key={id}>
            <span style={{ color: colors[index % colors.length] }}>● </span>
            {CONSTELLATION_SERVICES.find((service) => service.backendServiceId === id)?.displayName ?? id}
          </span>
        ))}
      </div>}
    </section>
  );
}
