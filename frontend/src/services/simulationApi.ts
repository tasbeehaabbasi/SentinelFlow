/**
 * Typed REST client for SentinelFlow Simulation Center (/api/v1/experiments & /metrics).
 * Reuses real backend endpoints only and never fabricates metrics or HTTP 429/503 counts.
 */
import type {
  BackendHealthResponse,
  MetricSample,
  SamplesCompleteness,
} from "./observabilityApi";
import type {
  BackendScenarioKey,
  ExperimentRecordDto,
  ExperimentResultsDto,
  ExperimentStatus,
  GatewayOperationalStatus,
  PolicyMode,
  RequestOutcomesDto,
  ScenarioTrafficPreset,
  SimulationRunMetricsSummary,
  SystemHealthSnapshot,
} from "../types/simulation";

export const ACTIVE_EXPERIMENT_STATUSES: ReadonlySet<ExperimentStatus> = new Set([
  "starting",
  "running",
  "stopping",
]);

export const TERMINAL_EXPERIMENT_STATUSES: ReadonlySet<ExperimentStatus> = new Set([
  "completed",
  "failed",
  "cancelled",
  "incomplete",
]);

async function parseApiError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      error?: { code?: string; message?: string };
    };
    if (body?.error?.message) {
      return body.error.code
        ? `${body.error.code}: ${body.error.message}`
        : body.error.message;
    }
  } catch {
    // Non-JSON error response
  }
  return `HTTP ${response.status}`;
}

export interface ExperimentsListResponse {
  experiments: ExperimentRecordDto[];
  count: number;
  limit: number;
  offset: number;
}

export interface LatestMetricsResponse {
  experimentId: string | null;
  limit: number;
  count: number;
  samples: MetricSample[];
  completeness: SamplesCompleteness;
}

export interface ExperimentMetricsResponse {
  experimentId: string;
  from: string | null;
  to: string | null;
  limit: number;
  count: number;
  samples: MetricSample[];
  completeness: SamplesCompleteness;
}

