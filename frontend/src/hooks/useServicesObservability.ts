import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CONSTELLATION_SERVICES,
  type ConstellationServiceData,
  type ConstellationServiceId,
} from "../types/constellation";
import {
  deriveFreshness,
  deriveHealthState,
  fetchBackendHealth,
  fetchServiceMetrics,
  type BackendHealthResponse,
  type ServiceTelemetryState,
} from "../services/observabilityApi";

const POLL_INTERVAL_MS = 5000;

function createInitialState(loading: boolean): Record<ConstellationServiceId, ServiceTelemetryState> {
  const map = {} as Record<ConstellationServiceId, ServiceTelemetryState>;
  for (const svc of CONSTELLATION_SERVICES) {
    map[svc.id] = {
      serviceKey: svc.id,
      serviceId: svc.backendServiceId,
      loading,
      error: null,
      gatewaySamples: [],
      serviceSamples: [],
      latestGateway: null,
      latestService: null,
      completeness: null,
      freshness: "unavailable",
      derivedHealth: "unknown",
      lastFetchedAt: null,
    };
  }
  return map;
}

export function useServicesObservability() {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [telemetry, setTelemetry] = useState<Record<ConstellationServiceId, ServiceTelemetryState>>(
    () => createInitialState(true),
  );
  const [refreshing, setRefreshing] = useState(false);

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setRefreshing(true);

    try {
      const h = await fetchBackendHealth(signal);
      if (!signal?.aborted) {
        setHealth(h);
        setHealthError(null);
      }
    } catch (err) {
      if (!signal?.aborted) {
        setHealth(null);
        setHealthError(err instanceof Error ? err.message : "Gateway health unreachable.");
      }
    }

    const nowIso = new Date().toISOString();
    const results = await Promise.all(
      CONSTELLATION_SERVICES.map(async (svc): Promise<ServiceTelemetryState> => {
        try {
          const [gwResp, svcResp] = await Promise.all([
            fetchServiceMetrics(svc.backendServiceId, {
              source: "gateway",
              limit: 60,
              signal,
            }),
            fetchServiceMetrics(svc.backendServiceId, {
              source: "service",
              limit: 60,
              signal,
            }),
          ]);
          const latestGateway =
            gwResp.samples.length > 0 ? gwResp.samples[gwResp.samples.length - 1] : null;
          const latestService =
            svcResp.samples.length > 0 ? svcResp.samples[svcResp.samples.length - 1] : null;
          return {
            serviceKey: svc.id,
            serviceId: svc.backendServiceId,
            loading: false,
            error: null,
            gatewaySamples: gwResp.samples,
            serviceSamples: svcResp.samples,
            latestGateway,
            latestService,
            completeness: gwResp.completeness,
            freshness: deriveFreshness(latestGateway ?? latestService),
            derivedHealth: deriveHealthState(latestGateway, latestService, null),
            lastFetchedAt: nowIso,
          };
        } catch (err) {
          const message =
            err instanceof Error ? err.message : "Metrics endpoint unavailable.";
          return {
            serviceKey: svc.id,
            serviceId: svc.backendServiceId,
            loading: false,
            error: message,
            gatewaySamples: [],
            serviceSamples: [],
            latestGateway: null,
            latestService: null,
            completeness: null,
            freshness: "unavailable",
            derivedHealth: "unavailable",
            lastFetchedAt: nowIso,
          };
        }
      }),
    );

    if (!signal?.aborted) {
      const next = {} as Record<ConstellationServiceId, ServiceTelemetryState>;
      for (const item of results) {
        next[item.serviceKey] = item;
      }
      setTelemetry(next);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadAll(controller.signal);

    const timer = window.setInterval(() => {
      void loadAll(controller.signal);
    }, POLL_INTERVAL_MS);

    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [loadAll]);

  const constellationData = useMemo(() => {
    const map = {} as Partial<Record<ConstellationServiceId, ConstellationServiceData>>;
    for (const svc of CONSTELLATION_SERVICES) {
      const item = telemetry[svc.id];
      const primary = item?.latestGateway ?? item?.latestService ?? null;
      map[svc.id] = {
        status: item?.derivedHealth ?? "unknown",
        metrics: {
          rps: primary?.rps ?? null,
          p95LatencyMs: primary?.latencyMs ?? null,
          errorRate: primary?.errorRate ?? null,
          dataFreshness: item?.freshness ?? "unavailable",
        },
      };
    }
    return map;
  }, [telemetry]);

  return {
    health,
    healthError,
    telemetry,
    constellationData,
    refreshing,
    refresh: () => void loadAll(),
  };
}
