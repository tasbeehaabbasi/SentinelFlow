import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ServiceConstellation } from "../components/constellation/ServiceConstellation";
import { ServicesPage } from "../pages/ServicesPage";
import {
  applyDragRotation,
  createInitialRotation,
  nodeWorldPosition,
  transformPoint,
} from "../services/constellation3d";
import { CONSTELLATION_SERVICES } from "../types/constellation";

describe("ServiceConstellation & 5 Real Service Dashboards", () => {
  beforeEach(() => {
    window.history.pushState(null, "", "/");
    window.sessionStorage.clear();
    Element.prototype.scrollIntoView = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("Offline in unit test")),
    );
  });

  it("configures the exact five real backend services with Identity first", () => {
    expect(CONSTELLATION_SERVICES).toHaveLength(5);
    expect(CONSTELLATION_SERVICES.map((s) => s.id)).toEqual([
      "identity",
      "core_api",
      "query",
      "worker",
      "heavy_compute",
    ]);
    expect(CONSTELLATION_SERVICES.map((s) => s.name)).toEqual([
      "Identity",
      "Core API",
      "Query",
      "Worker",
      "Heavy Compute",
    ]);
  });

  it("supports unrestricted horizontal, vertical, and diagonal 3D rotation without detaching nodes", () => {
    const initial = createInitialRotation();
    const idWorld = nodeWorldPosition("identity");
    const qWorld = nodeWorldPosition("query");

    const distBefore = Math.hypot(
      idWorld.x - qWorld.x,
      idWorld.y - qWorld.y,
      idWorld.z - qWorld.z,
    );

    const rotH = applyDragRotation(initial, 180, 0);
    const rotV = applyDragRotation(rotH, 0, 220);
    const rotFull = applyDragRotation(rotV, 400, -350);

    const pId = transformPoint(idWorld, rotFull);
    const pQ = transformPoint(qWorld, rotFull);
    const distAfter = Math.hypot(pId.x - pQ.x, pId.y - pQ.y, pId.z - pQ.z);

    expect(distAfter).toBeCloseTo(distBefore, 6);
  });

  it("keeps the central hub non-interactive and renders five independent node buttons", () => {
    render(<ServiceConstellation />);
    const buttons = screen.getAllByRole("button", { name: /service node/i });
    expect(buttons).toHaveLength(5);
    expect(screen.queryByRole("button", { name: /hub|gateway/i })).not.toBeInTheDocument();
  });

  it("displays EXACTLY the four required metrics in hover tooltips (no status or priority)", () => {
    render(
      <ServiceConstellation
        serviceData={{
          identity: {
            status: "healthy",
            metrics: {
              rps: 42.5,
              p95LatencyMs: 118,
              errorRate: 0.012,
              dataFreshness: "fresh",
            },
          },
        }}
      />,
    );

    const idButton = screen.getByRole("button", { name: "Identity service node" });
    fireEvent.mouseEnter(idButton);

    const preview = screen.getAllByRole("dialog", { name: "Identity service preview" })[0];
    const terms = within(preview).getAllByRole("term").map((el) => el.textContent);
    expect(terms).toEqual(["RPS", "P95 Latency", "Error Rate", "Data Freshness"]);

    expect(within(preview).getByText("42.5")).toBeInTheDocument();
    expect(within(preview).getByText("118 ms")).toBeInTheDocument();
    expect(within(preview).getByText("1.20%")).toBeInTheDocument();
    expect(within(preview).getByText("Fresh")).toBeInTheDocument();
    expect(within(preview).queryByText(/critical/i)).not.toBeInTheDocument();
    expect(within(preview).queryByText(/healthy/i)).not.toBeInTheDocument();
  });

  it("shows honest unavailable tooltip values when telemetry is absent", () => {
    render(<ServiceConstellation />);
    fireEvent.mouseEnter(screen.getByRole("button", { name: "Query service node" }));

    const preview = screen.getAllByRole("dialog", { name: "Query service preview" })[0];
    expect(within(preview).getAllByText("—")).toHaveLength(3);
    expect(within(preview).getByText("No data")).toBeInTheDocument();
  });

  it("renders all five service dashboards in ServicesPage with Identity first and smooth scroll on node click", () => {
    const { container } = render(<ServicesPage />);
    const sections = Array.from(
      container.querySelectorAll("[data-service-dashboard]"),
    ).map((el) => el.getAttribute("data-service-dashboard"));

    expect(sections).toEqual([
      "identity",
      "core_api",
      "query",
      "worker",
      "heavy_compute",
    ]);

    const layoutVariants = Array.from(
      container.querySelectorAll("[data-layout-variant]"),
    ).map((el) => el.getAttribute("data-layout-variant"));

    expect(layoutVariants).toEqual([
      "identity",
      "core_api",
      "query",
      "worker",
      "heavy_compute",
    ]);

    fireEvent.click(screen.getByRole("button", { name: "Identity service node" }));
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "start",
    });
  });

  it("keeps Overview and Services as separate top-level pages", () => {
    render(<App />);
    expect(
      screen.getByLabelText("SentinelFlow Scroll Storytelling Hero"),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("SentinelFlow interactive 3D five-service constellation"),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Services" }));
    expect(window.location.pathname).toBe("/services");
    expect(
      screen.getByLabelText("SentinelFlow interactive 3D five-service constellation"),
    ).toBeInTheDocument();
    expect(
      screen.getByLabelText("Identity Service Observability Dashboard"),
    ).toBeInTheDocument();
  });
});
