import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ObservabilityChart } from "../components/observability/ObservabilityChart";
import { useServicesObservability } from "../hooks/useServicesObservability";
import { ServicesPage } from "../pages/ServicesPage";
import type { MetricSample } from "../services/observabilityApi";
import { CONSTELLATION_SERVICES } from "../types/constellation";

const NOW = Date.parse("2026-12-29T12:00:00Z");
const sample: MetricSample = {
  experimentId: null, serviceId: CONSTELLATION_SERVICES[0].backendServiceId, source: "service",
  observedAt: "2026-12-29T11:59:00Z", windowStart: null, windowEnd: null,
  cpu: 8, latencyMs: null, errorRate: null, rps: 0, queueDepth: null,
  sampleCount: 0, isStale: true, metadata: { collection_mode: "continuous" },
};

function mockApi() {
  const fetchMock = vi.fn(async (input: string) => {
    const url = new URL(input, "http://localhost");
    const body = url.pathname.endsWith("/health")
      ? { status: "healthy", operatingMode: "READ_ONLY", components: {} }
      : url.pathname.endsWith("/metrics/latest") ? { samples: [] }
        : { samples: [], completeness: { truncated: false } };
    return { ok: true, json: async () => body };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("historical telemetry", () => {
  it("defaults to 60 seconds and requests each selected range for all services", async () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    const fetchMock = mockApi();
    render(<ServicesPage />);
    const range = screen.getByRole("combobox", { name: "Telemetry time range" });
    expect(range).toHaveValue("60");
    const requests = () => fetchMock.mock.calls.map(([input]) => new URL(input, "http://localhost"))
      .filter((url) => url.pathname.endsWith("/metrics") && url.searchParams.get("source") === "service");
    await waitFor(() => expect(requests().length).toBeGreaterThan(0));
    expect(Date.parse(requests().at(-1)!.searchParams.get("from")!)).toBe(NOW - 60_000);
    for (const seconds of [300, 900, 3600, 86400]) {
      fireEvent.change(range, { target: { value: String(seconds) } });
      await waitFor(() => expect(Date.parse(requests().at(-1)!.searchParams.get("from")!)).toBe(NOW - seconds * 1000));
    }
    for (const service of CONSTELLATION_SERVICES) {
      fireEvent.click(screen.getByRole("tab", { name: service.displayName }));
      expect(range).toHaveValue("86400");
      await waitFor(() => expect(requests().at(-1)!.pathname).toBe(`/api/v1/services/${service.backendServiceId}/metrics`));
      expect(Date.parse(requests().at(-1)!.searchParams.get("from")!)).toBe(NOW - 86_400_000);
    }
  });

  it("continues polling the selected range every two seconds", async () => {
    vi.useFakeTimers();
    const fetchMock = mockApi();
    const { result, unmount } = renderHook(() => useServicesObservability());
    await act(async () => { result.current.changeHistoryRange(300); });
    const before = fetchMock.mock.calls.filter(([url]) => url.includes("source=service")).length;
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("source=service")).length).toBe(before + 1);
    expect(result.current.historyRange).toBe(300);
    unmount();
  });

  it("renders CPU with null latency and error rate, and distinguishes missing values from no samples", () => {
    const { rerender } = render(<ObservabilityChart title="CPU" unit="%" samples={[sample]} accessor={(s) => s.cpu} />);
    expect(screen.getByRole("img", { name: "CPU chart" })).toBeInTheDocument();
    rerender(<ObservabilityChart title="Latency" unit="ms" samples={[sample]} accessor={(s) => s.latencyMs} />);
    expect(screen.getByText("Samples exist, but this metric has no available observations yet.")).toBeInTheDocument();
    rerender(<ObservabilityChart title="Latency" unit="ms" samples={[]} accessor={(s) => s.latencyMs} />);
    expect(screen.getByText("No samples recorded in this time range.")).toBeInTheDocument();
    rerender(<ObservabilityChart title="RPS" unit="RPS" samples={[sample]} accessor={(s) => s.rps} />);
    expect(screen.getByRole("img", { name: "RPS chart" })).toBeInTheDocument();
  });

  it("hides stale experiment queue depth when continuous service telemetry is live", async () => {
    const freshTs = new Date(Date.now() - 500).toISOString();
    const staleTs = new Date(Date.now() - 60_000).toISOString();
    const fetchMock = vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      if (url.pathname.endsWith("/health")) {
        return { ok: true, json: async () => ({ status: "healthy", operatingMode: "READ_ONLY", components: {} }) };
      }
      if (url.pathname.endsWith("/metrics/latest")) {
        return {
          ok: true,
          json: async () => ({
            samples: [
              {
                experimentId: null,
                serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
                source: "service",
                observedAt: freshTs,
                windowStart: null,
                windowEnd: null,
                cpu: 14.5,
                latencyMs: null,
                rps: 0,
                errorRate: null,
                queueDepth: null,
                sampleCount: 0,
                isStale: false,
                metadata: { collection_mode: "continuous" },
              },
              {
                experimentId: "old-exp-1",
                serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
                source: "gateway",
                observedAt: staleTs,
                windowStart: null,
                windowEnd: null,
                cpu: null,
                latencyMs: 50,
                rps: 20,
                errorRate: 0,
                queueDepth: 12,
                sampleCount: 5,
                isStale: true,
                metadata: {},
              },
            ],
          }),
        };
      }
      return { ok: true, json: async () => ({ samples: [], completeness: { truncated: false } }) };
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<ServicesPage />);
    expect(await screen.findByText("Live gateway inactive")).toBeInTheDocument();
    expect(screen.queryByText("12")).not.toBeInTheDocument();
  });

  it("prefers valid gateway latency and error observations over newer continuous service samples with nulls", async () => {
    const { ServiceDashboardSection } = await import("../components/observability/ServiceDashboardSection");
    const freshServiceTs = new Date(Date.now() - 400).toISOString();
    const olderGatewayTs = new Date(Date.now() - 15_000).toISOString();

    render(
      <ServiceDashboardSection
        service={CONSTELLATION_SERVICES[0]}
        telemetry={{
          serviceKey: "identity",
          serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
          loading: false,
          error: null,
          gatewaySamples: [
            {
              experimentId: "exp-1",
              serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
              source: "gateway",
              observedAt: olderGatewayTs,
              windowStart: null,
              windowEnd: null,
              cpu: null,
              latencyMs: 48,
              rps: 25,
              errorRate: 0.02,
              queueDepth: 1,
              sampleCount: 10,
              isStale: false,
              metadata: {},
            },
          ],
          serviceSamples: [
            {
              experimentId: null,
              serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
              source: "service",
              observedAt: freshServiceTs,
              windowStart: null,
              windowEnd: null,
              cpu: 10,
              latencyMs: null,
              rps: 0,
              errorRate: null,
              queueDepth: null,
              sampleCount: 0,
              isStale: false,
              metadata: { collection_mode: "continuous" },
            },
          ],
          latestGateway: null,
          latestService: {
            experimentId: null,
            serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
            source: "service",
            observedAt: freshServiceTs,
            windowStart: null,
            windowEnd: null,
            cpu: 10,
            latencyMs: null,
            rps: 0,
            errorRate: null,
            queueDepth: null,
            sampleCount: 0,
            isStale: false,
            metadata: { collection_mode: "continuous" },
          },
          completeness: null,
          freshness: "fresh",
          derivedHealth: "healthy",
          lastFetchedAt: freshServiceTs,
        }}
        onRefresh={vi.fn()}
        refreshing={false}
      />,
    );

    expect(screen.getByRole("img", { name: "Verification P95 Latency Over Time chart" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Error ratio chart" })).toBeInTheDocument();
  });
});
