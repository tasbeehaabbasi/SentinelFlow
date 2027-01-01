import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchServiceMetrics, type MetricSample } from "../services/observabilityApi";
import {
  computeExperimentMetricsSummary, getExperimentMetrics, getExperimentResults, listAnalyticsExperiments,
} from "../services/simulationApi";
import { validateComparison } from "../services/comparisonValidation";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../types/constellation";
import type { ExperimentRecordDto, ExperimentResultsDto, SimulationRunMetricsSummary } from "../types/simulation";

export function historicalQuality(sample: MetricSample, now = Date.now()): "unavailable" | "stale" | "historical" {
  const time = Date.parse(sample.observedAt);
  if (!Number.isFinite(time) || time > now) return "unavailable";
  return sample.isStale || now - time > 3000 ? "stale" : "historical";
}

export function useAnalyticsDashboard() {
  const [experiments, setExperiments] = useState<ExperimentRecordDto[]>([]);
  const [experimentsLoading, setExperimentsLoading] = useState(true);
  const [experimentsError, setExperimentsError] = useState<string | null>(null);
  const [catalogueComplete, setCatalogueComplete] = useState(false);
  const [selectedExperimentId, setSelectedExperimentId] = useState("latest-window");
  const [selectedServiceKey, setSelectedServiceKey] = useState<ConstellationServiceId>("identity");
  const [samples, setSamples] = useState<MetricSample[]>([]);
  const [sampleLimitHit, setSampleLimitHit] = useState(false);
  const [results, setResults] = useState<ExperimentResultsDto | null>(null);
  const [resultsError, setResultsError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [partnerId, setPartnerId] = useState("");
  const [comparison, setComparison] = useState<{
    results: Record<string, ExperimentResultsDto>;
    metrics: Record<string, SimulationRunMetricsSummary>;
  }>({ results: {}, metrics: {} });
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const selectedExperiment = experiments.find((row) => row.id === selectedExperimentId) ?? null;
  const service = CONSTELLATION_SERVICES.find((row) => row.id === selectedServiceKey)!;

  useEffect(() => {
    const controller = new AbortController();
    void listAnalyticsExperiments(controller.signal).then((response) => {
      if (controller.signal.aborted) return;
      setExperiments(response.experiments);
      setCatalogueComplete(response.complete);
      if (response.experiments.length) setSelectedExperimentId((current) =>
        current === "latest-window" ? response.experiments[0].id : current);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setExperimentsError(reason instanceof Error ? reason.message : "Experiment catalogue unavailable.");
    }).finally(() => { if (!controller.signal.aborted) setExperimentsLoading(false); });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setSamples([]);
    setResults(null);
    setError(null);
    setResultsError(null);
    setSampleLimitHit(false);
    void (async () => {
      const requests = selectedExperimentId === "latest-window"
        ? [
          fetchServiceMetrics(service.backendServiceId, { source: "gateway", limit: 120, signal }),
          fetchServiceMetrics(service.backendServiceId, { source: "service", scope: "continuous", limit: 120, signal }),
        ]
        : [getExperimentMetrics(selectedExperimentId, { serviceId: service.backendServiceId, limit: 5000, signal })];
      const [rows, result] = await Promise.allSettled([
        Promise.all(requests),
        selectedExperimentId === "latest-window" ? Promise.resolve(null) : getExperimentResults(selectedExperimentId, signal),
      ]);
      if (signal.aborted) return;
      if (rows.status === "fulfilled") {
        const scoped = rows.value.flatMap((response) => response.samples)
          .filter((sample) => sample.serviceId === service.backendServiceId);
        setSamples(scoped);
        setSampleLimitHit(rows.value.some((response) => response.completeness?.truncated || response.samples.length >= response.limit));
      } else setError(rows.reason instanceof Error ? rows.reason.message : "Historical metrics unavailable.");
      if (result.status === "fulfilled") setResults(result.value);
      else setResultsError(result.reason instanceof Error ? result.reason.message : "Experiment results unavailable.");
      setLoading(false);
    })();
    return () => controller.abort();
  }, [selectedExperimentId, service.backendServiceId, revision]);

  useEffect(() => { setPartnerId(""); }, [selectedExperimentId]);
  useEffect(() => {
    setComparison({ results: {}, metrics: {} });
    setComparisonError(null);
    if (!selectedExperiment || !partnerId) { setComparisonLoading(false); return; }
    const controller = new AbortController();
    setComparisonLoading(true);
    void (async () => {
      const results: Record<string, ExperimentResultsDto> = {};
      const metrics: Record<string, SimulationRunMetricsSummary> = {};
      try {
        for (const run of [selectedExperiment, experiments.find((row) => row.id === partnerId)]) {
          if (!run) throw new Error("Selected comparison run is unavailable.");
          const [result, response] = await Promise.all([
            getExperimentResults(run.id, controller.signal),
            getExperimentMetrics(run.id, { limit: 5000, signal: controller.signal }),
          ]);
          results[run.id] = result;
          // A capped response cannot establish complete evidence.
          if (!response.completeness?.truncated && response.samples.length < response.limit) {
            metrics[run.id] = computeExperimentMetricsSummary(run.id, response.samples, result.summary);
          }
        }
        if (!controller.signal.aborted) setComparison({ results, metrics });
      } catch (reason) {
        if (!controller.signal.aborted) setComparisonError(reason instanceof Error ? reason.message : "Comparison unavailable.");
      } finally { if (!controller.signal.aborted) setComparisonLoading(false); }
    })();
    return () => controller.abort();
  }, [selectedExperiment, partnerId, experiments]);

  const ordered = useMemo(() => [...samples].sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt)), [samples]);
  const gatewaySamples = ordered.filter((row) => row.source === "gateway");
  const serviceSamples = ordered.filter((row) => row.source === "service");
  const gateway = gatewaySamples.at(-1);
  const cpu = serviceSamples.at(-1);
  const measuredFeatures = gateway || cpu ? {
    observedAt: [gateway?.observedAt, cpu?.observedAt].filter((v): v is string => !!v).sort().at(-1) ?? null,
    cpu: cpu?.cpu ?? null, latencyMs: gateway?.latencyMs ?? null, rps: gateway?.rps ?? null,
    errorRate: gateway?.errorRate ?? null, queueDepth: gateway?.queueDepth ?? null,
    stale: [gateway, cpu].some((row) => row && historicalQuality(row) !== "historical"),
  } : null;
  const partner = experiments.find((row) => row.id === partnerId);
  const validation = validateComparison(
    selectedExperiment && partner ? [selectedExperiment, partner] : [],
    comparison.results, comparison.metrics,
  );
  const reload = useCallback(() => setRevision((value) => value + 1), []);
  return {
    experiments, experimentsLoading, experimentsError, catalogueComplete,
    selectedExperimentId, setSelectedExperimentId, selectedExperiment,
    selectedServiceKey, setSelectedServiceKey, samples: ordered, gatewaySamples, serviceSamples,
    measuredFeatures, sampleLimitHit, results, resultsError, loading, error, reload,
    partnerId, setPartnerId, partner, comparison, comparisonError, comparisonLoading, validation,
  };
}
