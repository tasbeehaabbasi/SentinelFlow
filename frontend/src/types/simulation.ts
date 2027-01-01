import type { ReactNode } from "react";

export type BackendScenarioKey =
  | "normal"
  | "ramp_up"
  | "burst"
  | "sustained_load"
  | "degraded_service"
  | "recovery";

export type PolicyMode = "fixed" | "adaptive";

export type ExperimentStatus =
  | "queued"
  | "starting"
  | "running"
  | "stopping"
  | "completed"
  | "failed"
  | "cancelled"
  | "incomplete";

export interface ScenarioTrafficPreset {
  users: number;
  spawnRate: number;
  durationSeconds: number;
  targetService?: "identity" | "core_api" | "query" | "worker" | "heavy_compute";
  degradeAfterSeconds?: number;
  degradeDurationSeconds?: number;
}

export interface ScenarioFrameSequence {
  basePath: string;
  frameCount: number;
  fps?: number;
}

export interface SimulationScenarioDefinition {
  key: BackendScenarioKey;
  title: string;
  preset: ScenarioTrafficPreset;
  frameSequence: ScenarioFrameSequence;
  /**
   * Optional custom ReactNode/media override for the reserved animation slot.
   */
  animationAsset?: ReactNode | string | null;
}

export const SIMULATION_SCENARIOS: readonly SimulationScenarioDefinition[] = [
  {
    key: "normal",
    title: "Normal Load",
    preset: { users: 12, spawnRate: 4, durationSeconds: 30 },
    frameSequence: {
      basePath: "/scenario-frames/normal",
      frameCount: 96,
      fps: 24,
    },
    animationAsset: null,
  },
  {
    key: "ramp_up",
    title: "Ramp-up",
    preset: { users: 40, spawnRate: 6, durationSeconds: 40 },
    frameSequence: {
      basePath: "/scenario-frames/ramp_up",
      frameCount: 72,
      fps: 24,
    },
    animationAsset: null,
  },
  {
    key: "burst",
    title: "Burst",
    preset: { users: 60, spawnRate: 30, durationSeconds: 30 },
    frameSequence: {
      basePath: "/scenario-frames/burst",
      frameCount: 96,
      fps: 24,
    },
    animationAsset: null,
  },
  {
    key: "sustained_load",
    title: "Sustained Load",
    preset: { users: 50, spawnRate: 15, durationSeconds: 45 },
    frameSequence: {
      basePath: "/scenario-frames/sustained_load",
      frameCount: 72,
      fps: 24,
    },
    animationAsset: null,
  },
  {
    key: "degraded_service",
    title: "Controlled Degradation",
    preset: {
      users: 28,
      spawnRate: 10,
      durationSeconds: 35,
      targetService: "heavy_compute",
      degradeAfterSeconds: 5,
    },
    frameSequence: {
      basePath: "/scenario-frames/degraded_service",
      frameCount: 72,
      fps: 24,
    },
    animationAsset: null,
  },
  {
    key: "recovery",
    title: "Recovery",
    preset: {
      users: 32,
      spawnRate: 10,
      durationSeconds: 30,
      targetService: "heavy_compute",
      degradeAfterSeconds: 7,
      degradeDurationSeconds: 15,
    },
    frameSequence: {
      basePath: "/scenario-frames/recovery",
      frameCount: 100,
      fps: 24,
    },
    animationAsset: null,
  },
] as const;

export const SCENARIO_TITLE_BY_KEY: Record<BackendScenarioKey, string> = {
  normal: "Normal Load",
  ramp_up: "Ramp-up",
  burst: "Burst",
  sustained_load: "Sustained Load",
  degraded_service: "Controlled Degradation",
  recovery: "Recovery",
};

export interface ExperimentRecordDto {
  id: string;
  name: string;
  scenarioKey: BackendScenarioKey;
  policyMode: PolicyMode;
  status: ExperimentStatus;
  configuration: Record<string, unknown>;
  trafficConfig: ScenarioTrafficPreset;
  runnerId: string | null;
  startedAt: string | null;
  endedAt: string | null;
  createdAt: string;
  summary: Record<string, unknown> | null;
  failureReason: string | null;
}

export interface RequestOutcomesDto {
  totalRequests: number | null;
  processedRequests: number | null;
  rejectedRequests: number | null;
  throttledRequests: number | null;
  unavailableServiceRequests: number | null;
  downstreamFailures: number | null;
  complete: boolean;
}

export interface ExperimentResultsDto {
  experiment: ExperimentRecordDto;
  summary: Record<string, unknown> | null;
  restorationStatus: string;
  requestOutcomes?: RequestOutcomesDto | null;
  metricSummary: {
    totalSamples: number;
    staleSampleCount: number;
    firstObservedAt: string | null;
    lastObservedAt: string | null;
  };
  completeness: {
    evidenceComplete: boolean;
    droppedCount: number;
    rejectedCount: number;
    staleSampleCount: number;
    lastPersistenceError: string | null;
    warnings: string[];
  };
}

export type GatewayOperationalStatus = "Online" | "Busy" | "Overloaded" | "Unavailable";

export interface SystemHealthSnapshot {
  gatewayStatus: GatewayOperationalStatus;
  processingRateRps: number | null;
  activeRequests: number | null;
  rejectedRequests: number | null;
  systemLatencyMs: number | null;
  errorRate: number | null;
  loading: boolean;
  error: string | null;
  lastUpdatedAt: string | null;
}

export interface SimulationRunMetricsSummary {
  experimentId: string;
  totalRequestsReceived: number | null;
  successfullyProcessedRequests: number | null;
  rejectedRequests: number | null;
  averageLatencyMs: number | null;
  peakLatencyMs: number | null;
  throughputRps: number | null;
  errorRate: number | null;
  peakCpuPct: number | null;
  http429Count: number | null;
  http503Count: number | null;
  downstreamFailures?: number | null;
  requestOutcomesComplete?: boolean;
  sampleCount: number;
  truncated?: boolean;
}