export async function listExperiments(
  options: { limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<ExperimentsListResponse> {
  const params = new URLSearchParams();
  params.set("limit", String(options.limit ?? 50));
  if (options.offset !== undefined) params.set("offset", String(options.offset));

  const res = await fetch(`/api/v1/experiments?${params.toString()}`, {
    signal: options.signal,
  });
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentsListResponse;
}

/** The catalogue count is per page. Stop on a short page or a repeated ID. */
export async function listAnalyticsExperiments(signal?: AbortSignal) {
  const experiments: ExperimentRecordDto[] = [];
  const seen = new Set<string>();
  const limit = 50;
  for (let page = 0; page < 100; page++) {
    const response = await listExperiments({ limit, offset: page * limit, signal });
    if (!Array.isArray(response.experiments) || response.offset !== page * limit) {
      return { experiments, complete: false };
    }
    for (const row of response.experiments) {
      if (seen.has(row.id)) return { experiments, complete: false };
      seen.add(row.id);
      experiments.push(row);
    }
    if (response.experiments.length < limit) return { experiments, complete: true };
  }
  return { experiments, complete: false };
}

export async function createExperiment(payload: {
  name: string;
  scenarioKey: BackendScenarioKey;
  policyMode: PolicyMode;
  trafficConfig: ScenarioTrafficPreset;
}): Promise<ExperimentRecordDto> {
  const res = await fetch("/api/v1/experiments", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentRecordDto;
}

export async function getExperiment(
  experimentId: string,
  signal?: AbortSignal,
): Promise<ExperimentRecordDto> {
  const res = await fetch(`/api/v1/experiments/${encodeURIComponent(experimentId)}`, {
    signal,
  });
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentRecordDto;
}

export async function startExperiment(experimentId: string): Promise<ExperimentRecordDto> {
  const res = await fetch(
    `/api/v1/experiments/${encodeURIComponent(experimentId)}/start`,
    { method: "POST" },
  );
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentRecordDto;
}

export async function stopExperiment(experimentId: string): Promise<ExperimentRecordDto> {
  const res = await fetch(
    `/api/v1/experiments/${encodeURIComponent(experimentId)}/stop`,
    { method: "POST" },
  );
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentRecordDto;
}

export async function getExperimentResults(
  experimentId: string,
  signal?: AbortSignal,
): Promise<ExperimentResultsDto> {
  const res = await fetch(
    `/api/v1/experiments/${encodeURIComponent(experimentId)}/results`,
    { signal },
  );
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentResultsDto;
}

export async function getExperimentMetrics(
  experimentId: string,
  options: { source?: "gateway" | "service"; serviceId?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<ExperimentMetricsResponse> {
  const params = new URLSearchParams();
  if (options.source) params.set("source", options.source);
  if (options.serviceId) params.set("serviceId", options.serviceId);
  params.set("limit", String(options.limit ?? 5000));

  const res = await fetch(
    `/api/v1/experiments/${encodeURIComponent(experimentId)}/metrics?${params.toString()}`,
    { signal: options.signal },
  );
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as ExperimentMetricsResponse;
}

export async function getLatestMetrics(
  options: { experimentId?: string; source?: "gateway" | "service"; limit?: number; signal?: AbortSignal } = {},
): Promise<LatestMetricsResponse> {
  const params = new URLSearchParams();
  if (options.experimentId) params.set("experimentId", options.experimentId);
  if (options.source) params.set("source", options.source);
  params.set("limit", String(options.limit ?? 20));

  const res = await fetch(`/api/v1/metrics/latest?${params.toString()}`, {
    signal: options.signal,
  });
  if (!res.ok) throw new Error(await parseApiError(res));
  return (await res.json()) as LatestMetricsResponse;
}

/**
 * Derive the 5-metric System Health snapshot from real /api/v1/health and latest gateway samples.
 * Never fabricates measurements when samples or backend are absent.
 */
export function computeHealthSnapshot(args: {
  health: BackendHealthResponse | null;
  healthError: string | null;
  latestSamples: MetricSample[];
  loading: boolean;
}): SystemHealthSnapshot {
  const { health, healthError, latestSamples, loading } = args;

  if (healthError || !health) {
    return {
      gatewayStatus: "Unavailable",
      processingRateRps: null,
      activeRequests: null,
      rejectedRequests: null,
      systemLatencyMs: null,
      errorRate: null,
      loading,
      error: healthError,
      lastUpdatedAt: null,
    };
  }

  // Keep most recent gateway sample per serviceId
  const latestByService = new Map<string, MetricSample>();
  for (const sample of latestSamples) {
    if (sample.source !== "gateway" || !sample.serviceId) continue;
    const prev = latestByService.get(sample.serviceId);
    if (!prev || Date.parse(sample.observedAt) >= Date.parse(prev.observedAt)) {
      latestByService.set(sample.serviceId, sample);
    }
  }

  const perService = Array.from(latestByService.values());
  if (perService.length === 0) {
    const gatewayStatus: GatewayOperationalStatus =
      health.status === "healthy" ? "Online" : "Busy";
    return {
      gatewayStatus,
      processingRateRps: null,
      activeRequests: null,
      rejectedRequests: null,
      systemLatencyMs: null,
      errorRate: null,
      loading,
      error: null,
      lastUpdatedAt: null,
    };
  }

  const rpsValues = perService
    .map((s) => s.rps)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const queueValues = perService
    .map((s) => s.queueDepth)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const latencyValues = perService
    .map((s) => s.latencyMs)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const errorValues = perService
    .map((s) => s.errorRate)
    .filter((v): v is number => v !== null && Number.isFinite(v));

  const processingRateRps =
    rpsValues.length > 0 ? rpsValues.reduce((acc, v) => acc + v, 0) : null;
  // Queue depth measures waiting requests, not all active requests.
  const activeRequests = null;
  const systemLatencyMs =
    latencyValues.length > 0 ? Math.max(...latencyValues) : null;
  const errorRate =
    errorValues.length > 0
      ? errorValues.reduce((acc, v) => acc + v, 0) / errorValues.length
      : null;

  const queueDepth = queueValues.length > 0 ? queueValues.reduce((acc, v) => acc + v, 0) : null;

  let gatewayStatus: GatewayOperationalStatus = "Online";
  if (
    health.status !== "healthy" ||
    (errorRate !== null && errorRate >= 0.05) ||
    (systemLatencyMs !== null && systemLatencyMs >= 1000) ||
    (queueDepth !== null && queueDepth >= 120)
  ) {
    gatewayStatus = "Overloaded";
  } else if (
    (queueDepth !== null && queueDepth > 15) ||
    (processingRateRps !== null && processingRateRps > 60)
  ) {
    gatewayStatus = "Busy";
  }

  const latestObserved = perService
    .map((s) => s.observedAt)
    .sort()
    .slice(-1)[0] ?? health.timestamp;

  return {
    gatewayStatus,
    processingRateRps,
    activeRequests,
    rejectedRequests: null,
    systemLatencyMs,
    errorRate,
    loading,
    error: null,
    lastUpdatedAt: latestObserved,
  };
}

/**
 * Aggregate real persisted metric_samples for a single experiment run.
 * Does not invent HTTP 429 or 503 counts unless present in backend summary.
 */
function validOutcomeCount(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

export function computeExperimentMetricsSummary(
  experimentId: string,
  samples: MetricSample[],
  summary?: Record<string, unknown> | null,
  completeness?: SamplesCompleteness | null,
  requestOutcomes?: RequestOutcomesDto | null,
): SimulationRunMetricsSummary {
  const gw = samples.filter((s) => s.source === "gateway");
  const svc = samples.filter((s) => s.source === "service");

  const rpsVals = gw.map((s) => s.rps).filter((v): v is number => v !== null && Number.isFinite(v));
  const latVals = gw
    .map((s) => s.latencyMs)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const errVals = gw
    .map((s) => s.errorRate)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  const cpuVals = svc
    .map((s) => s.cpu)
    .filter((v): v is number => v !== null && Number.isFinite(v));

  const rawOutcomes: Partial<RequestOutcomesDto> | null =
    requestOutcomes ??
    (summary && typeof summary.requestOutcomes === "object" && summary.requestOutcomes !== null
      ? (summary.requestOutcomes as Partial<RequestOutcomesDto>)
      : null);

  const totalRequestsReceived = rawOutcomes ? validOutcomeCount(rawOutcomes.totalRequests) : null;
  const successfullyProcessedRequests = rawOutcomes
    ? validOutcomeCount(rawOutcomes.processedRequests)
    : null;
  const rejectedRequests = rawOutcomes ? validOutcomeCount(rawOutcomes.rejectedRequests) : null;
  const throttledCount = rawOutcomes ? validOutcomeCount(rawOutcomes.throttledRequests) : null;
  const unavailableCount = rawOutcomes
    ? validOutcomeCount(rawOutcomes.unavailableServiceRequests)
    : null;
  const downstreamFailures = rawOutcomes ? validOutcomeCount(rawOutcomes.downstreamFailures) : null;
  const requestOutcomesComplete =
    rawOutcomes && typeof rawOutcomes.complete === "boolean" ? rawOutcomes.complete : undefined;

  const raw429 =
    throttledCount !== null
      ? throttledCount
      : summary && typeof summary.http429Count === "number"
        ? summary.http429Count
        : null;
  const raw503 =
    unavailableCount !== null
      ? unavailableCount
      : summary && typeof summary.http503Count === "number"
        ? summary.http503Count
        : null;

  return {
    experimentId,
    totalRequestsReceived,
    successfullyProcessedRequests,
    rejectedRequests,
    averageLatencyMs:
      latVals.length > 0 ? latVals.reduce((a, b) => a + b, 0) / latVals.length : null,
    peakLatencyMs: latVals.length > 0 ? Math.max(...latVals) : null,
    throughputRps:
      rpsVals.length > 0 ? rpsVals.reduce((a, b) => a + b, 0) / rpsVals.length : null,
    errorRate:
      errVals.length > 0 ? errVals.reduce((a, b) => a + b, 0) / errVals.length : null,
    peakCpuPct: cpuVals.length > 0 ? Math.max(...cpuVals) : null,
    http429Count: raw429,
    http503Count: raw503,
    downstreamFailures,
    requestOutcomesComplete,
    sampleCount: samples.length,
    truncated: completeness?.truncated === true,
  };
}
