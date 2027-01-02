import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OverviewRuntimeIndicators, overviewSampleState } from "../components/overview/OverviewRuntimeIndicators";
import { CONSTELLATION_SERVICES } from "../types/constellation";
import type { MetricSample } from "../services/observabilityApi";

function sample(overrides: Partial<MetricSample> = {}): MetricSample {
  return {
    experimentId: null, serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
    source: "gateway", observedAt: new Date().toISOString(), windowStart: null, windowEnd: null,
    cpu: null, latencyMs: 42, rps: 12, errorRate: 0, queueDepth: null,
    sampleCount: 1, isStale: false, metadata: {}, ...overrides,
  };
}

function json(body: unknown) {
  return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

describe("Overview runtime indicators", () => {
  it("labels historical and stale samples even when the response is successful", () => {
    expect(overviewSampleState(sample(), false)).toBe("Historical");
    expect(overviewSampleState(sample({ observedAt: "2020-01-01T00:00:00Z" }), false)).toBe("Historical · stale");
    expect(overviewSampleState(sample({ isStale: true }), true)).toBe("Stale");
    expect(overviewSampleState(sample(), undefined)).toBe("Recent · live unconfirmed");
    expect(overviewSampleState(null, true)).toBe("Unavailable");
  });

  it("distinguishes continuous samples from historical and unavailable rows", () => {
    const continuous = sample({ metadata: { collection_mode: "continuous" } });
    expect(overviewSampleState(continuous, false)).toBe("Live · continuous");
    expect(overviewSampleState({ ...continuous, isStale: true }, false)).toBe("Continuous · stale");
    expect(overviewSampleState({
      ...continuous, metadata: { collection_mode: "continuous", unavailable_reason: "timeout" },
    }, false)).toBe("Unavailable");
    expect(overviewSampleState({ ...continuous, experimentId: "recorded-run" }, false)).toBe("Historical");
  });

  it("renders reported mode and per-service historical availability", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      String(input).includes("/health") ? json({
        status: "healthy", operatingMode: "READ_ONLY",
        components: { gateway: "healthy", adaptiveEnforcement: "disabled" },
        telemetry: { live: false },
      }) : json({ samples: [sample()] }));
    render(<OverviewRuntimeIndicators />);
    await waitFor(() => expect(screen.getByText("Read-only")).toBeInTheDocument());
    const panel = screen.getByLabelText("Runtime indicators");
    expect(within(panel).getByText("Adaptive enforcement · disabled")).toBeInTheDocument();
    expect(within(panel).getAllByText("Historical · health unavailable")).toHaveLength(1);
    expect(within(panel).getAllByText("Unavailable · health unavailable")).toHaveLength(4);
    for (const service of CONSTELLATION_SERVICES) {
      expect(within(panel).getByText(service.displayName)).toBeInTheDocument();
    }
    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      "/api/v1/health", "/api/v1/metrics/latest?limit=100",
    ]);
  });

  it("shows unavailable indicators when requests fail", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("Unavailable"));
    render(<OverviewRuntimeIndicators />);
    await waitFor(() => expect(screen.getAllByText("Unavailable · health unavailable")).toHaveLength(5));
    expect(screen.getByText("Adaptive enforcement · Unavailable")).toBeInTheDocument();
  });
});
