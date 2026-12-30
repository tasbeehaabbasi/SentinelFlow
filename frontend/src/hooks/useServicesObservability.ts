import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CONSTELLATION_SERVICES,
  type ConstellationServiceData,
  type ConstellationServiceId,
} from "../types/constellation";
import {
  deriveFreshness,
  deriveHealthState,
  fetchBackendHealth,
  fetchLatestServiceMetrics,
  fetchServiceProfiles,
  fetchServiceMetrics,
  type BackendHealthResponse,
  type MetricSample,
  type ServiceTelemetryState,
  type ServiceProfileResponse,
} from "../services/observabilityApi";

const POLL_INTERVAL_MS = 5000;
const HISTORY_WINDOW_MS = 60_000;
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
  const controller = useRef<AbortController | null>(null);
  const pending = useRef<AbortSignal | null>(null);

  const load = useCallback(async (signal: AbortSignal) => {
    if (pending.current === signal || signal.aborted) return;
    pending.current = signal;
    setRefreshing(true);
    const svc = CONSTELLATION_SERVICES.find((item) => item.id === selected)!;
    const from = new Date(Date.now() - HISTORY_WINDOW_MS).toISOString();
    const [healthResult, latestResult, gatewayResult, serviceResult] = await Promise.allSettled([
      fetchBackendHealth(signal),
      fetchLatestServiceMetrics(signal),
      fetchServiceMetrics(svc.backendServiceId, { source: "gateway", from, limit: 120, signal }),
      fetchServiceMetrics(svc.backendServiceId, { source: "service", from, limit: 120, signal }),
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
          freshness: deriveFreshness(gw ?? service),
          derivedHealth: deriveHealthState(gw, service, latestError), lastFetchedAt: now,
        };
      }
      const current = next[selected];
      const scoped = (rows: MetricSample[], source: MetricSample["source"]) => rows
        .filter((s) => s.serviceId === svc.backendServiceId && s.source === source)
        .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt));
      current.gatewaySamples = gatewayResult.status === "fulfilled"
        ? scoped(gatewayResult.value.samples, "gateway") : [];
      current.serviceSamples = serviceResult.status === "fulfilled"
        ? scoped(serviceResult.value.samples, "service") : [];
      current.gatewayHistoryError = gatewayResult.status === "rejected" ? "Gateway history unavailable." : null;
      current.serviceHistoryError = serviceResult.status === "rejected" ? "Service history unavailable." : null;
      current.completeness = gatewayResult.status === "fulfilled" ? gatewayResult.value.completeness : null;
      return next;
    });
    if (pending.current === signal) pending.current = null;
    setRefreshing(false);
  }, [selected]);

  useEffect(() => {
    const active = new AbortController();
    controller.current = active;
    void load(active.signal);
    const timer = window.setInterval(() => void load(active.signal), POLL_INTERVAL_MS);
    return () => {
      active.abort();
      window.clearInterval(timer);
      if (pending.current === active.signal) pending.current = null;
    };
  }, [load]);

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
    health, healthError, profiles, telemetry, constellationData, refreshing,
    refresh: () => { if (controller.current) void load(controller.current.signal); },
  };
}
