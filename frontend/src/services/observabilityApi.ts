/**
 * Typed client for the real SentinelFlow backend `/api/v1` endpoints.
 * Never fabricates metrics or swallows errors into fake healthy states.
 */
import type {
  ConstellationServiceId,
  DataFreshnessState,
  ServiceHealthState,
} from "../types/constellation";

export interface MetricSample {
  experimentId: string | null;
  serviceId: string | null;
  source: "gateway" | "service";
  observedAt: string;
  windowStart: string | null;
  windowEnd: string | null;
  cpu: number | null;
  latencyMs: number | null;
  rps: number | null;
  errorRate: number | null;
  queueDepth: number | null;
  sampleCount: number | null;
  isStale: boolean;
  metadata: Record<string, unknown>;
}

export interface SamplesCompleteness {
  evidenceComplete: boolean;
  sampleCount: number;
  staleSampleCount: number;
  droppedCount: number;
  rejectedCount: number;
  truncated?: boolean;
}

export interface ServiceMetricsResponse {
  serviceId: string;
  serviceKey: string;
  from: string | null;
  to: string | null;
  limit: number;
  count: number;
  samples: MetricSample[];
  completeness: SamplesCompleteness;
}

export interface BackendHealthResponse {
  status: string;
  timestamp: string;
  operatingMode?: "READ_ONLY" | "normal";
  components: {
    gateway?: string;
    registry?: string;
    trafficManager?: string;
    monitoring?: string;
    persistence?: string;
    predictor?: string;
  };
  predictionEvidence?: { modelVersion?: string | null } | null;
  serviceCount: number;
  dataPlaneRouteMounted: boolean;
}

export interface ServiceTelemetryState {
  serviceKey: ConstellationServiceId;
  serviceId: string;
  loading: boolean;
  error: string | null;
  gatewaySamples: MetricSample[];
  serviceSamples: MetricSample[];
  latestGateway: MetricSample | null;
  latestService: MetricSample | null;
  completeness: SamplesCompleteness | null;
  freshness: DataFreshnessState;
  derivedHealth: ServiceHealthState;
  lastFetchedAt: string | null;
}

export const STALE_THRESHOLD_MS = 3000;

export function deriveFreshness(sample: MetricSample | null): DataFreshnessState {
  if (!sample) return "unavailable";
  if (sample.isStale) return "stale";
  const ts = Date.parse(sample.observedAt);
  if (!Number.isFinite(ts)) return "stale";
  return Date.now() - ts > STALE_THRESHOLD_MS ? "stale" : "fresh";
}

export function deriveHealthState(
  latestGateway: MetricSample | null,
  latestService: MetricSample | null,
  error: string | null,
): ServiceHealthState {
  if (error) return "unavailable";
  const primary = latestGateway ?? latestService;
  if (!primary) return "unknown";
  const errorRate = primary.errorRate ?? latestService?.errorRate ?? null;
  const latencyMs = primary.latencyMs ?? latestService?.latencyMs ?? null;
  if ((errorRate !== null && errorRate >= 0.05) || (latencyMs !== null && latencyMs >= 1000)) {
    return "degraded";
  }
  return "healthy";
}

async function parseErrorMessage(response: Response): Promise<string> {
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
    // Non-JSON error body
  }
  return `HTTP ${response.status}`;
}

export async function fetchBackendHealth(
  signal?: AbortSignal,
): Promise<BackendHealthResponse> {
  const response = await fetch("/api/v1/health", { signal });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }
  return (await response.json()) as BackendHealthResponse;
}

export async function fetchServiceMetrics(
  serviceId: string,
  options: { source?: "gateway" | "service"; limit?: number; signal?: AbortSignal } = {},
): Promise<ServiceMetricsResponse> {
  const params = new URLSearchParams();
  if (options.source) params.set("source", options.source);
  params.set("limit", String(options.limit ?? 120));

  const response = await fetch(`/api/v1/services/${encodeURIComponent(serviceId)}/metrics?${params.toString()}`, {
    signal: options.signal,
  });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }
  return (await response.json()) as ServiceMetricsResponse;
}
