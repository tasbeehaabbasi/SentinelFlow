import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { SimulationCenterPage } from "../pages/SimulationCenterPage";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("SimulationCenterPage (Page 3)", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.history.pushState(null, "", "/experiments");
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders Header, 5-metric System Health Monitor, and 6 Scenario Cards with empty animation slots", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T09:00:00Z",
          components: { gateway: "healthy", persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/metrics/latest")) {
        return jsonResponse({
          experimentId: null,
          limit: 20,
          count: 1,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "svc-1",
              source: "gateway",
              observedAt: "2026-12-24T09:00:00Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 42,
              rps: 24.5,
              errorRate: 0.0,
              queueDepth: 2,
              sampleCount: 100,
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
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({ experiments: [], count: 0, limit: 30, offset: 0 });
      }
      return jsonResponse({}, 404);
    });

    const { container } = render(<SimulationCenterPage />);

    expect(screen.getByRole("heading", { name: "Simulation Center" })).toBeInTheDocument();

    const health = screen.getByLabelText("Real-Time System Health Monitor");
    expect(within(health).getByText("Gateway Status")).toBeInTheDocument();
    expect(within(health).getByText("Processing Rate")).toBeInTheDocument();
    expect(within(health).getByText("Active Requests")).toBeInTheDocument();
    expect(within(health).getByText("Rejected Requests")).toBeInTheDocument();
    expect(within(health).getByText("System Latency")).toBeInTheDocument();

    await waitFor(() => {
      expect(within(health).getByText("Online")).toBeInTheDocument();
      expect(within(health).getByText("42 ms")).toBeInTheDocument();
    });

    const expectedTitles = [
      "Normal Load",
      "Ramp-up",
      "Burst",
      "Sustained Load",
      "Controlled Degradation",
      "Recovery",
    ];
    for (const title of expectedTitles) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }

    // No separate "Run Simulation" button
    expect(screen.queryByRole("button", { name: /run simulation/i })).not.toBeInTheDocument();

    // All 6 scenario cards must render without frame animation canvases
    const cards = Array.from(container.querySelectorAll("[data-scenario-card]"));
    expect(cards).toHaveLength(6);
    expect(container.querySelectorAll("[data-animation-slot]")).toHaveLength(0);
  });

  it("starts a simulation on card click and safely stops before switching to another scenario", async () => {
    let experiments: Array<Record<string, unknown>> = [];
    const callOrder: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T09:00:00Z",
          components: { gateway: "healthy", persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/metrics/latest")) {
        return jsonResponse({
          experimentId: null,
          limit: 20,
          count: 0,
          samples: [],
          completeness: {
            evidenceComplete: true,
            sampleCount: 0,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
          },
        });
      }
      if (url.endsWith("/api/v1/experiments") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        const id = `exp-${experiments.length + 1}`;
        callOrder.push(`create:${body.scenarioKey}`);
        const created = {
          id,
          name: body.name,
          scenarioKey: body.scenarioKey,
          policyMode: body.policyMode,
          status: "queued",
          configuration: {},
          trafficConfig: body.trafficConfig,
          runnerId: null,
          startedAt: null,
          endedAt: null,
          createdAt: "2026-12-24T09:00:00Z",
          summary: null,
          failureReason: null,
        };
        experiments = [created, ...experiments];
        return jsonResponse(created, 201);
      }
      if (url.includes("/start") && method === "POST") {
        const id = url.split("/").slice(-2)[0];
        callOrder.push(`start:${id}`);
        experiments = experiments.map((e) =>
          e.id === id ? { ...e, status: "running", startedAt: "2026-12-24T09:00:01Z" } : e,
        );
        return jsonResponse(experiments.find((e) => e.id === id));
      }
      if (url.includes("/stop") && method === "POST") {
        const id = url.split("/").slice(-2)[0];
        callOrder.push(`stop:${id}`);
        experiments = experiments.map((e) =>
          e.id === id ? { ...e, status: "cancelled", endedAt: "2026-12-24T09:00:05Z" } : e,
        );
        return jsonResponse(experiments.find((e) => e.id === id));
      }
      if (url.includes("/results")) {
        const id = url.split("/").slice(-2)[0];
        const exp = experiments.find((e) => e.id === id);
        return jsonResponse({
          experiment: exp,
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
      if (url.includes("/metrics")) {
        return jsonResponse({
          experimentId: "exp-1",
          from: null,
          to: null,
          limit: 1000,
          count: 1,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "svc-1",
              source: "gateway",
              observedAt: "2026-12-24T09:00:01Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 55,
              rps: 30,
              errorRate: 0.02,
              queueDepth: 4,
              sampleCount: 100,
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
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({
          experiments,
          count: experiments.length,
          limit: 30,
          offset: 0,
        });
      }
      return jsonResponse({}, 404);
    });

    const { container } = render(<SimulationCenterPage />);

    const normalCard = container.querySelector('[data-scenario-card="normal"]')!;
    fireEvent.click(normalCard);

    await waitFor(() => {
      expect(within(normalCard as HTMLElement).getByText("Running")).toBeInTheDocument();
    });

    // Switch to Burst: must stop exp-1 before creating & starting exp-2
    const burstCard = container.querySelector('[data-scenario-card="burst"]')!;
    fireEvent.click(burstCard);

    await waitFor(() => {
      expect(within(burstCard as HTMLElement).getByText("Running")).toBeInTheDocument();
    });

    expect(callOrder).toEqual([
      "create:normal",
      "start:exp-1",
      "stop:exp-1",
      "create:burst",
      "start:exp-2",
    ]);
  });

  it("supports History revisit, Side-by-Side Comparison, and cluster navigation to /experiments", async () => {
    const exp1 = {
      id: "exp-1",
      name: "Normal Load · 08:00:00",
      scenarioKey: "normal",
      policyMode: "fixed",
      status: "completed",
      configuration: {},
      trafficConfig: { users: 12, spawnRate: 4, durationSeconds: 30 },
      runnerId: "locust-1",
      startedAt: "2026-12-24T08:00:00Z",
      endedAt: "2026-12-24T08:00:30Z",
      createdAt: "2026-12-24T08:00:00Z",
      summary: null,
      failureReason: null,
    };
    const exp2 = {
      id: "exp-2",
      name: "Burst · 08:05:00",
      scenarioKey: "burst",
      policyMode: "fixed",
      status: "completed",
      configuration: {},
      trafficConfig: { users: 60, spawnRate: 30, durationSeconds: 30 },
      runnerId: "locust-2",
      startedAt: "2026-12-24T08:05:00Z",
      endedAt: "2026-12-24T08:05:30Z",
      createdAt: "2026-12-24T08:05:00Z",
      summary: null,
      failureReason: null,
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T09:00:00Z",
          components: { gateway: "healthy", persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/metrics/latest")) {
        return jsonResponse({
          experimentId: null,
          limit: 20,
          count: 0,
          samples: [],
          completeness: {
            evidenceComplete: true,
            sampleCount: 0,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
          },
        });
      }
      if (url.includes("/results")) {
        const exp = url.includes("exp-2") ? exp2 : exp1;
        return jsonResponse({
          experiment: exp,
          summary: null,
          restorationStatus: "not_required",
          metricSummary: {
            totalSamples: 1,
            staleSampleCount: 0,
            firstObservedAt: exp.startedAt,
            lastObservedAt: exp.endedAt,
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
      if (url.includes("/experiments/exp-1/metrics")) {
        return jsonResponse({
          experimentId: "exp-1",
          from: null,
          to: null,
          limit: 1000,
          count: 1,
          samples: [
            {
              experimentId: "exp-1",
              serviceId: "svc-1",
              source: "gateway",
              observedAt: "2026-12-24T08:00:10Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 35,
              rps: 20,
              errorRate: 0,
              queueDepth: 1,
              sampleCount: 50,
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
      if (url.includes("/experiments/exp-2/metrics")) {
        return jsonResponse({
          experimentId: "exp-2",
          from: null,
          to: null,
          limit: 1000,
          count: 1,
          samples: [
            {
              experimentId: "exp-2",
              serviceId: "svc-1",
              source: "gateway",
              observedAt: "2026-12-24T08:05:10Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 140,
              rps: 45,
              errorRate: 0.04,
              queueDepth: 12,
              sampleCount: 100,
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
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({ experiments: [exp1, exp2], count: 2, limit: 30, offset: 0 });
      }
      return jsonResponse({}, 404);
    });

    window.history.pushState(null, "", "/");
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "02 · Experiments" }));
    expect(window.location.pathname).toBe("/experiments");

    fireEvent.click(screen.getByRole("tab", { name: /^Comparison/i }));
    const comparison = screen.getByLabelText("Side-by-Side Simulation Comparison");
    await waitFor(() => {
      expect(within(comparison).getByText("Incompatible comparison")).toBeInTheDocument();
    });
    expect(within(comparison).queryByText(/Throughput delta/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /^History/i }));
    const historySection = screen.getByLabelText("Simulation History");
    const viewButtons = within(historySection).getAllByRole("button", { name: "View Results" });
    fireEvent.click(viewButtons[0]);

    const resultsSection = screen.getByLabelText("Simulation Results");
    await waitFor(() => {
      expect(within(resultsSection).getByText(/Burst · Burst · 08:05:00/)).toBeInTheDocument();
    });
  });

  it("requests up to 5000 experiment metrics and indicates when results are truncated", async () => {
    const requestedMetricUrls: string[] = [];
    const exp = {
      id: "exp-trunc",
      name: "Long Run",
      scenarioKey: "sustained_load",
      policyMode: "fixed",
      status: "completed",
      configuration: {},
      trafficConfig: { users: 50, spawnRate: 15, durationSeconds: 600 },
      runnerId: "locust-9",
      startedAt: "2026-12-24T08:00:00Z",
      endedAt: "2026-12-24T08:10:00Z",
      createdAt: "2026-12-24T08:00:00Z",
      summary: null,
      failureReason: null,
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T09:00:00Z",
          components: { gateway: "healthy", persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/metrics/latest")) {
        return jsonResponse({ experimentId: null, limit: 20, count: 0, samples: [], completeness: { evidenceComplete: true, sampleCount: 0, staleSampleCount: 0, droppedCount: 0, rejectedCount: 0 } });
      }
      if (url.includes("/api/v1/experiments/exp-trunc/metrics")) {
        requestedMetricUrls.push(url);
        return jsonResponse({
          experimentId: "exp-trunc",
          from: null,
          to: null,
          limit: 5000,
          count: 1,
          samples: [
            {
              experimentId: "exp-trunc",
              serviceId: "svc-1",
              source: "gateway",
              observedAt: "2026-12-24T08:05:00Z",
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 55,
              rps: 40,
              errorRate: 0.0,
              queueDepth: 2,
              sampleCount: 200,
              isStale: false,
              metadata: {},
            },
          ],
          completeness: {
            evidenceComplete: true,
            sampleCount: 5000,
            staleSampleCount: 0,
            droppedCount: 0,
            rejectedCount: 0,
            truncated: true,
          },
        });
      }
      if (url.includes("/api/v1/experiments/exp-trunc/results")) {
        return jsonResponse({
          experiment: exp,
          summary: null,
          restorationStatus: "not_required",
          metricSummary: {
            totalSamples: 6000,
            staleSampleCount: 0,
            firstObservedAt: "2026-12-24T08:00:00Z",
            lastObservedAt: "2026-12-24T08:10:00Z",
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
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({ experiments: [exp], count: 1, limit: 30, offset: 0 });
      }
      return jsonResponse({}, 404);
    });

    render(<SimulationCenterPage />);

    const resultsSection = screen.getByLabelText("Simulation Results");
    await waitFor(() => {
      expect(within(resultsSection).getByText(/truncated at 5,000 sample limit/i)).toBeInTheDocument();
    });
    expect(requestedMetricUrls.some((u) => u.includes("limit=5000"))).toBe(true);
  });

  it("renders backend requestOutcomes including zero values and keeps missing counts unavailable", async () => {
    const { SimulationResultsSection } = await import("../components/simulation/SimulationResultsSection");
    const { computeExperimentMetricsSummary } = await import("../services/simulationApi");

    const baseExp = {
      id: "exp-out-1",
      name: "Normal Run",
      scenarioKey: "normal" as const,
      policyMode: "fixed" as const,
      status: "completed" as const,
      configuration: {},
      trafficConfig: { users: 12, spawnRate: 4, durationSeconds: 20 },
      runnerId: "locust-1",
      startedAt: "2026-12-24T08:00:00Z",
      endedAt: "2026-12-24T08:00:20Z",
      createdAt: "2026-12-24T08:00:00Z",
      summary: null,
      failureReason: null,
    };

    const withOutcomes = computeExperimentMetricsSummary("exp-out-1", [], null, null, {
      totalRequests: 120,
      processedRequests: 118,
      rejectedRequests: 2,
      throttledRequests: 2,
      unavailableServiceRequests: 0,
      downstreamFailures: 0,
      complete: true,
    });

    const { rerender } = render(
      <SimulationResultsSection
        experiment={baseExp}
        results={{
          experiment: baseExp,
          summary: null,
          restorationStatus: "not_required",
          metricSummary: { totalSamples: 100, staleSampleCount: 0, firstObservedAt: null, lastObservedAt: null },
          completeness: { evidenceComplete: true, droppedCount: 0, rejectedCount: 0, staleSampleCount: 0, lastPersistenceError: null, warnings: [] },
        }}
        metrics={withOutcomes}
        onStopActive={vi.fn()}
        stopping={false}
      />,
    );

    const section = screen.getByLabelText("Simulation Results");
    expect(within(section).getByText("120")).toBeInTheDocument();
    expect(within(section).getByText("118")).toBeInTheDocument();
    expect(within(section).getByText("HTTP 429:")).toBeInTheDocument();
    expect(within(section).getByText("HTTP 503:")).toBeInTheDocument();
    expect(within(section).getByText("Downstream Failures:")).toBeInTheDocument();
    expect(within(section).queryByText("Unavailable")).not.toBeInTheDocument();

    const missingOutcomes = computeExperimentMetricsSummary("exp-out-1", [], null, null, {
      totalRequests: null,
      processedRequests: null,
      rejectedRequests: null,
      throttledRequests: null,
      unavailableServiceRequests: null,
      downstreamFailures: null,
      complete: false,
    });

    rerender(
      <SimulationResultsSection
        experiment={baseExp}
        results={null}
        metrics={missingOutcomes}
        onStopActive={vi.fn()}
        stopping={false}
      />,
    );
    expect(within(section).getAllByText("Unavailable").length).toBeGreaterThanOrEqual(3);
  });
});
