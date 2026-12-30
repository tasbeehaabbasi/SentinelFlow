import type {
  PredictionEngineStatusDto,
  PredictionHistoryFilters,
  PredictionResultDto,
} from "../types/predictions";
import { fetchBackendHealth } from "./observabilityApi";

// These historical routes are mounted by the monitoring router in both modes.
export const PREDICTION_API_ENABLED = true;

export function getPredictionApiAvailability() {
  return { enabled: true, reason: "Historical prediction API supported" };
}

async function readPredictions(path: string, signal?: AbortSignal): Promise<PredictionResultDto[]> {
  const response = await fetch(path, { signal });
  if (!response.ok) throw new Error(`Prediction history unavailable (HTTP ${response.status})`);
  const body: unknown = await response.json();
  if (!body || typeof body !== "object" || !Array.isArray((body as { predictions?: unknown }).predictions)) {
    throw new Error("Invalid prediction history response.");
  }
  return normalizePredictionList(body);
}

function isPredictionRecord(value: unknown): value is PredictionResultDto {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return typeof row.id === "string" && typeof row.serviceId === "string" &&
    typeof row.createdAt === "string" && Number.isFinite(Date.parse(row.createdAt)) &&
    ["available", "unavailable", "failed"].includes(String(row.status)) &&
    (row.riskScore === null || (typeof row.riskScore === "number" &&
      Number.isFinite(row.riskScore) && row.riskScore >= 0 && row.riskScore <= 1));
}

export function normalizePredictionList(body: unknown): PredictionResultDto[] {
  const rows = Array.isArray(body) ? body :
    body && typeof body === "object" ? (body as { predictions?: unknown }).predictions : [];
  return Array.isArray(rows) ? rows.filter(isPredictionRecord) : [];
}

export async function fetchPredictionEngineStatus(signal?: AbortSignal): Promise<PredictionEngineStatusDto> {
  const health = await fetchBackendHealth(signal);
  const ready = health.components.predictor === "healthy";
  return {
    available: ready,
    loadingStatus: ready ? "loaded" : "unconfigured",
    modelVersion: health.predictionEvidence?.modelVersion ?? null,
    lastSuccessfulPredictionAt: null,
    requestStatus: ready ? "ready" : "pending_api",
    error: ready ? null : "Predictor readiness is unavailable.",
  };
}

export function fetchLatestPredictions(signal?: AbortSignal): Promise<PredictionResultDto[]> {
  return readPredictions("/api/v1/predictions/latest?limit=500", signal);
}

// The latest endpoint returns one row per service. Experiment history has its
// own endpoint, ordered by observation time. Filter the complete result locally.
export async function fetchPredictionHistory(
  filters: PredictionHistoryFilters,
  signal?: AbortSignal,
  experimentId?: string | null,
): Promise<PredictionResultDto[]> {
  if (!experimentId) return [];
  const rows = await fetchExperimentPredictions(experimentId, signal);
  const duration = { "15m": 15, "1h": 60, "6h": 360, "24h": 1440, all: Infinity }[filters.timeRange];
  const cutoff = Date.now() - duration * 60_000;
  return rows.filter((row) =>
    Date.parse(row.createdAt) >= cutoff &&
    (filters.serviceId === "all" || row.serviceId === filters.serviceId) &&
    (filters.riskLabel === "all" || row.riskLabel === filters.riskLabel) &&
    (filters.modelVersion === "all" || row.modelVersion === filters.modelVersion),
  );
}

export async function fetchExperimentPredictions(
  experimentId: string,
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  const path = `/api/v1/experiments/${encodeURIComponent(experimentId)}/predictions`;
  const rows: PredictionResultDto[] = [];
  const seen = new Set<string>();
  const limit = 500;
  let offset = 0;
  for (;;) {
    const response = await fetch(`${path}?limit=${limit}${offset ? `&offset=${offset}` : ""}`, { signal });
    if (!response.ok) throw new Error(`Prediction history unavailable (HTTP ${response.status})`);
    const body: unknown = await response.json();
    if (!body || typeof body !== "object" || !Array.isArray((body as { predictions?: unknown }).predictions)) {
      throw new Error("Invalid prediction history response.");
    }
    const page = (body as { predictions: unknown[] }).predictions;
    for (const row of page) {
      if (!isPredictionRecord(row)) throw new Error("Invalid prediction history record.");
      if (seen.has(row.id)) throw new Error("Prediction history changed during pagination. Please retry.");
      seen.add(row.id);
      rows.push(row);
    }
    if (page.length < limit) return rows;
    offset += page.length;
  }
}

export async function fetchServicePredictions(
  serviceId: string,
  signal?: AbortSignal,
): Promise<PredictionResultDto[]> {
  return (await fetchLatestPredictions(signal)).filter((row) => row.serviceId === serviceId);
}
