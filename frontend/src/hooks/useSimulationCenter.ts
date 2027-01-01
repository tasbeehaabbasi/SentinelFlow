import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchBackendHealth, type BackendHealthResponse } from "../services/observabilityApi";
import {
  ACTIVE_EXPERIMENT_STATUSES,
  TERMINAL_EXPERIMENT_STATUSES,
  computeExperimentMetricsSummary,
  computeHealthSnapshot,
  createExperiment,
  getExperiment,
  getExperimentMetrics,
  getExperimentResults,
  getLatestMetrics,
  listExperiments,
  startExperiment,
  stopExperiment,
} from "../services/simulationApi";
import {
  SCENARIO_TITLE_BY_KEY,
  SIMULATION_SCENARIOS,
  type BackendScenarioKey,
  type ExperimentRecordDto,
  type ExperimentResultsDto,
  type PolicyMode,
  type SimulationRunMetricsSummary,
  type SystemHealthSnapshot,
} from "../types/simulation";

const STOP_CONFIRM_POLL_MS = 350;
const STOP_CONFIRM_MAX_ATTEMPTS = 35;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export interface UseSimulationCenterResult {
  readOnly: boolean;
  healthSnapshot: SystemHealthSnapshot;
  selectedScenarioKey: BackendScenarioKey | null;
  runningExperiment: ExperimentRecordDto | null;
  inspectedExperiment: ExperimentRecordDto | null;
  inspectedResults: ExperimentResultsDto | null;
  inspectedMetrics: SimulationRunMetricsSummary | null;
  history: ExperimentRecordDto[];
  historyLoading: boolean;
  historyError: string | null;
  switchingScenario: boolean;
  actionError: string | null;
  policyMode: PolicyMode;
  setPolicyMode: (mode: PolicyMode) => void;
  metricsCache: Record<string, SimulationRunMetricsSummary>;
  resultsCache: Record<string, ExperimentResultsDto>;
  comparedIds: string[];
  selectScenario: (scenarioKey: BackendScenarioKey) => Promise<void>;
  stopActiveScenario: () => Promise<void>;
  revisitRun: (experimentId: string) => Promise<void>;
  toggleCompareRun: (experimentId: string) => void;
  refreshAll: () => Promise<void>;
}

