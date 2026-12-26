import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { peakInsight, trendInsight } from "../components/analytics/analyticsInsights";
import App from "../App";
import { AnalyticsPage } from "../pages/AnalyticsPage";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("analytics insights", () => {
  it("describes a latency increase only from ordered samples", () => {
    expect(trendInsight([10, 12, 40, 48], "Latency", "ms").text).toBe(
      "Latency increased during the selected interval.",
    );
    expect(trendInsight([40], "Latency", "ms").status).toBe("insufficient");
  });

  it("names the service with the highest measured error rate", () => {
    const text = peakInsight(
      [
        { serviceName: "Identity Service", value: 0.01 },
        { serviceName: "Query Service", value: 0.2 },
      ],
      "error rate",
      (value) => value.toFixed(3),
    ).text;
    expect(text).toContain("Query Service recorded the highest error rate");
  });
});

describe("AnalyticsPage", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.history.pushState(null, "", "/analytics");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders measured history and keeps unsupported comparisons unlabeled as results", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/experiments") && url.includes("/results")) {
        return jsonResponse({
          experiment: {
            id: "exp-1",
            name: "Burst run",
            scenarioKey: "burst",
            policyMode: "fixed",
            status: "completed",
            configuration: {},
            trafficConfig: { users: 20, spawnRate: 4, durationSeconds: 30 },
            runnerId: null,
            startedAt: "2026-12-24T09:00:00Z",
            endedAt: "2026-12-24T09:00:30Z",
            createdAt: "2026-12-24T09:00:00Z",
            summary: null,
            failureReason: null,
          },
          summary: null,
          restorationStatus: "not_required",
          metricSummary: {
            totalSamples: 2,
            staleSampleCount: 0,
            firstObservedAt: "2026-12-24T09:00:01Z",
            lastObservedAt: "2026-12-24T09:00:02Z",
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
      if (url.includes("/api/v1/experiments") && url.includes("/metrics")) {
        return jsonResponse({
          experimentId: "exp-1",
          from: null,
          to: null,
          limit: 500,
          count: 2,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
              source: "gateway",
              observedAt: "2026-12-24T09:00:01Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 20,
              rps: 10,
              errorRate: 0.01,
              queueDepth: 0,
              sampleCount: 10,
              isStale: false,
              metadata: {},
            },
            {
              experimentId: "exp-1",
              serviceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
              source: "gateway",
              observedAt: "2026-12-24T09:00:02Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 80,
              rps: 12,
              errorRate: 0.02,
              queueDepth: 1,
              sampleCount: 12,
              isStale: false,
              metadata: {},
            },
          ],
          completeness: {
            evidenceComplete: true,
            sampleCount: 2,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
          },
        });
      }
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({
          experiments: [
            {
              id: "exp-1",
              name: "Burst run",
              scenarioKey: "burst",
              policyMode: "fixed",
              status: "completed",
              configuration: {},
              trafficConfig: { users: 20, spawnRate: 4, durationSeconds: 30 },
              runnerId: null,
              startedAt: "2026-12-24T09:00:00Z",
              endedAt: "2026-12-24T09:00:30Z",
              createdAt: "2026-12-24T09:00:00Z",
              summary: null,
              failureReason: null,
            },
          ],
          count: 1,
          limit: 50,
          offset: 0,
        });
      }
      return jsonResponse({}, 404);
    });

    render(<AnalyticsPage />);
    expect(screen.getByRole("heading", { name: "Analytics" })).toBeInTheDocument();
    expect(screen.getByText("Fixed versus adaptive runs")).toBeInTheDocument();
    expect(screen.getByText("Fixed baseline policy")).toBeInTheDocument();
    expect(screen.getByLabelText("Historical Metric Relationships")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("Latency increased during the selected interval.")).toBeInTheDocument();
      expect(screen.getByText("2026-12-24T09:00:01Z")).toBeInTheDocument();
    });
    expect(screen.queryByText(/interventions were followed/i)).not.toBeInTheDocument();
  });

  it("navigates to Analytics from the neural network cluster button", () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({}, 404));
    window.history.pushState(null, "", "/");
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "05 · Analytics" }));
    expect(window.location.pathname).toBe("/analytics");
    expect(screen.getByRole("heading", { name: "Analytics" })).toBeInTheDocument();
  });
});
