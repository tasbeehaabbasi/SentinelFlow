import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ServicesPage } from "../pages/ServicesPage";
import { OverviewPage } from "../pages/OverviewPage";
import App from "../App";
import { CONSTELLATION_SERVICES } from "../types/constellation";
import type { MetricSample } from "../services/observabilityApi";

// Isolated API fixtures. These values are never used as application telemetry.
function sample(index: number, source: MetricSample["source"]): MetricSample {
  return {
    experimentId: null, serviceId: CONSTELLATION_SERVICES[index].backendServiceId, source,
    observedAt: new Date().toISOString(), windowStart: null, windowEnd: null,
    cpu: source === "service" ? 31 + index : null, latencyMs: 123 + index,
    rps: 17 + index, errorRate: 0.012 + index / 1000, queueDepth: 4 + index,
    sampleCount: 5, isStale: false, metadata: {},
  };
}

const completeness = {
  evidenceComplete: true, sampleCount: 1, staleSampleCount: 0, droppedCount: 0, rejectedCount: 0,
};
function response(body: unknown, status = 200) {
  return { ok: status === 200, status, json: async () => body };
}
function installApi(
  mode: "normal" | "empty" | "missing" | "error" = "normal",
  health: Record<string, unknown> = { status: "healthy", operatingMode: "READ_ONLY", serviceCount: 5, components: {} },
) {
  const fetchMock = vi.fn(async (input: string) => {
    const url = new URL(input, "http://localhost");
    if (url.pathname === "/api/v1/health") return response(health);
    if (url.pathname === "/api/v1/metrics/latest") {
      if (mode === "error") return response({ error: { message: "Unavailable" } }, 503);
      return response({
        samples: mode === "empty" ? [] : CONSTELLATION_SERVICES.flatMap((_, i) =>
          [sample(i, "gateway"), sample(i, "service")].map((s) => mode === "missing"
            ? { ...s, cpu: null, latencyMs: null, rps: null, errorRate: null, queueDepth: null } : s)),
      });
    }
    const index = CONSTELLATION_SERVICES.findIndex((s) => url.pathname === `/api/v1/services/${s.backendServiceId}/metrics`);
    if (index >= 0 && mode === "error") return response({}, 503);
    if (index >= 0) return response({
      serviceId: CONSTELLATION_SERVICES[index].backendServiceId,
      serviceKey: CONSTELLATION_SERVICES[index].id,
      samples: mode === "empty" ? [] : [mode === "missing"
        ? { ...sample(index, url.searchParams.get("source") as MetricSample["source"]), cpu: null, latencyMs: null, rps: null, errorRate: null, queueDepth: null }
        : sample(index, url.searchParams.get("source") as MetricSample["source"])],
      completeness,
    });
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("service dashboard API integration", () => {
  it("shows gateway health without inventing a count when read-only health omits it", async () => {
    installApi("normal", { status: "healthy", operatingMode: "READ_ONLY", components: {} });
    render(<ServicesPage />);
    expect(await screen.findByText("Gateway healthy")).toBeInTheDocument();
    expect(screen.queryByText(/undefined services/)).not.toBeInTheDocument();
  });

  it("shows the service count when the health response supplies it", async () => {
    installApi("normal", { status: "healthy", serviceCount: 5, components: {} });
    render(<ServicesPage />);
    expect(await screen.findByText("Gateway healthy · 5 services")).toBeInTheDocument();
  });

  it("renders Identity values from its own gateway and service samples", async () => {
    const fetchMock = installApi();
    render(<ServicesPage />);
    expect(screen.getAllByText("Loading backend telemetry…").length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getAllByText("123 ms").length).toBeGreaterThan(0));
    expect(screen.getByText("17.0")).toBeInTheDocument();
    expect(screen.getByText("1.20%")).toBeInTheDocument();
    expect(screen.getByText("31.0%")).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("/metrics/latest"))).toHaveLength(1);
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("/metrics?"))).toHaveLength(2);
    expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/services")).toBe(false);
  });

  it("maps each selector to its own current values and history without polling every service history", async () => {
    const fetchMock = installApi();
    render(<ServicesPage />);
    await screen.findByText("17.0");
    for (const [index, service] of CONSTELLATION_SERVICES.entries()) {
      fireEvent.click(screen.getByRole("tab", { name: service.displayName }));
      await screen.findByText((17 + index).toFixed(1));
      expect(screen.getByLabelText(`${service.displayName} Observability Dashboard`)).toBeInTheDocument();
      await waitFor(() => expect(fetchMock.mock.calls.some(([url]) =>
        url.includes(service.backendServiceId) && url.includes("source=gateway") && url.includes("from=")
      )).toBe(true));
    }
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("/metrics?")).length).toBeLessThanOrEqual(12);
  });

  it.each(["empty", "missing"] as const)("shows unavailable values for %s data", async (mode) => {
    installApi(mode);
    render(<ServicesPage />);
    await waitFor(() => expect(screen.getAllByText("No data").length).toBeGreaterThan(0));
    expect(screen.getByText("Awaiting data")).toBeInTheDocument();
    expect(screen.queryByText("17.0")).not.toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThan(3);
  });

  it("shows errors when the metrics API fails", async () => {
    installApi("error");
    render(<ServicesPage />);
    await waitFor(() => expect(screen.getAllByText("Telemetry unavailable").length).toBeGreaterThan(0));
    expect(screen.getAllByText("Telemetry unavailable").length).toBeGreaterThan(0);
    expect(screen.queryByText("17.0")).not.toBeInTheDocument();
  });

  it("preserves service links and updates the active dashboard in browser navigation", async () => {
    installApi();
    window.history.replaceState(null, "", "/services");
    render(<App />);
    await screen.findByText("17.0");
    for (const service of CONSTELLATION_SERVICES.slice(1)) {
      const tab = screen.getByRole("tab", { name: service.displayName });
      fireEvent.mouseEnter(tab);
      fireEvent.click(tab);
      expect(window.location.search).toBe(`?service=${service.id}`);
      expect(tab).toHaveAttribute("aria-selected", "true");
    }
    window.history.replaceState(null, "", "/services?service=query");
    fireEvent(window, new PopStateEvent("popstate"));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Query Service" })).toHaveAttribute("aria-selected", "true"));
    window.history.replaceState(null, "", "/services");
  });

  it("keeps the overview service links connected to the matching dashboard routes", () => {
    const navigate = vi.fn();
    render(<OverviewPage onNavigate={navigate} />);
    for (const service of CONSTELLATION_SERVICES) {
      const link = screen.getByRole("button", { name: `Open Services for ${service.displayName}` });
      fireEvent.mouseEnter(link);
      fireEvent.click(link);
      expect(navigate).toHaveBeenLastCalledWith(`/services?service=${service.id}`);
      fireEvent.mouseLeave(link);
    }
  });
});
