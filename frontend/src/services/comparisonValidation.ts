import type { ExperimentRecordDto, ExperimentResultsDto, SimulationRunMetricsSummary } from "../types/simulation";

export interface ComparisonValidation {
  status: "compatible" | "mismatched" | "incomplete";
  reasons: string[];
}

const SERVICE_KEYS = ["identity", "core_api", "query", "worker", "heavy_compute"];
// Metric sampling is once per second. Allow that resolution for elapsed-time comparisons.
const DURATION_TOLERANCE_MS = 1000;

function canonical(value: unknown): string | null {
  if (value === null || typeof value === "string" || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") return Number.isFinite(value) ? JSON.stringify(value) : null;
  if (Array.isArray(value)) {
    const parts = value.map(canonical);
    return parts.some((part) => part === null) ? null : `[${parts.join(",")}]`;
  }
  if (typeof value !== "object" || !value) return null;
  const entries = Object.entries(value).sort(([a], [b]) => a.localeCompare(b));
  const parts = entries.map(([key, item]) => {
    const encoded = canonical(item);
    return encoded === null ? null : `${JSON.stringify(key)}:${encoded}`;
  });
  return parts.some((part) => part === null) ? null : `{${parts.join(",")}}`;
}

function recordedProfiles(run: ExperimentRecordDto): string | null {
  // Only compare complete snapshots explicitly recorded in the run configuration.
  const profiles = run.configuration?.serviceProfiles;
  if (!profiles || typeof profiles !== "object" || Array.isArray(profiles)) return null;
  const rows = profiles as Record<string, unknown>;
  if (!SERVICE_KEYS.every((key) => {
    const row = rows[key];
    if (!row || typeof row !== "object" || Array.isArray(row)) return false;
    const profile = row as Record<string, unknown>;
    return ["critical", "normal", "background"].includes(String(profile.priority)) &&
      typeof profile.enabled === "boolean" && typeof profile.configuredRpsLimit === "number" &&
      Number.isFinite(profile.configuredRpsLimit) && profile.configuredRpsLimit > 0;
  })) return null;
  return canonical(rows);
}

function trafficSettings(run: ExperimentRecordDto): string | null {
  const t = run.trafficConfig;
  if (!t || !Number.isFinite(t.users) || t.users <= 0 || !Number.isFinite(t.spawnRate) ||
    t.spawnRate <= 0 || !Number.isFinite(t.durationSeconds) || t.durationSeconds <= 0) return null;
  // Include any additional recorded traffic fields so differing settings cannot be overlooked.
  const { durationSeconds: _duration, ...rest } = t;
  return canonical(rest);
}

function elapsedMs(run: ExperimentRecordDto): number | null {
  const start = Date.parse(run.startedAt ?? "");
  const end = Date.parse(run.endedAt ?? "");
  return Number.isFinite(start) && Number.isFinite(end) && end > start ? end - start : null;
}

function complete(run: ExperimentRecordDto, result?: ExperimentResultsDto,
  cached?: SimulationRunMetricsSummary): boolean {
  const evidence = result?.completeness;
  const metrics = result?.metricSummary;
  const first = Date.parse(metrics?.firstObservedAt ?? "");
  const last = Date.parse(metrics?.lastObservedAt ?? "");
  return run.status === "completed" && result?.experiment?.id === run.id &&
    result.experiment.status === "completed" &&
    evidence?.evidenceComplete === true && evidence.droppedCount === 0 &&
    evidence.rejectedCount === 0 && evidence.staleSampleCount === 0 &&
    evidence.lastPersistenceError === null && Number.isFinite(metrics?.totalSamples) &&
    (metrics?.totalSamples ?? 0) > 0 && metrics?.staleSampleCount === 0 &&
    Number.isFinite(first) && Number.isFinite(last) && last >= first &&
    cached?.experimentId === run.id && cached.sampleCount === metrics?.totalSamples;
}

export function validateComparison(
  runs: ExperimentRecordDto[], results: Record<string, ExperimentResultsDto>,
  metrics: Record<string, SimulationRunMetricsSummary>,
): ComparisonValidation {
  if (runs.length !== 2 || runs[0].id === runs[1].id) {
    return { status: "incomplete", reasons: ["Select exactly two distinct runs for a fixed/adaptive comparison."] };
  }
  const [a, b] = runs;
  const mismatches: string[] = [];
  const missing: string[] = [];
  if (!["fixed", "adaptive"].includes(a.policyMode) || !["fixed", "adaptive"].includes(b.policyMode)) {
    missing.push("Policy mode is unavailable.");
  } else if (a.policyMode === b.policyMode) {
    mismatches.push("Policy modes must contain one fixed and one adaptive run.");
  }
  if (!a.scenarioKey || !b.scenarioKey) missing.push("Scenario is unavailable.");
  else if (a.scenarioKey !== b.scenarioKey) mismatches.push("Scenarios differ.");
  const ta = trafficSettings(a), tb = trafficSettings(b);
  if (ta === null || tb === null) missing.push("Traffic settings are unavailable.");
  else if (ta !== tb) mismatches.push("Traffic settings differ.");
  const da = a.trafficConfig?.durationSeconds, db = b.trafficConfig?.durationSeconds;
  if (!Number.isFinite(da) || !Number.isFinite(db) || da <= 0 || db <= 0) missing.push("Configured duration is unavailable.");
  else if (da !== db) mismatches.push("Configured experiment durations differ.");
  const elapsedA = elapsedMs(a), elapsedB = elapsedMs(b);
  if (elapsedA === null || elapsedB === null) missing.push("Recorded run durations are unavailable.");
  else if (Math.abs(elapsedA - elapsedB) > DURATION_TOLERANCE_MS) mismatches.push("Recorded run durations differ by more than 1 second.");
  const pa = recordedProfiles(a), pb = recordedProfiles(b);
  if (pa === null || pb === null) missing.push("Complete recorded service profiles are unavailable.");
  else if (pa !== pb) mismatches.push("Recorded service profiles differ.");
  if (!complete(a, results[a.id], metrics[a.id]) || !complete(b, results[b.id], metrics[b.id])) {
    missing.push("Both runs need complete, fully loaded evidence without dropped, rejected or stale samples.");
  }
  return { status: mismatches.length ? "mismatched" : missing.length ? "incomplete" : "compatible",
    reasons: [...mismatches, ...missing] };
}
