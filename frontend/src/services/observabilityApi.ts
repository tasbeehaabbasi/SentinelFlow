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

export interface ServiceProfileResponse {
  id: string;
  key: string;
  priority: "critical" | "normal" | "background";
  configuredRpsLimit: number;
}

export async function fetchServiceProfiles(signal?: AbortSignal): Promise<ServiceProfileResponse[]> {
  const response = await fetch("/api/v1/services", { signal });
  if (!response.ok) throw new Error(await parseErrorMessage(response));
  const body = await response.json() as { services?: ServiceProfileResponse[] };
  if (!Array.isArray(body.services)) throw new Error("Invalid service profile response.");
  return body.services.filter((row) => row && typeof row.id === "string" && typeof row.key === "string" &&
    ["critical", "normal", "background"].includes(row.priority) &&
    Number.isFinite(row.configuredRpsLimit) && row.configuredRpsLimit > 0);
}

export interface BackendHealthResponse {
  status: string;
  timestamp: string;
  operatingMode?: "READ_ONLY" | "normal";
  components: {
    gateway?: string;
    database?: string;
    databaseReadOnlyProtection?: string;
    liveCollection?: string;
    registry?: string;
    trafficManager?: string;
    monitoring?: string;
    persistence?: string;
    predictor?: string;
    controllerDispatch?: string;
    adaptiveEnforcement?: string;
  };
  predictionEvidence?: { modelVersion?: string | null } | null;
  adaptiveController?: { activeExperiments?: string[] } | null;
  adaptivePolicyEnforcement?: { enabled?: boolean; mode?: string } | null;
  telemetry?: { latestObservedAt?: string | null; freshness?: string; live?: boolean } | null;
  serviceCount?: number;
  dataPlaneRouteMounted: boolean;
}

export interface ServiceTelemetryState {
  serviceKey: ConstellationServiceId;
  serviceId: string;
  loading: boolean;
  error: string | null;
  gatewayHistoryError?: string | null;
  serviceHistoryError?: string | null;
  gatewayHistoryTruncated?: boolean;
  serviceHistoryTruncated?: boolean;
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

export function isContinuousSample(sample: MetricSample | null): boolean {
  return sample?.experimentId === null && sample.metadata?.collection_mode === "continuous";
}

export function newestSample(...samples: (MetricSample | null)[]): MetricSample | null {
  return samples.filter((s): s is MetricSample => s !== null && Number.isFinite(Date.parse(s.observedAt)))
    .reduce<MetricSample | null>((best, sample) =>
      !best || Date.parse(sample.observedAt) > Date.parse(best.observedAt) ? sample : best, null);
}

export function deriveFreshness(sample: MetricSample | null): DataFreshnessState {
  if (!sample) return "unavailable";
  if (sample.isStale) return "stale";
  const ts = Date.parse(sample.observedAt);
  if (!Number.isFinite(ts)) return "stale";
  const age = Date.now() - ts;
  return age < 0 || age > STALE_THRESHOLD_MS ? "stale" : "fresh";
}

export function deriveHealthState(
  latestGateway: MetricSample | null,
  latestService: MetricSample | null,
  error: string | null,
): ServiceHealthState {
  if (error) return "unavailable";
  const primary = latestGateway ?? latestService;
  if (!primary) return "unknown";
  if (deriveFreshness(primary) !== "fresh") return "unknown";
  const errorRate = primary.errorRate ?? latestService?.errorRate ?? null;
  const latencyMs = primary.latencyMs ?? latestService?.latencyMs ?? null;
  if (errorRate === null && latencyMs === null) return "unknown";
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
  options: { source?: "gateway" | "service"; scope?: "continuous" | "experiment"; limit?: number; from?: string; signal?: AbortSignal } = {},
): Promise<ServiceMetricsResponse> {
  const params = new URLSearchParams();
  if (options.source) params.set("source", options.source);
  if (options.scope) params.set("scope", options.scope);
  if (options.from) params.set("from", options.from);
  params.set("limit", String(options.limit ?? 120));

  const response = await fetch(`/api/v1/services/${encodeURIComponent(serviceId)}/metrics?${params.toString()}`, {
    signal: options.signal,
  });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }
  return (await response.json()) as ServiceMetricsResponse;
}

export async function fetchLatestServiceMetrics(
  signal?: AbortSignal,
  options: { scope?: "continuous" | "experiment" } = {},
): Promise<MetricSample[]> {
  const params = new URLSearchParams({ limit: "100" });
  if (options.scope) params.set("scope", options.scope);
  const response = await fetch(`/api/v1/metrics/latest?${params.toString()}`, { signal });
  if (!response.ok) throw new Error(await parseErrorMessage(response));
  const body = await response.json() as { samples?: MetricSample[] };
  if (!Array.isArray(body.samples)) throw new Error("Invalid latest metrics response.");
  return body.samples;
}
