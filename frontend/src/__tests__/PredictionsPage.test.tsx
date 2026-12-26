import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { PredictionsPage } from "../pages/PredictionsPage";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("PredictionsPage (Page 4)", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.history.pushState(null, "", "/predictions");
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders all Page 4 sections without calling nonexistent prediction endpoints or fabricating 0% risk", async () => {
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);

      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T10:00:00Z",
          components: { gateway: "healthy", persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/experiments") && url.includes("/results")) {
        return jsonResponse({
          experiment: {
            id: "exp-1",
            name: "Normal Run",
            scenarioKey: "normal",
            policyMode: "fixed",
            status: "completed",
            configuration: {},
            trafficConfig: { users: 12, spawnRate: 4, durationSeconds: 30 },
            runnerId: "locust-1",
            startedAt: "2026-12-24T09:50:00Z",
            endedAt: "2026-12-24T09:50:30Z",
            createdAt: "2026-12-24T09:50:00Z",
            summary: null,
            failureReason: null,
          },
          summary: null,
          restorationStatus: "restored",
          metricSummary: {
            totalSamples: 1,
            staleSampleCount: 0,
            firstObservedAt: "2026-12-24T09:50:10Z",
            lastObservedAt: "2026-12-24T09:50:10Z",
          },
          completeness: {
            evidenceComplete: true,
            droppedCount: 0,
            rejectedCount: 0,
            staleSampleCount: 0,
            lastPersistenceError: null,
            warnings: [],
          },
        });
      }
      if (url.includes("/api/v1/metrics/latest")) {
        const isService = url.includes("source=service");
        return jsonResponse({
          experimentId: "exp-1",
          limit: 40,
          count: 1,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
              source: isService ? "service" : "gateway",
              observedAt: "2026-12-24T09:50:10Z",
              windowStart: null,
              windowEnd: null,
              cpu: isService ? 38.4 : null,
              latencyMs: isService ? null : 64,
              rps: isService ? null : 28.5,
              errorRate: isService ? null : 0.01,
              queueDepth: isService ? null : 2,
              sampleCount: isService ? null : 100,
              isStale: false,
              metadata: {},
            },
          ],
          completeness: {
            evidenceComplete: true,
            sampleCount: 1,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
          },
        });
      }
      if (url.includes("/api/v1/experiments") && !url.includes("/metrics")) {
        return jsonResponse({
          experiments: [
            {
              id: "exp-1",
              name: "Normal Run",
              scenarioKey: "normal",
              policyMode: "fixed",
              status: "completed",
              configuration: {},
              trafficConfig: { users: 12, spawnRate: 4, durationSeconds: 30 },
              runnerId: "locust-1",
              startedAt: "2026-12-24T09:50:00Z",
              endedAt: "2026-12-24T09:50:30Z",
              createdAt: "2026-12-24T09:50:00Z",
              summary: null,
              failureReason: null,
            },
          ],
          count: 1,
          limit: 25,
          offset: 0,
        });
      }
      if (url.includes("/metrics")) {
        const isService = url.includes("source=service");
        return jsonResponse({
          experimentId: "exp-1",
          from: null,
          to: null,
          limit: 200,
          count: 1,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
              source: isService ? "service" : "gateway",
              observedAt: "2026-12-24T09:50:10Z",
              windowStart: null,
              windowEnd: null,
              cpu: isService ? 38.4 : null,
              latencyMs: isService ? null : 64,
              rps: isService ? null : 28.5,
              errorRate: isService ? null : 0.01,
              queueDepth: isService ? null : 2,
              sampleCount: isService ? null : 100,
              isStale: false,
              metadata: {},
            },
          ],
          completeness: {
            evidenceComplete: true,
            sampleCount: 1,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
          },
        });
      }
      return jsonResponse({}, 404);
    });

    const { container } = render(<PredictionsPage />);

    expect(screen.getByRole("heading", { name: "Predictive Intelligence" })).toBeInTheDocument();
    expect(screen.getByText("Prediction API: Pending Backend")).toBeInTheDocument();

    // Latest Risk Estimate never displays 0% when unavailable
    const latestProb = screen.getByTestId("latest-risk-probability");
    expect(latestProb).toHaveTextContent("—");
    expect(latestProb).not.toHaveTextContent("0%");

    // Engine status, side-by-side history + 5 services, historical metrics, and records table
    expect(screen.getByLabelText("Prediction Engine and Model Status")).toBeInTheDocument();
    expect(screen.getByLabelText("Prediction History")).toBeInTheDocument();

    const serviceRisk = screen.getByLabelText("Service-Specific Risk");
    for (const key of ["identity", "core_api", "query", "worker", "heavy_compute"]) {
      expect(
        container.querySelector(`[data-service-risk-row="${key}"]`),
      ).not.toBeNull();
    }
    expect(within(serviceRisk).getByText("Identity Service")).toBeInTheDocument();
    expect(within(serviceRisk).getByText("Heavy Compute Service")).toBeInTheDocument();

    // Historical Metric Relationships uses real backend endpoints
    await waitFor(() => {
      expect(screen.getAllByText("64 ms").length).toBeGreaterThan(0);
      expect(screen.getAllByText("38.4 %").length).toBeGreaterThan(0);
      expect(screen.getByText(/Evidence complete/)).toBeInTheDocument();
    });

    expect(requestedUrls.some((u) => u.includes("/api/v1/metrics/latest"))).toBe(true);
    expect(requestedUrls.some((u) => u.includes("/results"))).toBe(true);

    // Reserved overlay & records table remain honest
    expect(screen.getByLabelText("Reserved Prediction Overlay")).toBeInTheDocument();
    expect(screen.getByLabelText("Detailed Prediction Records")).toBeInTheDocument();

    // Confirm nonexistent /api/v1/predictions* endpoints were NOT called while disabled
    expect(requestedUrls.some((u) => u.includes("/api/v1/predictions"))).toBe(false);
  });

  it("navigates to /predictions via the neural network cluster button", () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({}, 404));
    window.history.pushState(null, "", "/");

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "03 · Predictions" }));
    expect(window.location.pathname).toBe("/predictions");
    expect(screen.getByRole("heading", { name: "Predictive Intelligence" })).toBeInTheDocument();
  });
});
