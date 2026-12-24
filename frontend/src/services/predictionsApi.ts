/**
 * Reserved frontend integration layer for SentinelFlow prediction APIs.
 *
 * Planned routes requested for this page (not mounted yet):
 *   - GET /api/v1/predictions/latest
 *   - GET /api/v1/predictions
 *   - GET /api/v1/services/{serviceId}/predictions
 *   - GET /api/v1/predictions/status
 *
 * BACKEND_SCHEMA.md §4.4 also documents history as
 *   GET /api/v1/experiments/{experimentId}/predictions
 * That helper is included so either contract can be connected without
 * restructuring the page. Shapes follow PredictionResult.to_api_dict()
 * and tolerate a single object, `{ predictions: [] }`, or a service map.
 *
 * While PREDICTION_API_ENABLED is false these helpers do not call the network.
 */
import type {
  PredictionEngineStatusDto,
  PredictionHistoryFilters,
  PredictionResultDto,
} from "../types/predictions";

export const PREDICTION_API_ENABLED = false;

export interface PredictionApiAvailability {
  enabled: boolean;
  reason: string;
}

export function getPredictionApiAvailability(): PredictionApiAvailability {
  if (PREDICTION_API_ENABLED) {
    return { enabled: true, reason: "Prediction API enabled" };
  }
  return {
    enabled: false,
    reason: "Awaiting backend HTTP endpoints (/api/v1/predictions*)",
  };
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as {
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
  return `HTTP ${res.status}`;
}

function isPredictionRecord(value: unknown): value is PredictionResultDto {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return typeof row.serviceId === "string" && typeof row.status === "string";
}

/** Accept the shapes the backend team is most likely to ship. */
export function normalizePredictionList(body: unknown): PredictionResultDto[] {
  if (Array.isArray(body)) {
    return body.filter(isPredictionRecord);
  }
  if (!body || typeof body !== "object") return [];
  const record = body as Record<string, unknown>;
  if (Array.isArray(record.predictions)) {
    return record.predictions.filter(isPredictionRecord);
  }
  if (isPredictionRecord(body)) return [body];
  return Object.values(record).filter(isPredictionRecord);
}

export async function fetchPredictionEngineStatus(
  signal?: AbortSignal,
): Promise<PredictionEngineStatusDto> {
  if (!PREDICTION_API_ENABLED) {
    return {
      available: false,
      loadingStatus: "pending_api",
      modelVersion: null,
      lastSuccessfulPredictionAt: null,
      requestStatus: "pending_api",
      error: "GET /api/v1/predictions/status is not mounted yet.",
    };
  }
  const res = await fetch("/api/v1/predictions/status", { signal });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as PredictionEngineStatusDto;
}

export async function fetchLatestPredictions(
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  if (!PREDICTION_API_ENABLED) return [];
  const res = await fetch("/api/v1/predictions/latest", { signal });
  if (res.status === 404) return [];
  if (!res.ok) throw new Error(await parseError(res));
  return normalizePredictionList(await res.json());
}

export async function fetchPredictionHistory(
  filters: PredictionHistoryFilters,
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  if (!PREDICTION_API_ENABLED) return [];
  const params = new URLSearchParams();
  if (filters.serviceId !== "all") params.set("serviceId", filters.serviceId);
  if (filters.scenarioKey !== "all") params.set("scenarioKey", filters.scenarioKey);
  if (filters.riskLabel !== "all") params.set("riskLabel", filters.riskLabel);
  if (filters.modelVersion !== "all") params.set("modelVersion", filters.modelVersion);
  params.set("timeRange", filters.timeRange);

  const res = await fetch(`/api/v1/predictions?${params.toString()}`, { signal });
  if (!res.ok) throw new Error(await parseError(res));
  return normalizePredictionList(await res.json());
}

export async function fetchServicePredictions(
  serviceId: string,
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  if (!PREDICTION_API_ENABLED) return [];
  const res = await fetch(
    `/api/v1/services/${encodeURIComponent(serviceId)}/predictions`,
    { signal },
  );
  if (!res.ok) throw new Error(await parseError(res));
  return normalizePredictionList(await res.json());
}

/** Schema history route. Not called until PREDICTION_API_ENABLED is turned on. */
export async function fetchExperimentPredictions(
  experimentId: string,
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  if (!PREDICTION_API_ENABLED) return [];
  const res = await fetch(
    `/api/v1/experiments/${encodeURIComponent(experimentId)}/predictions`,
    { signal },
  );
  if (!res.ok) throw new Error(await parseError(res));
  return normalizePredictionList(await res.json());
}
