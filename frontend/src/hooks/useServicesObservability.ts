import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CONSTELLATION_SERVICES,
  type ConstellationServiceData,
  type ConstellationServiceId,
} from "../types/constellation";
import {
  deriveFreshness,
  deriveHealthState,
  newestSample,
  fetchBackendHealth,
  fetchLatestServiceMetrics,
  fetchServiceProfiles,
  fetchServiceMetrics,
  type BackendHealthResponse,
  type MetricSample,
  type ServiceTelemetryState,
  type ServiceProfileResponse,
} from "../services/observabilityApi";

const POLL_INTERVAL_MS = 2000;
export const HISTORY_RANGES = [
  { seconds: 60, label: "Live — 60 seconds" },
  { seconds: 300, label: "5 minutes" },
  { seconds: 900, label: "15 minutes" },
  { seconds: 3600, label: "1 hour" },
  { seconds: 86400, label: "24 hours" },
] as const;
export type HistoryRange = (typeof HISTORY_RANGES)[number]["seconds"];
type TelemetryMap = Record<ConstellationServiceId, ServiceTelemetryState>;

function createInitialState(): TelemetryMap {
  const map = {} as TelemetryMap;
  for (const svc of CONSTELLATION_SERVICES) {
    map[svc.id] = {
      serviceKey: svc.id, serviceId: svc.backendServiceId, loading: true, error: null,
      gatewaySamples: [], serviceSamples: [], latestGateway: null, latestService: null,
      completeness: null, freshness: "unavailable", derivedHealth: "unknown", lastFetchedAt: null,
    };
  }
  return map;
}

function newest(samples: MetricSample[], id: string, source: MetricSample["source"]) {
  return samples
    .filter((s) => s.serviceId === id && s.source === source && Number.isFinite(Date.parse(s.observedAt)))
    .sort((a, b) => Date.parse(b.observedAt) - Date.parse(a.observedAt))[0] ?? null;
}

