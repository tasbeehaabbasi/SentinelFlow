import { useCallback, useEffect, useState } from "react";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../types/constellation";
import type {
  ControllerDecisionDto,
  ControllerStatusDto,
  CooldownRecoveryDto,
  ServiceControlStateDto,
} from "../types/controller";
import type { ExperimentRecordDto } from "../types/simulation";
import {
  fetchBackendHealth,
  fetchServiceMetrics,
  deriveFreshness,
  type BackendHealthResponse,
  type MetricSample,
} from "../services/observabilityApi";
import { getLatestMetrics, listExperiments } from "../services/simulationApi";
import {
  fetchControlEventHistory,
  controllerStatusFromHealth,
  fetchGatewayPolicyStates,
} from "../services/controllerApi";

const POLL_MS = 5000;
const ACTIVE = new Set(["starting", "running", "stopping"]);

export interface MeasuredConditions {
  observedAt: string | null;
  cpu: number | null;
  latencyMs: number | null;
  rps: number | null;
  errorRate: number | null;
  queueDepth: number | null;
  stale: boolean;
}

function newest(samples: MetricSample[], serviceId: string): MetricSample | null {
  const rows = samples.filter((sample) => sample.serviceId === serviceId);
  if (rows.length === 0) return null;
  return rows.reduce((best, row) =>
    Date.parse(row.observedAt) >= Date.parse(best.observedAt) ? row : best,
  );
}

function blankServiceState(): ServiceControlStateDto[] {
  return CONSTELLATION_SERVICES.map((service) => ({
    serviceKey: service.id,
    serviceId: service.backendServiceId,
    displayName: service.displayName,
    currentRateLimitRps: null,
    proposedRateLimitRps: null,
    action: null,
    lastDecisionAt: null,
    controlStatus: null,
  }));
}

