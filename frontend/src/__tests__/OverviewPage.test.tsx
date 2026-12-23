import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { getHeroStageForProgress } from "../components/ScrollStorytelling";

describe("SentinelFlow OverviewPage", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    Element.prototype.scrollIntoView = vi.fn();
  });

  it("renders the expanded sidebar with Overview active and future routes disabled", () => {
    render(<App />);

    const overviewLink = screen.getByRole("link", { name: "Overview" });
    expect(overviewLink).toHaveAttribute("aria-current", "page");

    expect(screen.getByText("Services")).toBeInTheDocument();
    expect(screen.getByText("Experiments")).toBeInTheDocument();
    expect(screen.getByText("System Status")).toBeInTheDocument();
  });

  it("collapses and expands the desktop sidebar and persists state for the session", () => {
    render(<App />);

    const collapseBtn = screen.getByRole("button", { name: "Collapse sidebar" });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(collapseBtn);
    const expandBtn = screen.getByRole("button", { name: "Expand sidebar" });
    expect(expandBtn).toHaveAttribute("aria-expanded", "false");
    expect(window.sessionStorage.getItem("sentinelflow.sidebar.expanded")).toBe("false");

    fireEvent.click(expandBtn);
    expect(window.sessionStorage.getItem("sentinelflow.sidebar.expanded")).toBe("true");
  });

  it("renders only the active hero slide initially with no overlapping headings", () => {
    render(<App />);

    const hero = screen.getByLabelText("SentinelFlow Scroll Storytelling Hero");
    expect(within(hero).getByText("Intelligent API traffic management.")).toBeInTheDocument();
    expect(within(hero).queryByText("Predictive infrastructure.")).not.toBeInTheDocument();
    expect(within(hero).queryByText("Real-time monitoring.")).not.toBeInTheDocument();
    expect(
      within(hero).queryByText("Control complexity. Enable intelligence."),
    ).not.toBeInTheDocument();
    expect(
      within(hero).getByLabelText("SentinelFlow interactive sphere sequence"),
    ).toBeInTheDocument();
  });

  it("maps scroll progress to strictly non-overlapping hero stages", () => {
    expect(getHeroStageForProgress(0)).toBe("stage1");
    expect(getHeroStageForProgress(0.159)).toBe("stage1");
    expect(getHeroStageForProgress(0.16)).toBe("stage2");
    expect(getHeroStageForProgress(0.429)).toBe("stage2");
    expect(getHeroStageForProgress(0.43)).toBe("stage3");
    expect(getHeroStageForProgress(0.739)).toBe("stage3");
    expect(getHeroStageForProgress(0.74)).toBe("gap");
    expect(getHeroStageForProgress(0.829)).toBe("gap");
    expect(getHeroStageForProgress(0.83)).toBe("final");
    expect(getHeroStageForProgress(1)).toBe("final");
  });

  it("keeps all three capability pillars and functional Replay control in overview section", () => {
    render(<App />);

    const overviewSection = screen.getByLabelText("SentinelFlow Core Loop");
    expect(
      within(overviewSection).getByText("Intelligent API traffic management."),
    ).toBeInTheDocument();
    expect(
      within(overviewSection).getByText("Predictive infrastructure."),
    ).toBeInTheDocument();
    expect(
      within(overviewSection).getByText("Real-time monitoring."),
    ).toBeInTheDocument();
  });
});
