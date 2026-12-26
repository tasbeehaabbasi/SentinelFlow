import { RefreshCw } from "lucide-react";
import type { MetricSample } from "../../services/observabilityApi";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../../types/constellation";
import {
  SCENARIO_TITLE_BY_KEY,
  SIMULATION_SCENARIOS,
  type ExperimentRecordDto,
  type ExperimentResultsDto,
} from "../../types/simulation";
import type { MeasuredFeatureWindow } from "../../hooks/usePredictiveIntelligence";
import { ObservabilityChart } from "../observability/ObservabilityChart";
import { formatMeasured, formatUtc } from "./predictionFormat";

interface HistoricalMetricRelationshipsSectionProps {
  experiments: ExperimentRecordDto[];
  experimentsLoading: boolean;
  experimentsError: string | null;
  selectedExperimentId: string;
  onSelectExperimentId: (id: string) => void;
  selectedServiceKey: ConstellationServiceId;
  onSelectServiceKey: (key: ConstellationServiceId) => void;
  gatewaySamples: MetricSample[];
  serviceSamples: MetricSample[];
  loading: boolean;
  error: string | null;
  measuredFeatures: MeasuredFeatureWindow | null;
  measuredFeaturesError: string | null;
  experimentResults: ExperimentResultsDto | null;
  resultsLoading: boolean;
  resultsError: string | null;
  onRefresh: () => void;
}

