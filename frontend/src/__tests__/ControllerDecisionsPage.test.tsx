import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ControllerDecisionsPage } from "../pages/ControllerDecisionsPage";
import { CONSTELLATION_SERVICES } from "../types/constellation";
import { controllerStatusFromHealth, fetchControlEventHistory } from "../services/controllerApi";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const sample = {
  experimentId: "exp-1",
  serviceId: "dcdfae02-af1e-5d75-ae61-2f00d6f07096",
  source: "gateway",
  observedAt: "2026-12-24T09:50:10Z",
  windowStart: null,
  windowEnd: null,
  cpu: null as number | null,
  latencyMs: 64,
  rps: 28.5,
  errorRate: 0.01,
  queueDepth: 2,
  sampleCount: 100,
  isStale: false,
  metadata: {},
};

describe("ControllerDecisionsPage", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.history.pushState(null, "", "/controller");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows experiment context and measured metrics without calling controller endpoints or inventing decisions", async () => {
    const requested: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requested.push(url);
      if (url.includes("/api/v1/health")) {
        return jsonResponse({
          status: "healthy",
          timestamp: "2026-12-24T10:00:00Z",
          components: { persistence: "healthy" },
          serviceCount: 5,
          dataPlaneRouteMounted: true,
        });
      }
      if (url.includes("/api/v1/experiments")) {
        return jsonResponse({
          experiments: [
            {
              id: "exp-1",
              name: "Burst adaptive",
              scenarioKey: "burst",
              policyMode: "adaptive",
              status: "completed",
              configuration: {},
              trafficConfig: { users: 10, spawnRate: 2, durationSeconds: 30 },
              runnerId: null,
              startedAt: null,
              endedAt: null,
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
          serviceId: sample.serviceId,
          serviceKey: "identity",
          from: null,
          to: null,
          limit: 40,
          count: 1,
          samples: [
            {
              ...sample,
              source: isService ? "service" : "gateway",
              cpu: isService ? 38.4 : null,
              latencyMs: isService ? null : 64,
              rps: isService ? null : 28.5,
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

    render(<ControllerDecisionsPage />);

    expect(screen.getByRole("heading", { name: "Controller Decisions" })).toBeInTheDocument();
    expect(screen.getAllByText("Awaiting controller integration").length).toBeGreaterThan(0);
    expect(screen.getByTestId("latest-decision-action")).toHaveTextContent("—");

    await waitFor(() => {
      expect(screen.getByText(/Burst adaptive/)).toBeInTheDocument();
      expect(screen.getAllByText(/adaptive/).length).toBeGreaterThan(0);
      expect(screen.getAllByText("64 ms").length).toBeGreaterThan(0);
    });

    expect(screen.getByText(/Experiment policy mode is not treated as a decision/)).toBeInTheDocument();
    expect(document.querySelector('[data-control-service="identity"]')).not.toBeNull();
    expect(document.querySelector('[data-control-service="heavy_compute"]')).not.toBeNull();
    expect(screen.getByText("80 RPS")).toBeInTheDocument();
    expect(requested.some((url) => url.includes("/api/v1/controller"))).toBe(false);
  });

  it("opens Controller Decisions from the neural network cluster button", () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({}, 404));
    window.history.pushState(null, "", "/");
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "04 · Controller" }));
    expect(window.location.pathname).toBe("/controller");
    expect(screen.getByRole("heading", { name: "Controller Decisions" })).toBeInTheDocument();
  });

  it("shows acknowledged gateway limits without treating proposals as applied", async () => {
    const service = CONSTELLATION_SERVICES[0];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/v1/health") return jsonResponse({
        status: "healthy", components: { trafficManager: "healthy" },
        adaptiveController: { activeExperiments: [] }, adaptivePolicyEnforcement: { enabled: false },
      });
      if (url === "/api/v1/policies/active") return jsonResponse({ policies: [{
        serviceId: service.backendServiceId, serviceKey: service.id, rateLimitRps: 64,
        isActive: true, gatewayAcknowledged: true,
      }] });
      if (url.includes("/control-events")) return jsonResponse({ events: [] });
      if (url.includes("/experiments")) return jsonResponse({ experiments: [] });
      return jsonResponse({ samples: [] });
    });
    render(<ControllerDecisionsPage />);
    await waitFor(() => expect(screen.getByText("64 RPS")).toBeInTheDocument());
    expect(screen.getByText("Proposal only")).toBeInTheDocument();
    expect(screen.getByText("Gateway acknowledged")).toBeInTheDocument();
  });

  it("does not request live policies in read-only mode", async () => {
    const requested: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      requested.push(url);
      if (url === "/api/v1/health") return jsonResponse({
        status: "healthy", operatingMode: "READ_ONLY", components: { trafficManager: "healthy" },
      });
      if (url.includes("/control-events")) return jsonResponse({ events: [] });
      if (url.includes("/experiments")) return jsonResponse({ experiments: [] });
      return jsonResponse({ samples: [] });
    });
    render(<ControllerDecisionsPage />);
    await waitFor(() => expect(screen.getByText("Live controller status is unavailable in this mode.")).toBeInTheDocument());
    expect(requested).not.toContain("/api/v1/policies/active");
  });

  it("shows reported read-only health without claiming a live controller", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/v1/health") return jsonResponse({
        status: "healthy", operatingMode: "READ_ONLY",
        components: { controllerDispatch: "disabled", adaptiveEnforcement: "disabled" },
        adaptivePolicyEnforcement: { enabled: false },
      });
      if (url.includes("/control-events")) return jsonResponse({ events: [] });
      if (url.includes("/experiments")) return jsonResponse({ experiments: [] });
      return jsonResponse({ samples: [] });
    });
    render(<ControllerDecisionsPage />);
    await waitFor(() => expect(screen.getByText("READ_ONLY")).toBeInTheDocument());
    expect(screen.getByText("Controller dispatch")).toBeInTheDocument();
    expect(screen.getAllByText("disabled")).toHaveLength(2);
    expect(controllerStatusFromHealth({
      status: "healthy", timestamp: "", components: {}, dataPlaneRouteMounted: false,
    })).toMatchObject({ available: false, dispatchState: null, enforcementState: null });
  });

  it("keeps historical snapshot versions separate from current policy", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse({ events: [{
      id: "event-1", eventType: "policy_proposed", status: "proposed",
      createdAt: "2026-01-01T00:00:00Z", serviceId: CONSTELLATION_SERVICES[0].backendServiceId,
      previousPolicy: { rateLimitRps: 80, version: 1 },
      proposedPolicy: { rateLimitRps: 64, version: 2 }, appliedPolicy: null,
    }] }));
    const rows = await fetchControlEventHistory();
    expect(rows[0]).toMatchObject({
      previousPolicyVersion: 1, proposedPolicyVersion: 2, appliedPolicyVersion: null,
      appliedRateLimitRps: null,
    });
  });
});
