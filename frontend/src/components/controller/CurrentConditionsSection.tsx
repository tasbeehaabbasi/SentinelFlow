import { RefreshCw } from "lucide-react";
import { ObservabilityChart } from "../observability/ObservabilityChart";
import type { MetricSample } from "../../services/observabilityApi";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../../types/constellation";
import type { MeasuredConditions } from "../../hooks/useControllerDecisions";
import { formatMetric, formatUtc } from "./controllerFormat";

interface CurrentConditionsSectionProps {
  selectedServiceKey: ConstellationServiceId;
  onSelectServiceKey: (key: ConstellationServiceId) => void;
  conditions: MeasuredConditions | null;
  gatewaySamples: MetricSample[];
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

export function CurrentConditionsSection({
  selectedServiceKey,
  onSelectServiceKey,
  conditions,
  gatewaySamples,
  loading,
  error,
  onRefresh,
}: CurrentConditionsSectionProps) {
  const tiles = [
    { label: "CPU utilization", value: formatMetric(conditions?.cpu ?? null, 1, "%") },
    { label: "Request rate", value: formatMetric(conditions?.rps ?? null, 1, "RPS") },
    { label: "Latency (p95)", value: formatMetric(conditions?.latencyMs ?? null, 0, "ms") },
    { label: "Error rate", value: formatMetric(conditions?.errorRate ?? null, 3) },
    { label: "Queue depth", value: formatMetric(conditions?.queueDepth ?? null, 0) },
  ];

  return (
    <section aria-label="Current System Conditions" className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Measured conditions
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Current system conditions
          </h2>
          <p className="mt-0.5 max-w-xl text-xs text-zinc-400">
            Live monitoring context for a future control decision. These values are measurements, not controller outputs.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            aria-label="Condition service"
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
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 px-3 py-1.5 text-xs text-zinc-200 hover:border-white/35"
          >
            <RefreshCw className={`h-3.5 w-3.5 text-white ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <p className="mt-3 text-[11px] text-zinc-400">
        {error
          ? error
          : conditions?.observedAt
            ? `Latest samples ${formatUtc(conditions.observedAt)}${conditions.stale ? " · stale" : ""}`
            : loading
              ? "Loading monitoring samples…"
              : "No monitoring samples for this service yet."}
      </p>

      <dl className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
        {tiles.map((tile) => (
          <div key={tile.label} className="min-w-0 rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
            <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{tile.label}</dt>
            <dd className="mt-1 break-words text-sm font-semibold text-white tabular-nums">{tile.value}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-3">
        <ObservabilityChart
          title="Recent gateway latency"
          subtitle="Measured p95, trailing samples for the selected service"
          unit="ms"
          samples={gatewaySamples}
          accessor={(sample) => sample.latencyMs}
          kind="area"
          linePattern="solid"
          legendLabel="Gateway p95 latency (ms)"
          color="#f4f4f5"
          loading={loading}
          error={error}
          emptyMessage="No persisted gateway latency for this service."
          className="h-[200px]"
        />
      </div>
    </section>
  );
}
