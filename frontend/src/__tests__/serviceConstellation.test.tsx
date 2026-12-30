import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ServicesPage } from "../pages/ServicesPage";
import App from "../App";
import { CONSTELLATION_SERVICES } from "../types/constellation";

// The canvas projection is stubbed in jsdom. The browser check exercises the real renderer.
vi.mock("../services/constellation3d", async (importOriginal) => {
  const original = await importOriginal<typeof import("../services/constellation3d")>();
  const { CONSTELLATION_SERVICES } = await import("../types/constellation");
  return {
    ...original,
    renderConstellationScene: () => CONSTELLATION_SERVICES.map((service, index) => ({
      service, center: { x: 100 + index * 100, y: 150, z: 0, scale: 1 },
      radiusPx: 30, occludedByHub: false,
    })),
  };
});

function installFixture(empty = false) {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://localhost");
    const samples = CONSTELLATION_SERVICES.map((service, index) => ({
      serviceId: service.backendServiceId, source: "gateway",
      observedAt: new Date().toISOString(), isStale: false, metadata: {},
      rps: empty ? null : 10 + index, latencyMs: empty ? null : 100 + index,
      errorRate: empty ? null : 0.01 + index / 100, cpu: null, queueDepth: null,
    }));
    const body = url.pathname === "/api/v1/health"
      ? { status: "healthy", operatingMode: "READ_ONLY", serviceCount: 5, components: {} }
      : url.pathname === "/api/v1/metrics/latest"
        ? { samples: empty ? [] : samples }
        : { samples: [], completeness: { evidenceComplete: false, sampleCount: 0, staleSampleCount: 0, droppedCount: 0, rejectedCount: 0 } };
    return { ok: true, status: 200, json: async () => body };
  }));
}

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    x: 0, y: 0, left: 0, top: 0, right: 900, bottom: 510, width: 900, height: 510,
    toJSON: () => ({}),
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("restored service constellation", () => {
  it("shows only the four metrics for each matching service and navigates on selection", async () => {
    installFixture();
    const select = vi.fn();
    render(<ServicesPage onSelectService={select} />);
    await screen.findByText("10.0");
    fireEvent.click(screen.getByRole("button", { name: "Service constellation" }));
    for (const [index, service] of CONSTELLATION_SERVICES.entries()) {
      fireEvent.mouseEnter(screen.getByRole("button", { name: `${service.name} service node` }));
      const preview = screen.getAllByRole("dialog", { name: `${service.name} service preview` })[0];
      expect(within(preview).getAllByRole("term").map((term) => term.textContent))
        .toEqual(["RPS", "P95 Latency", "Error Rate", "Data Freshness"]);
      expect(within(preview).getByText((10 + index).toFixed(1))).toBeInTheDocument();
      expect(within(preview).getByText(`${100 + index} ms`)).toBeInTheDocument();
      expect(within(preview).getByText(`${(1 + index).toFixed(2)}%`)).toBeInTheDocument();
      expect(within(preview).getByText("Fresh")).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "Worker service node" }));
    expect(select).toHaveBeenCalledWith("worker");
    expect(screen.getByRole("tab", { name: "Worker Service" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows unavailable for every missing field", async () => {
    installFixture(true);
    render(<ServicesPage />);
    await waitFor(() => expect(screen.getAllByText("No data").length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("button", { name: "Service constellation" }));
    fireEvent.focus(screen.getByRole("button", { name: "Query service node" }));
    const preview = screen.getAllByRole("dialog", { name: "Query service preview" })[0];
    expect(within(preview).getAllByText("Unavailable")).toHaveLength(4);
  });

  it("keeps Escape in the constellation dialog from leaving Services", async () => {
    installFixture(true);
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(null);
    window.history.replaceState(null, "", "/services");
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Service constellation" }));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(window.location.pathname).toBe("/services");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.querySelector("dialog[open]")).toBeNull());
    window.history.replaceState(null, "", "/");
  });
});
