import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

describe("SentinelFlow Neural Landing Page & Navigation", () => {
  beforeEach(() => {
    window.history.pushState(null, "", "/");
    Element.prototype.scrollIntoView = vi.fn();
    window.scrollTo = vi.fn();
  });

  it("renders the neural network stage, five cluster buttons, and product overview with no sidebar", () => {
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
      within(overview).getByText("Traffic spikes shouldn’t take your services down."),
    ).toBeInTheDocument();

    expect(within(overview).queryByLabelText("The Problem")).not.toBeInTheDocument();
    expect(within(overview).getByLabelText("How It Responds")).toBeInTheDocument();
    expect(within(overview).getByLabelText("During a Surge")).toBeInTheDocument();
    expect(within(overview).getByLabelText("What Gets Protected First")).toBeInTheDocument();
    expect(within(overview).getByLabelText("You Stay in Control")).toBeInTheDocument();

    expect(within(overview).getByText("Watch")).toBeInTheDocument();
    expect(within(overview).getByText("Anticipate")).toBeInTheDocument();
    expect(within(overview).getByText("Adjust")).toBeInTheDocument();
    expect(within(overview).getByText("Recover")).toBeInTheDocument();
    expect(within(overview).getByText("Illustration")).toBeInTheDocument();
    expect(within(overview).getByText("80 RPS baseline")).toBeInTheDocument();
    expect(within(overview).getByText("20 RPS baseline")).toBeInTheDocument();
    expect(within(overview).getByText("Bounded changes")).toBeInTheDocument();
    expect(within(overview).getByText("Demonstration environment with simulated services.")).toBeInTheDocument();

    fireEvent.click(within(overview).getByRole("button", { name: /Explore the network/i }));
    expect(window.scrollTo).toHaveBeenCalled();
  });

  it("hides overview visually on inner pages, selects the clicked service, and restores overview after zoom-out on Back", () => {
    vi.useFakeTimers();
    try {
      Object.defineProperty(window, "scrollY", { value: 640, writable: true, configurable: true });
      const { container } = render(<App />);

      const coreApiBtn = screen.getByRole("button", {
        name: "Open Services for Core API Service",
      });
      fireEvent.click(coreApiBtn);

      expect(window.location.pathname).toBe("/services");
      expect(window.location.search).toBe("?service=core_api");
      expect(screen.getByLabelText("SentinelFlow Services")).toBeInTheDocument();
      expect(
        screen.getByRole("tab", { name: /Core API/i }),
      ).toHaveAttribute("aria-selected", "true");

      // Overview and landing labels are visually hidden while inner page is open
      const overview = screen.getByLabelText("SentinelFlow Overview");
      expect(overview.parentElement).toHaveClass("invisible");
      expect(overview.parentElement).toHaveAttribute("aria-hidden", "true");
      // NeuralNetworkCanvas remains in DOM and visible
      expect(container.querySelector("canvas")).not.toHaveClass("invisible");

      // Browser Back starts at top for zoom-out while overview stays hidden until zoom-out finishes
      window.history.pushState(null, "", "/");
      fireEvent(window, new PopStateEvent("popstate"));

      expect(window.location.pathname).toBe("/");
      expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
      expect(overview.parentElement).toHaveClass("invisible");

      // Safety fallback / zoom-out completion restores saved overview scroll position and reveals overview
      act(() => {
        vi.advanceTimersByTime(1150);
      });
      expect(window.scrollTo).toHaveBeenLastCalledWith(0, 640);
      expect(overview.parentElement).not.toHaveClass("invisible");
      expect(overview.parentElement).toHaveAttribute("aria-hidden", "false");
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens an inner page directly on refresh/direct link and returns via Back to network arrow", () => {
    window.history.pushState(null, "", "/services");
    render(<App />);

    expect(screen.queryByLabelText("Primary sidebar")).not.toBeInTheDocument();
    expect(screen.getByLabelText("SentinelFlow Services")).toBeInTheDocument();

    const backBtn = screen.getByRole("button", { name: "Back to network" });
    fireEvent.click(backBtn);
    expect(window.location.pathname).toBe("/");
    expect(
      screen.queryByRole("button", { name: "Back to network" }),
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