export function useSimulationCenter(): UseSimulationCenterResult {
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [healthLoading, setHealthLoading] = useState<boolean>(true);
  const [latestSamples, setLatestSamples] = useState<
    Awaited<ReturnType<typeof getLatestMetrics>>["samples"]
  >([]);

  const [history, setHistory] = useState<ExperimentRecordDto[]>([]);
  const [historyLoading, setHistoryLoading] = useState<boolean>(true);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [runningExperiment, setRunningExperiment] = useState<ExperimentRecordDto | null>(null);
  const [inspectedExperiment, setInspectedExperiment] = useState<ExperimentRecordDto | null>(null);
  const [inspectedResults, setInspectedResults] = useState<ExperimentResultsDto | null>(null);
  const [metricsCache, setMetricsCache] = useState<Record<string, SimulationRunMetricsSummary>>({});
  const [resultsCache, setResultsCache] = useState<Record<string, ExperimentResultsDto>>({});
  const [comparedIds, setComparedIds] = useState<string[]>([]);

  const [selectedScenarioKey, setSelectedScenarioKey] = useState<BackendScenarioKey | null>(null);
  const [switchingScenario, setSwitchingScenario] = useState<boolean>(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [policyMode, setPolicyMode] = useState<PolicyMode>("fixed");

  const switchSeqRef = useRef(0);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadRunMetricsAndResults = useCallback(
    async (
      exp: ExperimentRecordDto,
      options: { signal?: AbortSignal; setInspected?: boolean } = {},
    ) => {
      const { signal, setInspected = true } = options;
      const [metricsRes, resultsRes] = await Promise.allSettled([
        getExperimentMetrics(exp.id, { limit: 5000, signal }),
        getExperimentResults(exp.id, signal),
      ]);

      if (!mountedRef.current) return;

      const results = resultsRes.status === "fulfilled" ? resultsRes.value : null;
      if (signal?.aborted) return;
      if (results?.experiment?.id === exp.id) {
        setResultsCache((prev) => ({ ...prev, [exp.id]: results }));
      }
      if (results && setInspected) {
        setInspectedResults(results);
        setInspectedExperiment(results.experiment);
      }

      if (metricsRes.status === "fulfilled") {
        const computed = computeExperimentMetricsSummary(
          exp.id,
          metricsRes.value.samples,
          results?.summary ?? exp.summary,
          metricsRes.value.completeness,
          results?.requestOutcomes,
        );
        setMetricsCache((prev) => ({ ...prev, [exp.id]: computed }));
      }
    },
    [],
  );

  const refreshHistory = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await listExperiments({ limit: 30, signal });
      if (!mountedRef.current) return;
      setHistory(res.experiments);
      setHistoryError(null);
      setHistoryLoading(false);

      const active = res.experiments.find((e) => ACTIVE_EXPERIMENT_STATUSES.has(e.status)) ?? null;
      setRunningExperiment(active);
      if (active) {
        setSelectedScenarioKey(active.scenarioKey);
        setInspectedExperiment((prev) => prev ?? active);
      } else if (res.experiments.length > 0) {
        const latest = res.experiments[0];
        setInspectedExperiment((prev) => prev ?? latest);
      }

      // Pre-select up to 2 terminal runs for comparison if none selected yet
      const terminalIds = res.experiments
        .filter((e) => TERMINAL_EXPERIMENT_STATUSES.has(e.status))
        .slice(0, 2)
        .map((e) => e.id);
      if (terminalIds.length > 0) {
        setComparedIds((prev) => (prev.length > 0 ? prev : terminalIds));
      }
    } catch (err) {
      if (!mountedRef.current || (err instanceof Error && err.name === "AbortError")) return;
      setHistoryError(err instanceof Error ? err.message : "Failed to load experiments");
      setHistoryLoading(false);
    }
  }, []);

  const refreshHealthAndLatest = useCallback(
    async (activeExpId?: string, signal?: AbortSignal) => {
      try {
        const h = await fetchBackendHealth(signal);
        if (!mountedRef.current) return;
        setHealth(h);
        setHealthError(null);

        try {
          const latest = await getLatestMetrics({
            experimentId: activeExpId,
            source: "gateway",
            limit: 20,
            signal,
          });
          if (!mountedRef.current) return;
          setLatestSamples(latest.samples);
        } catch {
          // Persistence may be unavailable while gateway health is still reachable
          if (!mountedRef.current) return;
          setLatestSamples([]);
        }
      } catch (err) {
        if (!mountedRef.current || (err instanceof Error && err.name === "AbortError")) return;
        setHealth(null);
        setLatestSamples([]);
        setHealthError(err instanceof Error ? err.message : "Gateway unreachable");
      } finally {
        if (mountedRef.current) setHealthLoading(false);
      }
    },
    [],
  );

  // Initial load
  useEffect(() => {
    const controller = new AbortController();
    void refreshHistory(controller.signal);
    void refreshHealthAndLatest(undefined, controller.signal);
    return () => controller.abort();
  }, [refreshHistory, refreshHealthAndLatest]);

  // Preload metrics for inspected and compared runs when missing from cache
  useEffect(() => {
    const controller = new AbortController();
    const idsToLoad = new Set<string>();
    if (inspectedExperiment && !metricsCache[inspectedExperiment.id]) {
      idsToLoad.add(inspectedExperiment.id);
    }
    for (const id of comparedIds) {
      if (!metricsCache[id]) idsToLoad.add(id);
    }
    for (const id of idsToLoad) {
      const exp =
        history.find((e) => e.id === id) ??
        (inspectedExperiment?.id === id ? inspectedExperiment : undefined);
      if (exp) {
        void loadRunMetricsAndResults(exp, {
          signal: controller.signal,
          setInspected: inspectedExperiment?.id === id,
        });
      }
    }
    return () => controller.abort();
  }, [inspectedExperiment, comparedIds, history, metricsCache, loadRunMetricsAndResults]);

  // Periodic health & active experiment polling
  const activeId = runningExperiment?.id;
  useEffect(() => {
    const intervalMs = activeId ? 1500 : 5000;
    const timer = window.setInterval(() => {
      void refreshHealthAndLatest(activeId);
      if (!activeId) return;

      void (async () => {
        try {
          const [exp, mRes] = await Promise.all([
            getExperiment(activeId),
            getExperimentMetrics(activeId, { limit: 5000 }).catch(() => null),
          ]);
          if (!mountedRef.current) return;

          if (mRes) {
            const computed = computeExperimentMetricsSummary(
              activeId,
              mRes.samples,
              exp.summary,
              mRes.completeness,
            );
            setMetricsCache((prev) => ({ ...prev, [activeId]: computed }));
          }

          if (TERMINAL_EXPERIMENT_STATUSES.has(exp.status)) {
            setRunningExperiment(null);
            setInspectedExperiment(exp);
            await loadRunMetricsAndResults(exp);
            await refreshHistory();
          } else {
            setRunningExperiment(exp);
            setInspectedExperiment((prev) => (prev?.id === exp.id ? exp : prev));
          }
        } catch {
          // Keep polling safely on transient errors
        }
      })();
    }, intervalMs);

    return () => window.clearInterval(timer);
  }, [activeId, refreshHealthAndLatest, loadRunMetricsAndResults, refreshHistory]);

  const confirmExperimentStopped = useCallback(async (experimentId: string): Promise<void> => {
    const stopped = await stopExperiment(experimentId);
    if (TERMINAL_EXPERIMENT_STATUSES.has(stopped.status)) return;

    for (let i = 0; i < STOP_CONFIRM_MAX_ATTEMPTS; i += 1) {
      await sleep(STOP_CONFIRM_POLL_MS);
      const latest = await getExperiment(experimentId);
      if (TERMINAL_EXPERIMENT_STATUSES.has(latest.status) || latest.status === "queued") {
        return;
      }
    }
    throw new Error("Timed out waiting for previous simulation to stop.");
  }, []);

  const selectScenario = useCallback(
    async (scenarioKey: BackendScenarioKey) => {
      if (health?.operatingMode === "READ_ONLY") return;
      const seq = ++switchSeqRef.current;
      setSelectedScenarioKey(scenarioKey);
      setActionError(null);

      // Avoid duplicate creation if this scenario is already active
      if (
        runningExperiment &&
        runningExperiment.scenarioKey === scenarioKey &&
        ACTIVE_EXPERIMENT_STATUSES.has(runningExperiment.status)
      ) {
        setInspectedExperiment(runningExperiment);
        return;
      }

      const def = SIMULATION_SCENARIOS.find((s) => s.key === scenarioKey);
      if (!def) return;

      setSwitchingScenario(true);
      try {
        // 1. Stop any currently active experiment and confirm termination first
        const currentList = await listExperiments({ limit: 10 }).catch(() => null);
        const activeOnServer =
          currentList?.experiments.find((e) => ACTIVE_EXPERIMENT_STATUSES.has(e.status)) ??
          runningExperiment;

        if (activeOnServer && ACTIVE_EXPERIMENT_STATUSES.has(activeOnServer.status)) {
          await confirmExperimentStopped(activeOnServer.id);
          if (switchSeqRef.current !== seq) return;
          setRunningExperiment(null);
        }

        // 2. Create and start the newly selected experiment
        const stamp = new Date().toISOString().slice(11, 19);
        const created = await createExperiment({
          name: `${SCENARIO_TITLE_BY_KEY[scenarioKey]} · ${stamp}`,
          scenarioKey,
          policyMode,
          trafficConfig: def.preset,
        });
        if (switchSeqRef.current !== seq) return;

        const started = await startExperiment(created.id);
        if (switchSeqRef.current !== seq) return;

        setRunningExperiment(started);
        setInspectedExperiment(started);
        setInspectedResults(null);
        await refreshHistory();
        await refreshHealthAndLatest(started.id);
      } catch (err) {
        if (switchSeqRef.current !== seq || !mountedRef.current) return;
        setActionError(err instanceof Error ? err.message : "Failed to start simulation.");
        await refreshHistory();
      } finally {
        if (switchSeqRef.current === seq && mountedRef.current) {
          setSwitchingScenario(false);
        }
      }
    },
    [
      health?.operatingMode,
      runningExperiment,
      confirmExperimentStopped,
      policyMode,
      refreshHistory,
      refreshHealthAndLatest,
    ],
  );

  const stopActiveScenario = useCallback(async () => {
    if (health?.operatingMode === "READ_ONLY") return;
    if (!runningExperiment) return;
    setSwitchingScenario(true);
    setActionError(null);
    try {
      await confirmExperimentStopped(runningExperiment.id);
      setRunningExperiment(null);
      const updated = await getExperiment(runningExperiment.id);
      setInspectedExperiment(updated);
      await loadRunMetricsAndResults(updated);
      await refreshHistory();
    } catch (err) {
      if (mountedRef.current) {
        setActionError(err instanceof Error ? err.message : "Failed to stop simulation.");
      }
    } finally {
      if (mountedRef.current) setSwitchingScenario(false);
    }
  }, [health?.operatingMode, runningExperiment, confirmExperimentStopped, loadRunMetricsAndResults, refreshHistory]);

  const revisitRun = useCallback(
    async (experimentId: string) => {
      const target = history.find((e) => e.id === experimentId);
      if (!target) return;
      setInspectedExperiment(target);
      setSelectedScenarioKey(target.scenarioKey);
      await loadRunMetricsAndResults(target);
    },
    [history, loadRunMetricsAndResults],
  );

  const toggleCompareRun = useCallback((experimentId: string) => {
    setComparedIds((prev) =>
      prev.includes(experimentId)
        ? prev.filter((id) => id !== experimentId)
        : [...prev, experimentId].slice(-4),
    );
  }, []);

  const refreshAll = useCallback(async () => {
    await Promise.all([refreshHistory(), refreshHealthAndLatest(activeId)]);
  }, [refreshHistory, refreshHealthAndLatest, activeId]);

  const healthSnapshot = useMemo(
    () =>
      computeHealthSnapshot({
        health,
        healthError,
        latestSamples,
        loading: healthLoading,
      }),
    [health, healthError, latestSamples, healthLoading],
  );

  const inspectedMetrics = inspectedExperiment
    ? metricsCache[inspectedExperiment.id] ?? null
    : null;

  return {
    readOnly: health?.operatingMode === "READ_ONLY",
    healthSnapshot,
    selectedScenarioKey,
    runningExperiment,
    inspectedExperiment,
    inspectedResults,
    inspectedMetrics,
    history,
    historyLoading,
    historyError,
    switchingScenario,
    actionError,
    policyMode,
    setPolicyMode,
    metricsCache,
    resultsCache,
    comparedIds,
    selectScenario,
    stopActiveScenario,
    revisitRun,
    toggleCompareRun,
    refreshAll,
  };
}
