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

  it("renders all five service dashboards in ServicesPage with Identity first and smooth scroll on card click", () => {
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

    const identityCard = container.querySelector('[data-service-card="identity"]') as HTMLElement;
    expect(identityCard).not.toBeNull();
    fireEvent.click(identityCard);
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "start",
    });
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