export function HistoricalMetricRelationshipsSection({
  experiments,
  experimentsLoading,
  experimentsError,
  selectedExperimentId,
  onSelectExperimentId,
  selectedServiceKey,
  onSelectServiceKey,
  gatewaySamples,
  serviceSamples,
  loading,
  error,
  measuredFeatures,
  measuredFeaturesError,
  experimentResults,
  resultsLoading,
  resultsError,
  onRefresh,
}: HistoricalMetricRelationshipsSectionProps) {
  const emptyGateway = error
    ? "Monitoring endpoint returned an error."
    : "No persisted gateway samples for this selection.";
  const emptyService = error
    ? "Monitoring endpoint returned an error."
    : "No persisted service CPU samples for this selection.";

  const rpsLatencyPoints = gatewaySamples
    .filter(
      (sample) =>
        sample.rps !== null &&
        Number.isFinite(sample.rps) &&
        sample.latencyMs !== null &&
        Number.isFinite(sample.latencyMs),
    )
    .map((sample) => ({ rps: sample.rps as number, latencyMs: sample.latencyMs as number }));

  const maxRps = Math.max(10, ...rpsLatencyPoints.map((point) => point.rps * 1.1));
  const maxLatency = Math.max(50, ...rpsLatencyPoints.map((point) => point.latencyMs * 1.15));

  return (
    <section
      aria-label="Historical Metric Relationships"
      className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-white/15 pb-3.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
              Historical Metric Relationships
            </span>
            <span className="rounded-full border border-white/15 bg-white/35 px-2 py-0.5 text-[10px] font-medium text-white uppercase">
              Measured
            </span>
          </div>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Observed conditions the model will read
          </h2>
          <p className="mt-0.5 max-w-2xl text-xs leading-relaxed text-zinc-400">
            CPU, latency, throughput, error rate, and queue depth come from the monitoring APIs.
            Predicted risk is not mixed into these charts.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Select monitoring service"
            value={selectedServiceKey}
            onChange={(event) => onSelectServiceKey(event.target.value as ConstellationServiceId)}
            className="rounded-lg border border-white/15 bg-black px-3 py-1.5 text-xs text-white focus:border-white focus:outline-none"
          >
            {CONSTELLATION_SERVICES.map((service) => (
              <option key={service.id} value={service.id}>
                {service.displayName}
              </option>
            ))}
          </select>

          <select
            aria-label="Select experiment run"
            value={selectedExperimentId}
            onChange={(event) => onSelectExperimentId(event.target.value)}
            className="max-w-[260px] rounded-lg border border-white/15 bg-black px-3 py-1.5 text-xs text-white focus:border-white focus:outline-none"
          >
            <option value="service-latest">Latest service window</option>
            {experiments.map((experiment) => (
              <option key={experiment.id} value={experiment.id}>
                {SCENARIO_TITLE_BY_KEY[experiment.scenarioKey]} · {experiment.name}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:border-white/15 hover:text-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 text-white ${loading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      <div className="mt-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <p className="text-[11px] tracking-[0.12em] text-zinc-400 uppercase">
            Recorded scenarios
          </p>
          <p className="text-[11px] text-zinc-400">
            Counts are stored experiments. They are not model outputs.
          </p>
        </div>
        {experimentsLoading ? (
          <p className="text-xs text-zinc-400">Loading experiment catalogue…</p>
        ) : experimentsError ? (
          <p className="text-xs text-zinc-200">{experimentsError}</p>
        ) : (
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
            {SIMULATION_SCENARIOS.map((scenario) => {
              const runs = experiments.filter((experiment) => experiment.scenarioKey === scenario.key);
              const latest = [...runs].sort(
                (a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt),
              )[0];
              return (
                <div
                  key={scenario.key}
                  className="rounded-xl border border-white/15 bg-black/75 px-3 py-2.5"
                >
                  <p className="truncate text-xs font-semibold text-white">{scenario.title}</p>
                  <p className="mt-1 text-[11px] text-white/50 tabular-nums">
                    {runs.length} {runs.length === 1 ? "run" : "runs"}
                  </p>
                  <p className="mt-0.5 truncate text-[10px] tracking-[0.08em] text-white/35 uppercase">
                    {latest ? latest.status : "No runs"}
                  </p>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="mt-4 rounded-xl border border-white/15 bg-black/75 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-[11px] font-medium tracking-[0.14em] text-white uppercase">
            Latest measured feature window
          </p>
          <p className="text-[11px] text-zinc-400">
            GET /api/v1/metrics/latest
            {measuredFeatures?.observedAt ? ` · ${formatUtc(measuredFeatures.observedAt)}` : ""}
            {measuredFeatures?.stale ? " · stale" : ""}
          </p>
        </div>
        {measuredFeaturesError ? (
          <p className="mt-3 text-xs text-zinc-200">{measuredFeaturesError}</p>
        ) : (
          <dl className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            <Feature label="CPU utilization" value={formatMeasured(measuredFeatures?.cpu ?? null, 1, "%")} />
            <Feature label="Response latency" value={formatMeasured(measuredFeatures?.latencyMs ?? null, 0, "ms")} />
            <Feature label="Requests / sec" value={formatMeasured(measuredFeatures?.rps ?? null, 1)} />
            <Feature label="Error rate" value={formatMeasured(measuredFeatures?.errorRate ?? null, 3)} />
            <Feature label="Queue depth" value={formatMeasured(measuredFeatures?.queueDepth ?? null, 0)} />
          </dl>
        )}
        {selectedExperimentId !== "service-latest" && (
          <p className="mt-3 text-[11px] text-white/50">
            {resultsLoading
              ? "Loading experiment results…"
              : resultsError
                ? resultsError
                : experimentResults
                  ? `Evidence ${experimentResults.completeness.evidenceComplete ? "complete" : "incomplete"} · ${experimentResults.metricSummary.totalSamples} metric samples · restoration ${experimentResults.restorationStatus}`
                  : "Experiment results have not loaded."}
          </p>
        )}
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3.5 lg:grid-cols-2">
        <ObservabilityChart
          title="Response latency (p95)"
          subtitle="Measured gateway trailing 10s latency"
          unit="ms"
          samples={gatewaySamples}
          accessor={(sample) => sample.latencyMs}
          kind="area"
          linePattern="solid"
          legendLabel="Gateway p95 latency (ms)"
          color="#f4f4f5"
          referenceValue={1000}
          referenceLabel="1000 ms"
          loading={loading}
          error={error}
          emptyMessage={emptyGateway}
          className="h-[230px]"
        />
        <ObservabilityChart
          title="CPU utilization"
          subtitle="Measured service CPU percent"
          unit="%"
          samples={serviceSamples}
          accessor={(sample) => sample.cpu}
          kind="area"
          linePattern="dashed"
          legendLabel="Service CPU (%)"
          color="#f4f4f5"
          fixedMax={100}
          loading={loading}
          error={error}
          emptyMessage={emptyService}
          className="h-[230px]"
        />
        <ObservabilityChart
          title="Requests per second"
          subtitle="Measured gateway completed requests / sec"
          unit=""
          samples={gatewaySamples}
          accessor={(sample) => sample.rps}
          kind="area"
          linePattern="dotted"
          legendLabel="Gateway RPS"
          color="#f4f4f5"
          loading={loading}
          error={error}
          emptyMessage={emptyGateway}
          className="h-[220px]"
        />
        <ObservabilityChart
          title="Error rate over time"
          subtitle="Measured gateway error ratio (0–1)"
          unit=""
          samples={gatewaySamples}
          accessor={(sample) => sample.errorRate}
          kind="bar"
          color="#f4f4f5"
          referenceValue={0.05}
          referenceLabel="0.05"
          fixedMax={0.35}
          valueFormatter={(value) => value.toFixed(2)}
          loading={loading}
          error={error}
          emptyMessage={emptyGateway}
          className="h-[220px]"
        />
        <ObservabilityChart
          title="Queue depth over time"
          subtitle="Measured waiting requests for this service"
          unit=""
          samples={gatewaySamples}
          accessor={(sample) => sample.queueDepth}
          kind="bar"
          color="#f4f4f5"
          referenceValue={50}
          referenceLabel="Cap 50"
          fixedMax={55}
          loading={loading}
          error={error}
          emptyMessage={emptyGateway}
          className="h-[220px]"
        />

        <div className="flex h-[220px] flex-col rounded-xl border border-white/15 bg-[#0a0a0ad9] p-3.5">
          <div className="mb-2 flex items-start justify-between gap-2">
            <div>
              <h3 className="text-[13px] font-semibold text-white">Requests/sec vs. latency</h3>
              <p className="text-[11px] text-zinc-400">Measured pairs only</p>
            </div>
            <span className="text-[11px] text-zinc-400 tabular-nums">{rpsLatencyPoints.length} pts</span>
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center rounded-lg border border-white/15 bg-black/75">
            {loading ? (
              <p className="text-xs text-zinc-400">Loading measured pairs…</p>
            ) : error ? (
              <p className="px-3 text-center text-xs text-zinc-200">{error}</p>
            ) : rpsLatencyPoints.length === 0 ? (
              <p className="px-4 text-center text-xs text-zinc-400">{emptyGateway}</p>
            ) : (
              <svg viewBox="0 0 420 150" className="h-full w-full" role="img" aria-label="Requests per second versus latency">
                <line x1="36" y1="128" x2="404" y2="128" stroke="rgba(244, 244, 245,0.12)" />
                <line x1="36" y1="14" x2="36" y2="128" stroke="rgba(244, 244, 245,0.12)" />
                <text x="220" y="146" textAnchor="middle" fontSize="9" fill="rgba(244, 244, 245,0.4)">
                  RPS
                </text>
                <text x="12" y="74" fontSize="9" fill="rgba(244, 244, 245,0.4)" transform="rotate(-90 12 74)">
                  ms
                </text>
                {rpsLatencyPoints.map((point, index) => (
                  <circle
                    key={`${point.rps}-${point.latencyMs}-${index}`}
                    cx={36 + (point.rps / maxRps) * 360}
                    cy={128 - (point.latencyMs / maxLatency) * 108}
                    r="3.2"
                    fill="#f4f4f5"
                    fillOpacity="0.8"
                  />
                ))}
              </svg>
            )}
          </div>
        </div>

        <div
          aria-label="Reserved Prediction Overlay"
          className="flex min-h-[220px] flex-col justify-between rounded-xl border border-white/15 bg-[#0a0a0ad9] p-4 lg:col-span-2"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-[13px] font-semibold text-white">
                Latency versus predicted degradation risk
              </h3>
              <p className="mt-0.5 text-[11px] text-zinc-400">
                Reserved overlay. Measured latency stays in the charts above.
              </p>
            </div>
            <span className="rounded border border-white/15 bg-white/35 px-2 py-0.5 text-[10px] font-medium tracking-[0.08em] text-white uppercase">
              Prediction overlay pending
            </span>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-[180px_1fr]">
            <ul className="space-y-2 text-[11px] text-zinc-400">
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-4 rounded-full bg-white" />
                Measured latency
              </li>
              <li className="flex items-center gap-2">
                <span className="h-1.5 w-4 rounded-full bg-white" />
                Predicted risk — not plotted
              </li>
            </ul>
            <div className="rounded-lg border border-dashed border-white/15 bg-black/75 px-4 py-5 text-center">
              <p className="text-xs font-medium text-zinc-200">No predicted series to overlay</p>
              <p className="mt-1 text-[11px] leading-relaxed text-zinc-400">
                This frame connects when GET /api/v1/predictions returns real risk scores. It will not draw a stand-in curve.
              </p>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function Feature({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-white/15 bg-[#0a0a0ad9] px-3 py-2">
      <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{label}</dt>
      <dd className="mt-1 text-sm font-semibold text-white tabular-nums">{value}</dd>
    </div>
  );
}