export function useControllerDecisions() {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [experiments, setExperiments] = useState<ExperimentRecordDto[]>([]);
  const [experimentsLoading, setExperimentsLoading] = useState(true);
  const [experimentsError, setExperimentsError] = useState<string | null>(null);
  const [selectedExperimentId, setSelectedExperimentId] = useState<string | null>(null);
  const [selectedServiceKey, setSelectedServiceKey] = useState<ConstellationServiceId>("identity");
  const [conditions, setConditions] = useState<MeasuredConditions | null>(null);
  const [gatewaySamples, setGatewaySamples] = useState<MetricSample[]>([]);
  const [conditionsLoading, setConditionsLoading] = useState(true);
  const [conditionsError, setConditionsError] = useState<string | null>(null);
  const [controllerStatus, setControllerStatus] = useState<ControllerStatusDto | null>(null);
  const [latestDecision, setLatestDecision] = useState<ControllerDecisionDto | null>(null);
  const [decisions, setDecisions] = useState<ControllerDecisionDto[]>([]);
  const [controlHistoryError, setControlHistoryError] = useState<string | null>(null);
  const [controlHistoryAvailable, setControlHistoryAvailable] = useState(false);
  const [serviceStates, setServiceStates] = useState<ServiceControlStateDto[]>(blankServiceState);
  const recovery: CooldownRecoveryDto | null = null;

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    void (async () => {
      const [experimentRes] = await Promise.allSettled([
        listExperiments({ limit: 25, signal: controller.signal }),
      ]);
      if (!active) return;

      if (experimentRes.status === "fulfilled") {
        const rows = experimentRes.value.experiments;
        setExperiments(rows);
        setExperimentsError(null);
        setSelectedExperimentId((prev) => {
          if (prev && rows.some((row) => row.id === prev)) return prev;
          const running = rows.find((row) => ACTIVE.has(row.status));
          return running?.id ?? rows[0]?.id ?? null;
        });
      } else if (!(experimentRes.reason instanceof Error && experimentRes.reason.name === "AbortError")) {
        setExperimentsError(
          experimentRes.reason instanceof Error ? experimentRes.reason.message : "Experiment list unavailable",
        );
      }
      setExperimentsLoading(false);

    })();
    return () => {
      active = false;
      controller.abort();
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const current = await fetchBackendHealth(controller.signal);
        if (controller.signal.aborted) return;
        setHealth(current);
        setHealthError(null);
        const status = controllerStatusFromHealth(current);
        setControllerStatus(status);
        if (current.operatingMode === "READ_ONLY" || current.components.trafficManager !== "healthy") {
          setServiceStates(blankServiceState());
          return;
        }
        try {
          const states = await fetchGatewayPolicyStates(controller.signal);
          if (!controller.signal.aborted) setServiceStates(states);
        } catch (error) {
          if (!controller.signal.aborted) {
            setServiceStates(blankServiceState());
            setHealthError(error instanceof Error ? error.message : "Gateway policies unavailable.");
          }
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setHealth(null);
          setHealthError(error instanceof Error ? error.message : "Gateway or policy state unavailable.");
          setServiceStates(blankServiceState());
          setControllerStatus(null);
        }
      } finally {
        pending = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setControlHistoryAvailable(false);
    setControlHistoryError(null);
    setDecisions([]);
    setLatestDecision(null);
    const refresh = () => {
      void fetchControlEventHistory(selectedExperimentId, controller.signal)
        .then((rows) => {
          if (controller.signal.aborted) return;
          setDecisions(rows);
          setLatestDecision(rows[0] ?? null);
          setControlHistoryAvailable(true);
          setControlHistoryError(null);
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) {
            setDecisions([]);
            setLatestDecision(null);
            setControlHistoryAvailable(false);
            setControlHistoryError(error instanceof Error ? error.message : "Control history unavailable.");
          }
        });
    };
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [selectedExperimentId]);

  const loadConditions = useCallback(async (signal?: AbortSignal) => {
    const service = CONSTELLATION_SERVICES.find((item) => item.id === selectedServiceKey);
    if (!service) return;
    setConditionsLoading(true);
    try {
      const [latestGateway, latestService, series] = await Promise.all([
        getLatestMetrics({ source: "gateway", limit: 40, signal }),
        getLatestMetrics({ source: "service", limit: 40, signal }),
        fetchServiceMetrics(service.backendServiceId, { source: "gateway", limit: 60, signal }),
      ]);
      if (signal?.aborted) return;
      const gateway = newest(latestGateway.samples, service.backendServiceId);
      const cpuSample = newest(latestService.samples, service.backendServiceId);
      const times = [gateway?.observedAt, cpuSample?.observedAt].filter((value): value is string => Boolean(value));
      setConditions({
        observedAt: times.sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null,
        cpu: cpuSample?.cpu ?? null,
        latencyMs: gateway?.latencyMs ?? null,
        rps: gateway?.rps ?? null,
        errorRate: gateway?.errorRate ?? null,
        queueDepth: gateway?.queueDepth ?? null,
        stale: [gateway, cpuSample].some((sample) => sample !== null && deriveFreshness(sample) !== "fresh"),
      });
      setGatewaySamples(series.samples);
      setConditionsError(null);
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") return;
      setConditions(null);
      setGatewaySamples([]);
      setConditionsError(error instanceof Error ? error.message : "Monitoring data unavailable");
    } finally {
      if (!signal?.aborted) setConditionsLoading(false);
    }
  }, [selectedServiceKey]);

  useEffect(() => {
    const controller = new AbortController();
    void loadConditions(controller.signal);
    const timer = window.setInterval(() => {
      void loadConditions();
    }, POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [loadConditions]);

  const selectedExperiment = experiments.find((row) => row.id === selectedExperimentId) ?? null;

  return {
    availability: { enabled: controllerStatus?.available ?? false,
      reason: controllerStatus?.message ?? "Awaiting controller integration." },
    health,
    healthError,
    experiments,
    experimentsLoading,
    experimentsError,
    selectedExperiment,
    setSelectedExperimentId,
    selectedServiceKey,
    setSelectedServiceKey,
    conditions,
    gatewaySamples,
    conditionsLoading,
    conditionsError,
    controllerStatus,
    latestDecision,
    decisions,
    controlHistoryAvailable,
    controlHistoryError,
    serviceStates,
    recovery,
    refreshConditions: () => loadConditions(),
  };
}
