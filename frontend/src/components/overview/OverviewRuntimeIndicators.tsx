import { useEffect, useState } from "react";
import {
  deriveFreshness, deriveHealthState, fetchBackendHealth, fetchLatestServiceMetrics, isContinuousSample,
  type BackendHealthResponse, type MetricSample,
} from "../../services/observabilityApi";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import { EyebrowLabel } from "../ui/InnerPagePrimitives";

export function overviewSampleState(sample: MetricSample | null, live: boolean | undefined) {
  if (!sample || !Number.isFinite(Date.parse(sample.observedAt)) || Date.parse(sample.observedAt) > Date.now()) return "Unavailable";
  if (isContinuousSample(sample)) {
    if (sample.metadata?.unavailable_reason) return "Unavailable";
    return deriveFreshness(sample) === "stale" ? "Continuous · stale" : "Live · continuous";
  }
  if (live === false) return deriveFreshness(sample) === "stale" ? "Historical · stale" : "Historical";
  if (deriveFreshness(sample) === "stale") return "Stale";
  return live === true ? "Live" : "Recent · live unconfirmed";
}

function timestamp(value: string | null | undefined) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Unavailable";
  return new Date(value).toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC");
}

export function OverviewRuntimeIndicators({ active = true }: { active?: boolean }) {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [samples, setSamples] = useState<MetricSample[]>([]);
  const [metricsUnavailable, setMetricsUnavailable] = useState(false);
  const [loading, setLoading] = useState(true);
  const [, tick] = useState(0);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      const [h, m] = await Promise.allSettled([
        fetchBackendHealth(controller.signal), fetchLatestServiceMetrics(controller.signal),
      ]);
      pending = false;
      if (controller.signal.aborted) return;
      setHealth(h.status === "fulfilled" ? h.value : null);
      setSamples(m.status === "fulfilled" ? m.value : []);
      setMetricsUnavailable(m.status === "rejected");
      setLoading(false);
    };
    setLoading(true);
    void refresh();
    const poll = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, 2000);
    const clock = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => {
      controller.abort();
      window.clearInterval(poll);
      window.clearInterval(clock);
    };
  }, [active]);

  const latest = (serviceId?: string) => samples
    .filter((s) => (!serviceId || s.serviceId === serviceId) && Number.isFinite(Date.parse(s.observedAt)))
    .reduce<MetricSample | null>((best, s) =>
      !best || Date.parse(s.observedAt) > Date.parse(best.observedAt) ? s : best, null);
  const newest = latest();
  const gateway = health ? health.components?.gateway ?? "Reachable · component health unavailable" : null;
  const enforcement = health?.components?.adaptiveEnforcement ??
    (health?.adaptivePolicyEnforcement?.enabled === false ? "disabled" :
      health?.adaptivePolicyEnforcement?.enabled === true ? "enabled" : null);

  return (
    <section aria-label="Runtime indicators" className="mb-12 max-w-4xl rounded-2xl border border-white/15 bg-[#0a0a0ce6] p-4 sm:p-5">
      <EyebrowLabel>Runtime indicators</EyebrowLabel>
      <div className="mt-3 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <p className="text-xs text-zinc-400">Gateway health</p>
          <p className="font-medium text-white">{loading ? "Loading…" : gateway ?? "Unavailable"}</p>
          {health?.status && <p className="text-xs text-zinc-400">Overall status · {health.status}</p>}
        </div>
        <div>
          <p className="text-xs text-zinc-400">Runtime mode</p>
          <p className="font-medium text-white">{health?.operatingMode === "READ_ONLY" ? "Read-only" : health?.operatingMode ?? "Unavailable"}</p>
          <p className="text-xs text-zinc-400">Adaptive enforcement · {enforcement ?? "Unavailable"}</p>
          <p className="text-xs text-zinc-500">
            Database · {health?.components?.database ?? "Unavailable"} · Updates · REST polling (WS not mounted)
          </p>
        </div>
        <div>
          <p className="text-xs text-zinc-400">Latest telemetry</p>
          <p className="font-medium text-white">{loading ? "Loading…" : metricsUnavailable ? "Unavailable" : overviewSampleState(newest, health?.telemetry?.live)}</p>
          <p className="text-xs text-zinc-400">{timestamp(newest?.observedAt ?? health?.telemetry?.latestObservedAt)}</p>
        </div>
      </div>
      <ul className="mt-4 grid gap-x-4 gap-y-2 border-t border-white/10 pt-3 sm:grid-cols-2 lg:grid-cols-3">
        {CONSTELLATION_SERVICES.map((service) => {
          const sample = latest(service.backendServiceId);
          const freshness = overviewSampleState(sample, health?.telemetry?.live);
          const recent = freshness === "Live" || freshness === "Live · continuous" || freshness === "Recent · live unconfirmed";
          const state = recent ? deriveHealthState(
            sample?.source === "gateway" ? sample : null,
            sample?.source === "service" ? sample : null, null,
          ) : "unknown";
          return (
            <li key={service.id} className="min-w-0">
              <p className="text-xs font-medium text-zinc-200">{service.displayName}</p>
              <p className="text-xs text-zinc-400">
                {loading ? "Loading…" : recent ? `Health estimate · ${state} · ${freshness}` : `${freshness} · health unavailable`}
              </p>
              {sample && <p className="text-[11px] text-zinc-500">{timestamp(sample.observedAt)}</p>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
