import { useCallback, useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import {
  fetchBackendHealth,
  fetchServiceMetrics,
  type BackendHealthResponse,
  type MetricSample,
} from "../services/observabilityApi";
import {
  fetchLatestPredictions,
  fetchPredictionEngineStatus,
  fetchPredictionHistory,
  getPredictionApiAvailability,
  PREDICTION_API_ENABLED,
} from "../services/predictionsApi";
import {
  getExperimentMetrics,
  getExperimentResults,
  getLatestMetrics,
  listExperiments,
} from "../services/simulationApi";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../types/constellation";
import type {
  PredictionEngineStatusDto,
  PredictionHistoryFilters,
  PredictionResultDto,
  ServiceRiskBreakdownItem,
} from "../types/predictions";
import type { ExperimentRecordDto, ExperimentResultsDto } from "../types/simulation";

const METRICS_POLL_MS = 5000;

export interface MeasuredFeatureWindow {
  observedAt: string | null;
  cpu: number | null;
  latencyMs: number | null;
  rps: number | null;
  errorRate: number | null;
  queueDepth: number | null;
  stale: boolean;
}

export interface UsePredictiveIntelligenceResult {
  health: BackendHealthResponse | null;
  healthError: string | null;
  predictionAvailability: ReturnType<typeof getPredictionApiAvailability>;
  engineStatus: PredictionEngineStatusDto;
  latestPrediction: PredictionResultDto | null;
  predictionHistory: PredictionResultDto[];
  predictionError: string | null;
  serviceRiskBreakdown: ServiceRiskBreakdownItem[];
  filters: PredictionHistoryFilters;
  setFilters: Dispatch<SetStateAction<PredictionHistoryFilters>>;
  experiments: ExperimentRecordDto[];
  experimentsLoading: boolean;
  experimentsError: string | null;
  selectedExperimentId: string;
  setSelectedExperimentId: (id: string) => void;
  selectedServiceKey: ConstellationServiceId;
  setSelectedServiceKey: (key: ConstellationServiceId) => void;
  gatewaySamples: MetricSample[];
  serviceSamples: MetricSample[];
  metricsLoading: boolean;
  metricsError: string | null;
  measuredFeatures: MeasuredFeatureWindow | null;
  measuredFeaturesError: string | null;
  experimentResults: ExperimentResultsDto | null;
  resultsLoading: boolean;
  resultsError: string | null;
  refreshMetrics: () => Promise<void>;
}

const DEFAULT_FILTERS: PredictionHistoryFilters = {
  timeRange: "all",
  serviceId: "all",
  scenarioKey: "all",
  riskLabel: "all",
  modelVersion: "all",
};

const PENDING_ENGINE: PredictionEngineStatusDto = {
  available: false,
  loadingStatus: "pending_api",
  modelVersion: null,
  lastSuccessfulPredictionAt: null,
  requestStatus: "pending_api",
  error: null,
};

function newestForService(samples: MetricSample[], serviceId: string): MetricSample | null {
  const rows = samples.filter((sample) => sample.serviceId === serviceId);
  if (rows.length === 0) return null;
  return rows.reduce((best, row) =>
    Date.parse(row.observedAt) >= Date.parse(best.observedAt) ? row : best,
  );
}

function featureWindow(
  gateway: MetricSample | null,
  service: MetricSample | null,
): MeasuredFeatureWindow | null {
  if (!gateway && !service) return null;
  const times = [gateway?.observedAt, service?.observedAt].filter(
    (value): value is string => Boolean(value),
  );
  const observedAt =
    times.sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null;
  return {
    observedAt,
    cpu: service?.cpu ?? null,
    latencyMs: gateway?.latencyMs ?? null,
    rps: gateway?.rps ?? null,
    errorRate: gateway?.errorRate ?? null,
    queueDepth: gateway?.queueDepth ?? null,
    stale: Boolean(gateway?.isStale || service?.isStale),
  };
}

function isExperimentResults(value: unknown): value is ExperimentResultsDto {
  if (!value || typeof value !== "object") return false;
  const row = value as ExperimentResultsDto;
  return Boolean(row.experiment && row.metricSummary && row.completeness);
}

function matchesService(row: PredictionResultDto, serviceId: string, serviceKey: ConstellationServiceId) {
  return row.serviceId === serviceId || row.serviceKey === serviceKey;
}

export function usePredictiveIntelligence(): UsePredictiveIntelligenceResult {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  const [engineStatus, setEngineStatus] = useState<PredictionEngineStatusDto>(PENDING_ENGINE);
  const [latestRows, setLatestRows] = useState<PredictionResultDto[]>([]);
  const [predictionHistory, setPredictionHistory] = useState<PredictionResultDto[]>([]);
  const [predictionError, setPredictionError] = useState<string | null>(null);
  const [filters, setFilters] = useState<PredictionHistoryFilters>(DEFAULT_FILTERS);

  const [experiments, setExperiments] = useState<ExperimentRecordDto[]>([]);
  const [experimentsLoading, setExperimentsLoading] = useState(true);
  const [experimentsError, setExperimentsError] = useState<string | null>(null);
  const [selectedExperimentId, setSelectedExperimentId] = useState<string>("service-latest");
  const [selectedServiceKey, setSelectedServiceKey] =
    useState<ConstellationServiceId>("identity");

  const [gatewaySamples, setGatewaySamples] = useState<MetricSample[]>([]);
  const [serviceSamples, setServiceSamples] = useState<MetricSample[]>([]);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [measuredFeatures, setMeasuredFeatures] = useState<MeasuredFeatureWindow | null>(null);
  const [measuredFeaturesError, setMeasuredFeaturesError] = useState<string | null>(null);
  const [experimentResults, setExperimentResults] = useState<ExperimentResultsDto | null>(null);
  const [resultsLoading, setResultsLoading] = useState(false);
  const [resultsError, setResultsError] = useState<string | null>(null);

  const predictionAvailability = useMemo(() => getPredictionApiAvailability(), []);

  const loadPredictions = useCallback(async (signal?: AbortSignal) => {
    const [statusRes, latestRes] = await Promise.allSettled([
      fetchPredictionEngineStatus(signal),
      fetchLatestPredictions(signal),
    ]);
    if (signal?.aborted) return;
    if (statusRes.status === "fulfilled") setEngineStatus(statusRes.value);
    else setEngineStatus({ ...PENDING_ENGINE, loadingStatus: "failed", requestStatus: "error",
      error: "Predictor health is unavailable." });
    if (latestRes.status === "fulfilled") setLatestRows(latestRes.value);
    else setLatestRows([]);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    void (async () => {
      const [healthRes, experimentRes] = await Promise.allSettled([
        fetchBackendHealth(controller.signal),
        listExperiments({ limit: 25, signal: controller.signal }),
      ]);
      if (!active) return;

      if (healthRes.status === "fulfilled") {
        setHealth(healthRes.value);
        setHealthError(null);
      } else if (!(healthRes.reason instanceof Error && healthRes.reason.name === "AbortError")) {
        setHealth(null);
        setHealthError(
          healthRes.reason instanceof Error ? healthRes.reason.message : "Gateway unreachable",
        );
      }

      if (experimentRes.status === "fulfilled") {
        setExperiments(experimentRes.value.experiments);
        setExperimentsError(null);
        if (experimentRes.value.experiments.length > 0) {
          setSelectedExperimentId((prev) =>
            prev === "service-latest" ? experimentRes.value.experiments[0].id : prev,
          );
        }
      } else if (
        !(experimentRes.reason instanceof Error && experimentRes.reason.name === "AbortError")
      ) {
        setExperimentsError(
          experimentRes.reason instanceof Error
            ? experimentRes.reason.message
            : "Experiment list unavailable",
        );
      }
      setExperimentsLoading(false);
      await loadPredictions(controller.signal);
    })();

    return () => {
      active = false;
      controller.abort();
    };
  }, [loadPredictions]);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setInterval(() => void loadPredictions(controller.signal), METRICS_POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [loadPredictions]);

  useEffect(() => {
    if (!PREDICTION_API_ENABLED || selectedExperimentId === "service-latest") {
      setPredictionHistory([]);
      return;
    }
    const controller = new AbortController();
    const refresh = () => {
      void fetchPredictionHistory(filters, controller.signal, selectedExperimentId)
        .then((rows) => {
          if (!controller.signal.aborted) {
            setPredictionHistory(rows);
            setPredictionError(null);
          }
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) {
            setPredictionHistory([]);
            setPredictionError(error instanceof Error ? error.message : "Prediction history unavailable.");
          }
        });
    };
    setPredictionHistory([]);
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [filters, selectedExperimentId]);

  const filteredHistory = useMemo(() => {
    const scenarios = new Map(experiments.map((experiment) => [experiment.id, experiment.scenarioKey]));
    return predictionHistory
      .map((row) => ({ ...row, scenarioKey: row.experimentId ? scenarios.get(row.experimentId) ?? null : null }))
      .filter((row) => filters.scenarioKey === "all" || row.scenarioKey === filters.scenarioKey);
  }, [predictionHistory, experiments, filters.scenarioKey]);

  const loadHistoricalMetrics = useCallback(
    async (signal?: AbortSignal) => {
      const svc = CONSTELLATION_SERVICES.find((item) => item.id === selectedServiceKey);
      if (!svc) return;

      setMetricsLoading(true);
      const useExperiment = Boolean(selectedExperimentId) && selectedExperimentId !== "service-latest";
      if (useExperiment) setResultsLoading(true);

      const seriesPromise = useExperiment
        ? Promise.all([
            getExperimentMetrics(selectedExperimentId, {
              source: "gateway",
              limit: 200,
              signal,
            }),
            getExperimentMetrics(selectedExperimentId, {
              source: "service",
              limit: 200,
              signal,
            }),
          ]).then(([gateway, service]) => ({
            gateway: gateway.samples.filter((sample) => sample.serviceId === svc.backendServiceId),
            service: service.samples.filter((sample) => sample.serviceId === svc.backendServiceId),
          }))
        : Promise.all([
            fetchServiceMetrics(svc.backendServiceId, {
              source: "gateway",
              limit: 120,
              signal,
            }),
            fetchServiceMetrics(svc.backendServiceId, {
              source: "service",
              limit: 120,
              signal,
            }),
          ]).then(([gateway, service]) => ({
            gateway: gateway.samples,
            service: service.samples,
          }));

      const latestPromise = Promise.all([
        getLatestMetrics({ source: "gateway", limit: 40, signal }),
        getLatestMetrics({ source: "service", limit: 40, signal }),
      ]);

      const resultsPromise = useExperiment
        ? getExperimentResults(selectedExperimentId, signal)
        : Promise.resolve(null);

      const [seriesRes, latestRes, resultsRes] = await Promise.allSettled([
        seriesPromise,
        latestPromise,
        resultsPromise,
      ]);

      if (signal?.aborted) return;

      if (seriesRes.status === "fulfilled") {
        setGatewaySamples(seriesRes.value.gateway);
        setServiceSamples(seriesRes.value.service);
        setMetricsError(null);
      } else if (!(seriesRes.reason instanceof Error && seriesRes.reason.name === "AbortError")) {
        setGatewaySamples([]);
        setServiceSamples([]);
        setMetricsError(
          seriesRes.reason instanceof Error
            ? seriesRes.reason.message
            : "Failed to load monitoring metrics",
        );
      }

      if (latestRes.status === "fulfilled") {
        const [gatewayLatest, serviceLatest] = latestRes.value;
        setMeasuredFeatures(
          featureWindow(
            newestForService(gatewayLatest.samples, svc.backendServiceId),
            newestForService(serviceLatest.samples, svc.backendServiceId),
          ),
        );
        setMeasuredFeaturesError(null);
      } else if (!(latestRes.reason instanceof Error && latestRes.reason.name === "AbortError")) {
        setMeasuredFeatures(null);
        setMeasuredFeaturesError(
          latestRes.reason instanceof Error
            ? latestRes.reason.message
            : "Latest metrics unavailable",
        );
      }

      if (!useExperiment) {
        setExperimentResults(null);
        setResultsError(null);
        setResultsLoading(false);
      } else if (resultsRes.status === "fulfilled") {
        if (resultsRes.value === null) {
          setExperimentResults(null);
          setResultsError(null);
        } else if (isExperimentResults(resultsRes.value)) {
          setExperimentResults(resultsRes.value);
          setResultsError(null);
        } else {
          setExperimentResults(null);
          setResultsError("Experiment results response did not match the expected shape.");
        }
        setResultsLoading(false);
      } else if (!(resultsRes.reason instanceof Error && resultsRes.reason.name === "AbortError")) {
        setExperimentResults(null);
        setResultsError(
          resultsRes.reason instanceof Error ? resultsRes.reason.message : "Results unavailable",
        );
        setResultsLoading(false);
      }

      setMetricsLoading(false);
    },
    [selectedExperimentId, selectedServiceKey],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadHistoricalMetrics(controller.signal);
    const timer = window.setInterval(() => {
      void loadHistoricalMetrics();
    }, METRICS_POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [loadHistoricalMetrics]);

  const latestPrediction = useMemo(() => {
    const pool = [...latestRows, ...predictionHistory];
    if (pool.length === 0) return null;
    const ranked = [...pool].sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));
    return ranked[0];
  }, [latestRows, predictionHistory]);

  const resolvedEngineStatus = useMemo<PredictionEngineStatusDto>(() => {
    const availableTimes = [...latestRows, ...predictionHistory]
      .filter((row) => row.status === "available" && Number.isFinite(Date.parse(row.createdAt)))
      .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));
    const newestAvailableAt = availableTimes[0]?.createdAt ?? null;
    return {
      ...engineStatus,
      lastSuccessfulPredictionAt: engineStatus.lastSuccessfulPredictionAt ?? newestAvailableAt,
    };
  }, [engineStatus, latestRows, predictionHistory]);

  const serviceRiskBreakdown: ServiceRiskBreakdownItem[] = useMemo(() => {
    return CONSTELLATION_SERVICES.map((svc) => {
      const merged = [...predictionHistory, ...latestRows].filter((row) =>
        matchesService(row, svc.backendServiceId, svc.id),
      );
      const unique = new Map<string, PredictionResultDto>();
      for (const row of merged) unique.set(row.id, row);
      const ordered = [...unique.values()].sort(
        (a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt),
      );
      const latest = ordered[0] ?? null;
      const previous = ordered[1] ?? null;
      const riskDelta =
        latest?.riskScore !== null &&
        latest?.riskScore !== undefined &&
        previous?.riskScore !== null &&
        previous?.riskScore !== undefined
          ? latest.riskScore - previous.riskScore
          : null;

      return {
        serviceId: svc.backendServiceId,
        serviceKey: svc.id,
        displayName: svc.displayName,
        latest,
        previousRiskScore: previous?.riskScore ?? null,
        riskDelta,
      };
    });
  }, [latestRows, predictionHistory]);

  return {
    health,
    healthError,
    predictionAvailability,
    engineStatus: resolvedEngineStatus,
    latestPrediction,
    predictionHistory: filteredHistory,
    predictionError,
    serviceRiskBreakdown,
    filters,
    setFilters,
    experiments,
    experimentsLoading,
    experimentsError,
    selectedExperimentId,
    setSelectedExperimentId,
    selectedServiceKey,
    setSelectedServiceKey,
    gatewaySamples,
    serviceSamples,
    metricsLoading,
    metricsError,
    measuredFeatures,
    measuredFeaturesError,
    experimentResults,
    resultsLoading,
    resultsError,
    refreshMetrics: () => loadHistoricalMetrics(),
  };
}
