import type { ConstellationServiceId } from "./constellation";
import type { BackendScenarioKey } from "./simulation";

export type PredictionStatus = "available" | "unavailable" | "failed";
export type PredictionRiskLabel = "low" | "watch" | "elevated" | "critical";

/**
 * Matches backend `PredictionResult.to_api_dict()` in `backend/app/predictor/contracts.py`.
 */
export interface PredictionResultDto {
  id: string;
  experimentId: string | null;
  serviceId: string;
  createdAt: string;
  observationWindowStart: string;
  observationWindowEnd: string;
  modelVersion: string | null;
  status: PredictionStatus;
  riskScore: number | null;
  /** Optional UI category from the API. Known bands are low / watch / elevated / critical. */
  riskLabel: string | null;
  reason: string | null;
  /** Optional future enrichment when joined with experiment/service metadata */
  scenarioKey?: BackendScenarioKey | null;
  serviceKey?: ConstellationServiceId | null;
}

export interface PredictionEngineStatusDto {
  available: boolean;
  loadingStatus: "loaded" | "unconfigured" | "failed" | "pending_api";
  modelVersion: string | null;
  lastSuccessfulPredictionAt: string | null;
  requestStatus: "ready" | "pending_api" | "error";
  error: string | null;
}

export interface ServiceRiskBreakdownItem {
  serviceId: string;
  serviceKey: ConstellationServiceId;
  displayName: string;
  latest: PredictionResultDto | null;
  previousRiskScore: number | null;
  riskDelta: number | null;
}

export interface PredictionHistoryFilters {
  timeRange: "15m" | "1h" | "6h" | "24h" | "all";
  serviceId: string | "all";
  scenarioKey: BackendScenarioKey | "all";
  riskLabel: PredictionRiskLabel | "all";
  modelVersion: string | "all";
}