export function useServicesObservability(selected: ConstellationServiceId = "identity") {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<ServiceProfileResponse[]>([]);
  const [telemetry, setTelemetry] = useState<TelemetryMap>(createInitialState);
  const [refreshing, setRefreshing] = useState(false);
  const [historyRange, setHistoryRange] = useState<HistoryRange>(60);
  const controller = useRef<AbortController | null>(null);
  const pending = useRef<AbortSignal | null>(null);

  const load = useCallback(async (signal: AbortSignal) => {
    if (pending.current === signal || signal.aborted) return;
    pending.current = signal;
    setRefreshing(true);
    const svc = CONSTELLATION_SERVICES.find((item) => item.id === selected)!;
    const from = new Date(Date.now() - historyRange * 1000).toISOString();
    // The service history API supports up to 5,000 samples per source.
    const limit = Math.min(5000, Math.max(120, historyRange * 2));
    const [healthResult, latestResult, gatewayResult, serviceResult] = await Promise.allSettled([
      fetchBackendHealth(signal),
      fetchLatestServiceMetrics(signal),
      fetchServiceMetrics(svc.backendServiceId, { source: "gateway", from, limit, signal }),
      fetchServiceMetrics(svc.backendServiceId, { source: "service", scope: "continuous", from, limit, signal }),
    ]);
    if (signal.aborted) return;
    if (healthResult.status === "fulfilled") {
      setHealth(healthResult.value);
      setHealthError(null);
      if (healthResult.value.operatingMode !== "READ_ONLY") {
        try {
          const rows = await fetchServiceProfiles(signal);
          if (!signal.aborted) setProfiles(rows);
        } catch {
          if (!signal.aborted) setProfiles([]);
        }
      } else setProfiles([]);
    } else {
      setHealth(null);
      setProfiles([]);
      setHealthError(healthResult.reason instanceof Error ? healthResult.reason.message : "Gateway health unreachable.");
    }
    if (signal.aborted) return;
    const samples = latestResult.status === "fulfilled" ? latestResult.value : [];
    const latestError = latestResult.status === "rejected"
      ? (latestResult.reason instanceof Error ? latestResult.reason.message : "Metrics unavailable.") : null;
    const now = new Date().toISOString();
    setTelemetry((previous) => {
      const next = { ...previous };
      for (const item of CONSTELLATION_SERVICES) {
        const gw = newest(samples, item.backendServiceId, "gateway");
        const service = newest(samples, item.backendServiceId, "service");
        next[item.id] = {
          ...previous[item.id], loading: item.id === selected ? false : previous[item.id].loading,
          latestGateway: gw, latestService: service, error: latestError,
          freshness: deriveFreshness(newestSample(gw, service)),
          derivedHealth: newestSample(gw, service)?.source === "service"
            ? deriveHealthState(null, service, latestError)
            : deriveHealthState(gw, service, latestError), lastFetchedAt: now,
        };
      }
      const current = next[selected];
      const scoped = (rows: MetricSample[], source: MetricSample["source"]) => rows
        .filter((s) => s.serviceId === svc.backendServiceId && s.source === source && Number.isFinite(Date.parse(s.observedAt)))
        .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt));
      current.gatewaySamples = gatewayResult.status === "fulfilled"
        ? scoped(gatewayResult.value.samples, "gateway") : [];
      current.serviceSamples = serviceResult.status === "fulfilled"
        ? scoped(serviceResult.value.samples, "service") : [];
      current.gatewayHistoryError = gatewayResult.status === "rejected" ? "Gateway history unavailable." : null;
      current.serviceHistoryError = serviceResult.status === "rejected" ? "Service history unavailable." : null;
      current.gatewayHistoryTruncated = gatewayResult.status === "fulfilled" && gatewayResult.value.completeness?.truncated === true;
      current.serviceHistoryTruncated = serviceResult.status === "fulfilled" && serviceResult.value.completeness?.truncated === true;
      current.completeness = gatewayResult.status === "fulfilled" ? gatewayResult.value.completeness : null;
      return next;
    });
    if (pending.current === signal) pending.current = null;
    setRefreshing(false);
  }, [selected, historyRange]);

  const changeHistoryRange = useCallback((range: HistoryRange) => {
    if (range === historyRange) return;
    setTelemetry((previous) => {
      const next = { ...previous };
      for (const svc of CONSTELLATION_SERVICES) {
        next[svc.id] = { ...previous[svc.id], loading: true, gatewaySamples: [], serviceSamples: [] };
      }
      return next;
    });
    setHistoryRange(range);
  }, [historyRange]);

  useEffect(() => {
    const active = new AbortController();
    controller.current = active;
    void load(active.signal);
    const timer = window.setInterval(() => {
      if (!document.hidden) void load(active.signal);
    }, POLL_INTERVAL_MS);
    return () => {
      active.abort();
      window.clearInterval(timer);
      if (pending.current === active.signal) pending.current = null;
    };
  }, [load]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setTelemetry((previous) => {
        let changed = false;
        const next = { ...previous };
        for (const svc of CONSTELLATION_SERVICES) {
          const item = previous[svc.id];
          const latest = newestSample(item.latestGateway, item.latestService);
          const freshness = deriveFreshness(latest);
          if (freshness === item.freshness) continue;
          changed = true;
          const derivedHealth = latest?.source === "service"
            ? deriveHealthState(null, item.latestService, item.error)
            : deriveHealthState(item.latestGateway, item.latestService, item.error);
          next[svc.id] = { ...item, freshness, derivedHealth };
        }
        return changed ? next : previous;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const constellationData = useMemo(() => {
    const map = {} as Partial<Record<ConstellationServiceId, ConstellationServiceData>>;
    for (const svc of CONSTELLATION_SERVICES) {
      const item = telemetry[svc.id];
      const primary = item.latestGateway ?? item.latestService;
      map[svc.id] = {
        status: item.derivedHealth,
        metrics: {
          rps: primary?.rps ?? item.latestService?.rps ?? null,
          p95LatencyMs: primary?.latencyMs ?? item.latestService?.latencyMs ?? null,
          errorRate: primary?.errorRate ?? item.latestService?.errorRate ?? null, dataFreshness: item.freshness,
        },
      };
    }
    return map;
  }, [telemetry]);

  return {
    health, healthError, profiles, telemetry, constellationData, refreshing, historyRange, changeHistoryRange,
    refresh: () => { if (controller.current) void load(controller.current.signal); },
  };
}
