import { fireEvent, render, screen, waitFor, cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnalyticsPage } from "../pages/AnalyticsPage";
import { historicalQuality } from "../hooks/useAnalyticsDashboard";
import { listAnalyticsExperiments } from "../services/simulationApi";
import type { MetricSample } from "../services/observabilityApi";

const response = (body: unknown) => ({ ok: true, json: async () => body });
const run = (id: string) => ({
  id, name: id, scenarioKey: "burst", policyMode: "fixed", status: "completed",
  configuration: {}, trafficConfig: { users: 2, spawnRate: 1, durationSeconds: 30 },
  startedAt: null, endedAt: null, createdAt: "2026-01-01T00:00:00Z",
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Analytics historical scope", () => {
  it("loads catalogue pages and detects repeated pages", async () => {
    const first = Array.from({ length: 50 }, (_, i) => run(String(i)));
    const fetchMock = vi.fn(async (input: string) => {
      const offset = Number(new URL(input, "http://local").searchParams.get("offset"));
      return response({ experiments: offset === 0 ? first : [run("50")], offset, limit: 50 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const loaded = await listAnalyticsExperiments();
    expect(loaded.complete).toBe(true);
    expect(loaded.experiments).toHaveLength(51);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockImplementation(async (input: string) => response({
      experiments: first, offset: Number(new URL(input, "http://local").searchParams.get("offset")), limit: 50,
    }));
    expect((await listAnalyticsExperiments()).complete).toBe(false);
  });

  it("labels old, flagged and invalid timestamps without inventing freshness", () => {
    const sample = { observedAt: "2026-01-01T00:00:00Z", isStale: false } as MetricSample;
    const now = Date.parse(sample.observedAt) + 3000;
    expect(historicalQuality(sample, now)).toBe("historical");
    expect(historicalQuality(sample, now + 1)).toBe("stale");
    expect(historicalQuality({ ...sample, isStale: true }, now)).toBe("stale");
    expect(historicalQuality({ ...sample, observedAt: "invalid" }, now)).toBe("unavailable");
  });

  it("shares both selectors and handles empty and truncated responses", async () => {
    const fetchMock = vi.fn(async (input: string) => {
      const url = new URL(input, "http://local");
      if (url.pathname === "/api/v1/experiments") return response({ experiments: [run("a"), run("b")], offset: 0, limit: 50 });
      if (url.pathname.endsWith("/results")) return response({ experiment: run("b"),
        metricSummary: { totalSamples: 0, staleSampleCount: 0 }, completeness: { evidenceComplete: false } });
      return response({ samples: [], limit: 5000, completeness: { truncated: true } });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AnalyticsPage />);
    await waitFor(() => expect(screen.getByLabelText("Select analytics experiment")).toHaveValue("a"));
    expect(screen.getByLabelText("Select experiment run")).toHaveValue("a");
    fireEvent.change(screen.getByLabelText("Select experiment run"), { target: { value: "b" } });
    fireEvent.change(screen.getByLabelText("Select monitoring service"), { target: { value: "query" } });
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) =>
      url.includes("/b/metrics") && url.includes("serviceId=a91fbc44"))).toBe(true));
    expect(screen.getByLabelText("Select analytics experiment")).toHaveValue("b");
    expect(screen.getByLabelText("Select analytics service")).toHaveValue("query");
    await screen.findByText(/The API limit was reached/);
    expect(screen.getByText("No historical samples for this service and selection.")).toBeInTheDocument();
  });
});
