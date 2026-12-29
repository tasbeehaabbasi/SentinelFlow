import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ServicesPage } from "../pages/ServicesPage";
import { CONSTELLATION_SERVICES } from "../types/constellation";

describe("ServicesPage & 5 Real Service Dashboards", () => {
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

  it("renders one active service dashboard at a time with Identity first and switches via selector pills", () => {
    const { container } = render(<ServicesPage />);
    const initialSections = Array.from(
      container.querySelectorAll("[data-service-dashboard]"),
    ).map((el) => el.getAttribute("data-service-dashboard"));

    expect(initialSections).toEqual(["identity"]);

    for (const [id, name] of [
      ["core_api", "Core API"],
      ["query", "Query"],
      ["worker", "Worker"],
      ["heavy_compute", "Heavy Compute"],
      ["identity", "Identity"],
    ] as const) {
      fireEvent.click(screen.getByRole("tab", { name: new RegExp(name, "i") }));
      const active = Array.from(
        container.querySelectorAll("[data-service-dashboard]"),
      ).map((el) => el.getAttribute("data-service-dashboard"));
      expect(active).toEqual([id]);
    }
  });

  it("keeps Overview and Services as separate top-level pages", () => {
    render(<App />);
    expect(
      screen.getByLabelText("SentinelFlow interactive neural network"),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("SentinelFlow Services"),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "01 · Services" }));
    expect(window.location.pathname).toBe("/services");
    expect(
      screen.getByLabelText("SentinelFlow Services"),
    ).toBeInTheDocument();
    expect(
      screen.getByLabelText("Identity Service Observability Dashboard"),
    ).toBeInTheDocument();
  });
});
