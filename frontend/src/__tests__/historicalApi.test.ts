import { afterEach, describe, expect, it, vi } from "vitest";
import {
  fetchExperimentPredictions,
  fetchLatestPredictions,
  fetchPredictionEngineStatus,
  fetchPredictionHistory,
} from "../services/predictionsApi";
import { fetchControlEventHistory } from "../services/controllerApi";
import type { PredictionHistoryFilters } from "../types/predictions";
import { computeExperimentMetricsSummary, computeHealthSnapshot } from "../services/simulationApi";
import type { MetricSample } from "../services/observabilityApi";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const prediction = {
  id: "prediction-1", experimentId: "experiment-1", serviceId: "service-1",
  createdAt: new Date().toISOString(), observationWindowStart: "2026-01-01T00:00:00Z",
  observationWindowEnd: "2026-01-01T00:01:00Z", modelVersion: "model-1",
  status: "available", riskScore: 0.5, riskLabel: "elevated", reason: null,
};
const filters: PredictionHistoryFilters = {
  timeRange: "1h", serviceId: "all", scenarioKey: "all",
  riskLabel: "all", modelVersion: "all",
};

afterEach(() => vi.restoreAllMocks());

describe("historical API contracts", () => {
  it("reads mounted prediction routes and filters recorded rows without inventing scores", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      json({ predictions: [prediction, { ...prediction, id: "other", serviceId: "service-2" }] }));
    expect(await fetchLatestPredictions()).toHaveLength(2);
    expect(await fetchPredictionHistory({ ...filters, serviceId: "service-1", riskLabel: "elevated" }, undefined, "experiment-1"))
      .toEqual([prediction]);
    expect(await fetchExperimentPredictions("experiment-1")).toHaveLength(2);
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      "/api/v1/predictions/latest?limit=500",
      "/api/v1/experiments/experiment-1/predictions?limit=500",
      "/api/v1/experiments/experiment-1/predictions?limit=500",
    ]);
  });

  it("distinguishes empty history, failed requests and predictor readiness", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(json({ predictions: [] }))
      .mockResolvedValueOnce(json({}, 503))
      .mockResolvedValueOnce(json({ components: { predictor: "healthy" }, predictionEvidence: { modelVersion: "v1" } }));
    expect(await fetchLatestPredictions()).toEqual([]);
    await expect(fetchLatestPredictions()).rejects.toThrow("503");
    expect(await fetchPredictionEngineStatus()).toMatchObject({ available: true, modelVersion: "v1" });
    expect(String(fetchMock.mock.calls[2][0])).toBe("/api/v1/health");
  });

  it("maps recorded control events without treating proposals as applied", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ events: [{
      id: "event-1", eventType: "policy_proposed", status: "proposed",
      createdAt: "2026-01-01T00:00:00Z", serviceId: "service-1", experimentId: "experiment-1",
      reason: "Recorded proposal", previousPolicy: { rateLimitRps: 80 },
      proposedPolicy: { rateLimitRps: 64 }, appliedPolicy: null,
    }] }));
    expect(await fetchControlEventHistory("experiment-1")).toEqual([expect.objectContaining({
      action: "policy_proposed", status: "proposed", previousRateLimitRps: 80,
      proposedRateLimitRps: 64, appliedRateLimitRps: null,
    })]);
    expect(String(fetchMock.mock.calls[0][0])).toContain("experimentId=experiment-1");
  });

  it("surfaces malformed control history and database unavailability", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(json({}))
      .mockResolvedValueOnce(json({ error: { message: "Persistence unavailable" } }, 503));
    await expect(fetchControlEventHistory()).rejects.toThrow("Invalid control-event");
    await expect(fetchControlEventHistory()).rejects.toThrow("Persistence unavailable");
  });

  it("keeps unmeasured request counts unavailable", () => {
    const sample: MetricSample = {
      experimentId: null, serviceId: "service-1", source: "gateway",
      observedAt: new Date().toISOString(), windowStart: null, windowEnd: null,
      cpu: null, latencyMs: 50, rps: 10, errorRate: 0.1, queueDepth: 4,
      sampleCount: 100, isStale: false, metadata: {},
    };
    const snapshot = computeHealthSnapshot({
      health: { status: "healthy", timestamp: sample.observedAt, components: {}, serviceCount: 5, dataPlaneRouteMounted: true },
      healthError: null, latestSamples: [sample], loading: false,
    });
    expect(snapshot.activeRequests).toBeNull();
    expect(snapshot.rejectedRequests).toBeNull();
    expect(computeExperimentMetricsSummary("experiment-1", [sample])).toMatchObject({
      totalRequestsReceived: null, successfullyProcessedRequests: null, rejectedRequests: null,
    });
  });
});
