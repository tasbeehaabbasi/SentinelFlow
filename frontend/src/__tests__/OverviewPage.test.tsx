import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

describe("SentinelFlow Neural Landing Page & Navigation", () => {
  beforeEach(() => {
    window.history.pushState(null, "", "/");
    Element.prototype.scrollIntoView = vi.fn();
    window.scrollTo = vi.fn();
  });

  it("renders the neural network stage, five cluster buttons, and six-section overview with no sidebar", () => {
    render(<App />);

    expect(screen.queryByLabelText("Primary sidebar")).not.toBeInTheDocument();
    expect(
      screen.getByLabelText("SentinelFlow interactive neural network"),
    ).toBeInTheDocument();

    expect(screen.getByRole("button", { name: "01 · Services" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "02 · Experiments" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "03 · Predictions" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "04 · Controller" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "05 · Analytics" })).toBeInTheDocument();

    const overview = screen.getByLabelText("SentinelFlow Overview");
    expect(
      within(overview).getByText(/Traffic changes\./),
    ).toBeInTheDocument();
    expect(
      within(overview).getByText(/The gateway pays attention\./),
    ).toBeInTheDocument();

    // Six sections
    expect(within(overview).getByLabelText("The Problem")).toBeInTheDocument();
    expect(within(overview).getByLabelText("The Feedback Loop")).toBeInTheDocument();
    expect(within(overview).getByLabelText("Architecture")).toBeInTheDocument();
    expect(within(overview).getByLabelText("Predictive Intelligence")).toBeInTheDocument();
    expect(within(overview).getByLabelText("Adaptive Control")).toBeInTheDocument();
    expect(within(overview).getByLabelText("Evaluation and Evidence")).toBeInTheDocument();

    expect(within(overview).getByText("Observe")).toBeInTheDocument();
    expect(within(overview).getByText("Evaluate")).toBeInTheDocument();
    expect(within(overview).getByText("80 RPS baseline")).toBeInTheDocument();
    expect(within(overview).getByText("20 RPS baseline")).toBeInTheDocument();
    expect(within(overview).getByText("Applied, rejected or failed")).toBeInTheDocument();
  });

  it("opens /services from an overview service card without reload and returns on Browser Back", () => {
    render(<App />);

    const identityCardBtn = screen.getByRole("button", {
      name: "Open Services for Identity Service",
    });
    fireEvent.click(identityCardBtn);

    expect(window.location.pathname).toBe("/services");
    expect(screen.getByLabelText("SentinelFlow Services")).toBeInTheDocument();

    // Browser Back returns to "/"
    window.history.back();
    window.history.pushState(null, "", "/");
    fireEvent(window, new PopStateEvent("popstate"));

    expect(window.location.pathname).toBe("/");
    expect(
      screen.getByLabelText("SentinelFlow interactive neural network"),
    ).toBeInTheDocument();
  });

  it("opens an inner page directly on refresh/direct link without fly-in and returns via ← network or Esc", () => {
    window.history.pushState(null, "", "/services");
    render(<App />);

    expect(screen.queryByLabelText("Primary sidebar")).not.toBeInTheDocument();
    expect(
      screen.getByLabelText("SentinelFlow Services"),
    ).toBeInTheDocument();

    const backBtn = screen.getByRole("button", { name: "← network (Esc)" });
    fireEvent.click(backBtn);
    expect(window.location.pathname).toBe("/");
    expect(
      screen.queryByRole("button", { name: "← network (Esc)" }),
    ).not.toBeInTheDocument();
  });

  it("navigates to a cluster by button click and returns to / on Escape", () => {
    render(<App />);

    fireEvent.click(screen.getByRole("button", { name: "05 · Analytics" }));
    expect(window.location.pathname).toBe("/analytics");
    expect(screen.getByRole("heading", { name: "Analytics" })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(window.location.pathname).toBe("/");
  });
});
