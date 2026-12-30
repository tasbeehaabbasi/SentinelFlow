import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { validateComparison } from "../services/comparisonValidation";
import { SimulationComparisonSection } from "../components/simulation/SimulationComparisonSection";
import type { ExperimentRecordDto, ExperimentResultsDto, SimulationRunMetricsSummary } from "../types/simulation";

const profiles = Object.fromEntries(["identity", "core_api", "query", "worker", "heavy_compute"].map(
  (key) => [key, { priority: "normal", enabled: true, configuredRpsLimit: 50 }],
));

function run(id: string, policyMode: "fixed" | "adaptive"): ExperimentRecordDto {
  return { id, name: id, policyMode, scenarioKey: "burst", status: "completed",
    configuration: { serviceProfiles: structuredClone(profiles) },
    trafficConfig: { users: 20, spawnRate: 2, durationSeconds: 30 },
    runnerId: null, startedAt: "2026-01-01T00:00:00Z", endedAt: "2026-01-01T00:00:30Z",
    createdAt: "2026-01-01T00:00:00Z",
    summary: null, failureReason: null };
}

function result(experiment: ExperimentRecordDto): ExperimentResultsDto {
  return { experiment, summary: null, restorationStatus: "not_required",
    metricSummary: { totalSamples: 10, staleSampleCount: 0,
      firstObservedAt: "2026-01-01T00:00:00Z", lastObservedAt: "2026-01-01T00:00:30Z" },
    completeness: { evidenceComplete: true, droppedCount: 0, rejectedCount: 0,
      staleSampleCount: 0, lastPersistenceError: null, warnings: [] } };
}

function metrics(id: string): SimulationRunMetricsSummary {
  return { experimentId: id, sampleCount: 10, throughputRps: 10, averageLatencyMs: 20,
    peakLatencyMs: null, errorRate: null, peakCpuPct: null, totalRequestsReceived: null,
    successfullyProcessedRequests: null, rejectedRequests: null, http429Count: null, http503Count: null };
}

function fixture() {
  const a = run("fixed", "fixed"), b = run("adaptive", "adaptive");
  return { a, b, results: { fixed: result(a), adaptive: result(b) },
    cache: { fixed: metrics("fixed"), adaptive: metrics("adaptive") } };
}

describe("comparison validation", () => {
  it("accepts matching completed runs with full recorded evidence", () => {
    const { a, b, results, cache } = fixture();
    expect(validateComparison([a, b], results, cache)).toEqual({ status: "compatible", reasons: [] });
  });
  it("rejects equal policy modes", () => {
    const { a, b, results, cache } = fixture();
    b.policyMode = "fixed";
    expect(validateComparison([a, b], results, cache).reasons).toContain("Policy modes must contain one fixed and one adaptive run.");
  });
  it("rejects different scenarios", () => {
    const { a, b, results, cache } = fixture();
    b.scenarioKey = "normal";
    expect(validateComparison([a, b], results, cache).reasons).toContain("Scenarios differ.");
  });
  it("reports traffic and recorded profile differences", () => {
    const { a, b, results, cache } = fixture();
    b.trafficConfig.users = 25;
    (b.configuration.serviceProfiles as typeof profiles).identity.enabled = false;
    expect(validateComparison([a, b], results, cache).reasons).toEqual(
      expect.arrayContaining(["Traffic settings differ.", "Recorded service profiles differ."]));
  });
  it("reports duration differences", () => {
    const { a, b, results, cache } = fixture();
    b.trafficConfig.durationSeconds = 45;
    expect(validateComparison([a, b], results, cache).reasons).toContain("Configured experiment durations differ.");
    b.endedAt = "2026-01-01T00:00:35Z";
    expect(validateComparison([a, b], results, cache).reasons).toContain("Recorded run durations differ by more than 1 second.");
  });
  it("withholds compatibility for missing profiles, incomplete or truncated evidence", () => {
    const { a, b, results, cache } = fixture();
    delete b.configuration.serviceProfiles;
    results.adaptive.completeness.evidenceComplete = false;
    cache.fixed.sampleCount = 5;
    const check = validateComparison([a, b], results, cache);
    expect(check.status).toBe("incomplete");
    expect(check.reasons).toContain("Complete recorded service profiles are unavailable.");
    expect(check.reasons).toContain("Both runs need complete, fully loaded evidence without dropped, rejected or stale samples.");
  });
  it("preserves run selection and suppresses comparative deltas for mismatches", () => {
    const { a, b, results, cache } = fixture();
    b.scenarioKey = "normal";
    const toggle = vi.fn();
    render(<SimulationComparisonSection history={[a, b]} comparedIds={[a.id, b.id]}
      metricsCache={cache} resultsCache={results} onToggleCompare={toggle} />);
    expect(screen.getByText("Incompatible comparison")).toBeInTheDocument();
    expect(screen.getByText("Scenarios differ.")).toBeInTheDocument();
    expect(screen.queryByText(/Throughput delta/)).not.toBeInTheDocument();
    screen.getByRole("button", { name: /Burst/ }).click();
    expect(toggle).toHaveBeenCalledWith(a.id);
  });
  it("shows the existing comparison chart for compatible runs", () => {
    const { a, b, results, cache } = fixture();
    render(<SimulationComparisonSection history={[a, b]} comparedIds={[a.id, b.id]}
      metricsCache={cache} resultsCache={results} onToggleCompare={vi.fn()} />);
    expect(screen.getByText("Compatible fixed/adaptive comparison")).toBeInTheDocument();
    expect(screen.getByText(/Throughput delta/)).toBeInTheDocument();
    expect(screen.getByText("Throughput & Latency Comparison")).toBeInTheDocument();
  });
});
