import { useCallback, useEffect, useState } from "react";
import {
  fetchServiceMetrics,
  type MetricSample,
} from "../services/observabilityApi";
import {
  getExperimentMetrics,
  getExperimentResults,
  listExperiments,
} from "../services/simulationApi";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "../types/constellation";
import type { ExperimentRecordDto, ExperimentResultsDto } from "../types/simulation";

const SAMPLE_LIMIT = 500;
const ACTIVE = new Set(["starting", "running", "stopping"]);

export function useAnalyticsDashboard() {
  const [experiments, setExperiments] = useState<ExperimentRecordDto[]>([]);
  const [experimentsLoading, setExperimentsLoading] = useState(true);
  const [experimentsError, setExperimentsError] = useState<string | null>(null);
  const [selectedExperimentId, setSelectedExperimentId] = useState<string>("latest-window");
  const [selectedServiceKey, setSelectedServiceKey] = useState<ConstellationServiceId>("identity");
  const [samples, setSamples] = useState<MetricSample[]>([]);
  const [sampleLimitHit, setSampleLimitHit] = useState(false);
  const [results, setResults] = useState<ExperimentResultsDto | null>(null);
  const [resultsError, setResultsError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void listExperiments({ limit: 50, signal: controller.signal })
      .then((response) => {
        setExperiments(response.experiments);
        setExperimentsError(null);
        setSelectedExperimentId((current) => {
          if (current !== "latest-window" && response.experiments.some((row) => row.id === current)) {
            return current;
          }
          const active = response.experiments.find((row) => ACTIVE.has(row.status));
          return active?.id ?? response.experiments[0]?.id ?? "latest-window";
        });
      })
      .catch((reason: unknown) => {
        if (reason instanceof Error && reason.name === "AbortError") return;
        setExperimentsError(reason instanceof Error ? reason.message : "Experiment list unavailable");
      })
      .finally(() => setExperimentsLoading(false));
    return () => controller.abort();
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      const service = CONSTELLATION_SERVICES.find((item) => item.id === selectedServiceKey);
      if (!service) return;
      setLoading(true);
      try {
        if (selectedExperimentId === "latest-window") {
          const [gateway, cpu] = await Promise.all([
            fetchServiceMetrics(service.backendServiceId, {
              source: "gateway",
              limit: 120,
              signal,
            }),
            fetchServiceMetrics(service.backendServiceId, {
              source: "service",
              limit: 120,
              signal,
            }),
          ]);
          if (signal?.aborted) return;
          setSamples([...gateway.samples, ...cpu.samples]);
          setSampleLimitHit(gateway.samples.length >= 120 || cpu.samples.length >= 120);
          setResults(null);
          setResultsError(null);
        } else {
          const [metrics, experimentResults] = await Promise.allSettled([
            getExperimentMetrics(selectedExperimentId, { limit: SAMPLE_LIMIT, signal }),
            getExperimentResults(selectedExperimentId, signal),
          ]);
          if (signal?.aborted) return;
          if (metrics.status === "fulfilled") {
            setSamples(metrics.value.samples);
            setSampleLimitHit(metrics.value.samples.length >= SAMPLE_LIMIT);
            setError(null);
          } else {
            setSamples([]);
            setSampleLimitHit(false);
            setError(
              metrics.reason instanceof Error ? metrics.reason.message : "Metric history unavailable",
            );
          }
          if (experimentResults.status === "fulfilled") {
            const value = experimentResults.value;
            if (value?.completeness && value.metricSummary && value.experiment) {
              setResults(value);
              setResultsError(null);
            } else {
              setResults(null);
              setResultsError("Experiment results did not match the expected shape.");
            }
          } else if (
            !(experimentResults.reason instanceof Error && experimentResults.reason.name === "AbortError")
          ) {
            setResults(null);
            setResultsError(
              experimentResults.reason instanceof Error
                ? experimentResults.reason.message
                : "Experiment results unavailable",
            );
          }
        }
        if (selectedExperimentId === "latest-window") setError(null);
      } catch (reason) {
        if (reason instanceof Error && reason.name === "AbortError") return;
        setSamples([]);
        setError(reason instanceof Error ? reason.message : "Analytics data unavailable");
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [selectedExperimentId, selectedServiceKey],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const selectedExperiment = experiments.find((row) => row.id === selectedExperimentId) ?? null;

  return {
    experiments,
    experimentsLoading,
    experimentsError,
    selectedExperimentId,
    setSelectedExperimentId,
    selectedExperiment,
    selectedServiceKey,
    setSelectedServiceKey,
    samples,
    sampleLimitHit,
    results,
    resultsError,
    loading,
    error,
    reload: () => load(),
  };
}
