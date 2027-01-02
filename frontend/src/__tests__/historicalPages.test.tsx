import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ControllerDecisionsPage } from "../pages/ControllerDecisionsPage";
import { PredictionsPage } from "../pages/PredictionsPage";
import { SimulationCenterPage } from "../pages/SimulationCenterPage";

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
const serviceId = "dcdfae02-af1e-5d75-ae61-2f00d6f07096";
const createdAt = new Date().toISOString();

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mockHistory() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.includes("/health")) return json({
      status: "healthy", timestamp: createdAt, operatingMode: "READ_ONLY",
      components: { gateway: "healthy", predictor: "healthy" }, dataPlaneRouteMounted: false,
    });
    if (url.includes("/predictions/latest") || url.includes("/predictions?")) return json({ predictions: [{
      id: "prediction-1", experimentId: null, serviceId, createdAt,
      observationWindowStart: createdAt, observationWindowEnd: createdAt,
      modelVersion: "test-model", status: "available", riskScore: 0.7, riskLabel: "critical", reason: null,
    }] });
    if (url.includes("/control-events")) return json({ events: [{
      id: "event-1", eventType: "policy_proposed", status: "proposed", createdAt,
      serviceId, experimentId: null, reason: "Recorded proposal",
      previousPolicy: { rateLimitRps: 80 }, proposedPolicy: { rateLimitRps: 64 }, appliedPolicy: null,
    }] });
    if (url.includes("/experiments")) return json({ experiments: [], count: 0 });
    return json({ samples: [], completeness: { evidenceComplete: true } });
  });
}

describe("historical pages with mocked API responses", () => {
  it("renders recorded predictions", async () => {
    mockHistory();
    render(<PredictionsPage />);
    await waitFor(() => expect(screen.getByTestId("latest-risk-probability")).toHaveTextContent("70.0%"));
  });

  it("renders a proposed control event without claiming it was applied", async () => {
    mockHistory();
    render(<ControllerDecisionsPage />);
    await waitFor(() => expect(screen.getByTestId("latest-decision-action")).toHaveTextContent("policy proposed"));
    expect(screen.getAllByText("Recorded proposal").length).toBeGreaterThan(0);
  });

  it("disables experiment actions when the gateway reports read-only mode", async () => {
    const fetchMock = mockHistory();
    render(<SimulationCenterPage />);
    await screen.findByText("Read-only gateway. Experiment actions are disabled.");
    expect(document.querySelector("[data-scenario-card]")).toBeDisabled();
    expect(fetchMock.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  });
});
