/**
 * Centralized configuration and data-driven types for the SentinelFlow
 * five-service constellation & observability dashboards (Services Page).
 *
 * Service keys, deterministic UUIDv5 IDs, priorities, baseline RPS limits, and
 * workload paths match the real backend contract verbatim:
 * - backend/app/services/profiles.py
 * - backend/app/gateway/config.py
 * - supabase/migrations/0001_monitoring_core_tables.sql
 */

export type ConstellationServiceId =
  | "identity"
  | "core_api"
  | "query"
  | "worker"
  | "heavy_compute";

export type ServicePriority = "critical" | "normal" | "background";

export type ServiceHealthState = "healthy" | "degraded" | "unavailable" | "unknown";

export type DataFreshnessState = "fresh" | "stale" | "unavailable";

export type PreviewPlacement = "bottom" | "left" | "right" | "top";

export interface ServicePreviewMetrics {
  rps: number | null;
  p95LatencyMs: number | null;
  errorRate: number | null;
  dataFreshness: DataFreshnessState;
}

export interface ConstellationServiceConfig {
  readonly id: ConstellationServiceId;
  readonly index: string;
  readonly name: string;
  readonly displayName: string;
  readonly backendServiceId: string;
  readonly priority: ServicePriority;
  readonly baselineRps: number;
  readonly internalUrl: string;
  readonly workloadRoutes: readonly string[];
  readonly responsibility: string;
  readonly primaryChartTitle: string;
  readonly secondaryChartTitle: string;
  readonly tertiaryChartTitle: string;
  readonly dashboardVariant: ConstellationServiceId;
  readonly destinationId: ConstellationServiceId;
  /** Center position as percentage of the 848x480 constellation stage. */
  readonly centerX: number;
  readonly centerY: number;
  /** Hitbox dimensions as percentage of the 848x480 constellation stage. */
  readonly widthPct: number;
  readonly heightPct: number;
  /** Preferred side for the floating desktop/tablet preview panel. */
  readonly previewPlacement: PreviewPlacement;
}

export interface ConstellationServiceData {
  status: ServiceHealthState;
  metrics: ServicePreviewMetrics;
}

export const CONSTELLATION_FRAME_WIDTH = 848;
export const CONSTELLATION_FRAME_HEIGHT = 480;
export const CONSTELLATION_TOTAL_FRAMES = 100;

/**
 * Exact five real backend services mapped clockwise around the static hub.
 * Identity is first and serves as the reference observability dashboard.
 */
export const CONSTELLATION_SERVICES: readonly ConstellationServiceConfig[] = [
  {
    id: "identity",
    index: "01",
    name: "Identity",
    displayName: "Identity Service",
    backendServiceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
    priority: "critical",
    baselineRps: 80,
    internalUrl: "http://127.0.0.1:8001",
    workloadRoutes: ["POST /verify"],
    responsibility:
      "Critical verification path requiring steady, low-latency admission and minimal error variance.",
    primaryChartTitle: "Verification P95 Latency Over Time",
    secondaryChartTitle: "Throughput (RPS) vs Baseline",
    tertiaryChartTitle: "Simulated Service CPU",
    dashboardVariant: "identity",
    destinationId: "identity",
    centerX: 49.94,
    centerY: 11.4,
    widthPct: 9.8,
    heightPct: 18.0,
    previewPlacement: "bottom",
  },
  {
    id: "core_api",
    index: "02",
    name: "Core API",
    displayName: "Core API Service",
    backendServiceId: "e71dc018-0592-50ab-bfe6-3ef74b771f21",
    priority: "critical",
    baselineRps: 60,
    internalUrl: "http://127.0.0.1:8002",
    workloadRoutes: ["POST /process", "GET /items"],
    responsibility:
      "Primary operational gateway service handling bursty writes and read items under tight critical priority.",
    primaryChartTitle: "Burst Throughput (RPS) vs Baseline",
    secondaryChartTitle: "Gateway Queue Depth",
    tertiaryChartTitle: "P95 Latency & Error Ratio",
    dashboardVariant: "core_api",
    destinationId: "core_api",
    centerX: 82.2,
    centerY: 32.19,
    widthPct: 11.6,
    heightPct: 17.5,
    previewPlacement: "left",
  },
  {
    id: "query",
    index: "03",
    name: "Query",
    displayName: "Query Service",
    backendServiceId: "a91fbc44-0ddb-5c7f-b98e-c1958a286bac",
    priority: "normal",
    baselineRps: 100,
    internalUrl: "http://127.0.0.1:8003",
    workloadRoutes: ["GET /search"],
    responsibility:
      "Read-heavy, high-throughput search workload with the largest baseline token bucket budget.",
    primaryChartTitle: "Read Throughput (RPS) Trajectory",
    secondaryChartTitle: "P95 Query Latency",
    tertiaryChartTitle: "Queue Depth Under Load",
    dashboardVariant: "query",
    destinationId: "query",
    centerX: 80.7,
    centerY: 79.0,
    widthPct: 11.6,
    heightPct: 18.5,
    previewPlacement: "left",
  },
  {
    id: "worker",
    index: "04",
    name: "Worker",
    displayName: "Worker Service",
    backendServiceId: "6e43d4f8-3aad-5b94-b8f6-449688e2f751",
    priority: "background",
    baselineRps: 30,
    internalUrl: "http://127.0.0.1:8004",
    workloadRoutes: ["POST /jobs"],
    responsibility:
      "Background job processor designed to absorb queue buildup behind critical and normal traffic.",
    primaryChartTitle: "Background Queue Depth Over Time",
    secondaryChartTitle: "Simulated Worker CPU",
    tertiaryChartTitle: "Job Processing RPS",
    dashboardVariant: "worker",
    destinationId: "worker",
    centerX: 19.6,
    centerY: 78.5,
    widthPct: 11.8,
    heightPct: 19.0,
    previewPlacement: "right",
  },
  {
    id: "heavy_compute",
    index: "05",
    name: "Heavy Compute",
    displayName: "Heavy Compute Service",
    backendServiceId: "0f60def1-d699-5aa8-a208-e6304c0848e3",
    priority: "background",
    baselineRps: 20,
    internalUrl: "http://127.0.0.1:8005",
    workloadRoutes: ["POST /compute"],
    responsibility:
      "Resource-intensive compute workload with the lowest concurrency threshold and fastest saturation signal.",
    primaryChartTitle: "Simulated CPU & Saturation Trend",
    secondaryChartTitle: "P95 Compute Latency",
    tertiaryChartTitle: "Error Rate (Ratio 0–1)",
    dashboardVariant: "heavy_compute",
    destinationId: "heavy_compute",
    centerX: 18.6,
    centerY: 32.08,
    widthPct: 11.6,
    heightPct: 17.5,
    previewPlacement: "right",
  },
] as const;

export const DEFAULT_UNAVAILABLE_SERVICE_DATA: ConstellationServiceData = {
  status: "unknown",
  metrics: {
    rps: null,
    p95LatencyMs: null,
    errorRate: null,
    dataFreshness: "unavailable",
  },
};

export function buildEmptyServiceDataMap(): Record<
  ConstellationServiceId,
  ConstellationServiceData
> {
  return {
    identity: DEFAULT_UNAVAILABLE_SERVICE_DATA,
    core_api: DEFAULT_UNAVAILABLE_SERVICE_DATA,
    query: DEFAULT_UNAVAILABLE_SERVICE_DATA,
    worker: DEFAULT_UNAVAILABLE_SERVICE_DATA,
    heavy_compute: DEFAULT_UNAVAILABLE_SERVICE_DATA,
  };
}
