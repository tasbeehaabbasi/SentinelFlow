import {
  SCENARIO_TITLE_BY_KEY,
  type ExperimentRecordDto,
  type ExperimentResultsDto,
  type SimulationRunMetricsSummary,
} from "../../types/simulation";
import { validateComparison } from "../../services/comparisonValidation";

interface SimulationComparisonSectionProps {
  history: ExperimentRecordDto[];
  comparedIds: string[];
  metricsCache: Record<string, SimulationRunMetricsSummary>;
  resultsCache: Record<string, ExperimentResultsDto>;
  onToggleCompare: (experimentId: string) => void;
}

function fmtNum(val: number | null | undefined, digits = 1, suffix = ""): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

export function SimulationComparisonSection({
  history,
  comparedIds,
  metricsCache,
  resultsCache,
  onToggleCompare,
}: SimulationComparisonSectionProps) {
  const comparedRuns = comparedIds
    .map((id) => history.find((e) => e.id === id))
    .filter((e): e is ExperimentRecordDto => Boolean(e));
  const validation = validateComparison(comparedRuns, resultsCache, metricsCache);

  const maxRps = Math.max(
    1,
    ...comparedRuns.map((r) => metricsCache[r.id]?.throughputRps ?? 0),
  );
  const maxLat = Math.max(
    1,
    ...comparedRuns.map((r) => metricsCache[r.id]?.averageLatencyMs ?? 0),
  );

  let deltaNote: string | null = null;
  if (validation.status === "compatible") {
    const first = metricsCache[comparedRuns[0].id];
    const second = metricsCache[comparedRuns[1].id];
    if (
      first?.throughputRps !== null &&
      first?.throughputRps !== undefined &&
      second?.throughputRps !== null &&
      second?.throughputRps !== undefined &&
      first.throughputRps > 0
    ) {
      const pct = ((second.throughputRps - first.throughputRps) / first.throughputRps) * 100;
      const sign = pct >= 0 ? "+" : "";
      deltaNote = `Throughput delta (${comparedRuns[1].name} vs ${comparedRuns[0].name}): ${sign}${pct.toFixed(1)}%`;
    }
  }

  return (
    <section
      aria-label="Side-by-Side Simulation Comparison"
      className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Side-by-Side Comparison
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Compare Experiment Runs
          </h2>
        </div>
        {deltaNote && (
          <span className="rounded-full border border-white/35 bg-white/35 px-3 py-1 text-xs font-medium text-white">
            {deltaNote}
          </span>
        )}
      </div>

      {history.length < 2 ? (
        <p className="py-5 text-xs text-white/50">
          Run at least two scenarios to compare Average Latency, Throughput, Error Rate, and Rejected Requests side by side.
        </p>
      ) : (
        <>
          {/* Run selector chips (up to 4 runs) */}
          <div className="mt-3 flex flex-wrap gap-2">
            {history.slice(0, 10).map((exp) => {
              const checked = comparedIds.includes(exp.id);
              return (
                <button
                  key={exp.id}
                  type="button"
                  aria-pressed={checked}
                  onClick={() => onToggleCompare(exp.id)}
                  className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    checked
                      ? "border-white/35 bg-white/35 text-white"
                      : "border-white/15 bg-black/75 text-zinc-400 hover:border-white/15 hover:text-white"
                  }`}
                >
                  {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]} · {exp.name.slice(-8)}
                </button>
              );
            })}
          </div>

          {comparedRuns.length >= 2 && (
            <div role="status" className="mt-3 rounded-xl border border-white/15 bg-black/75 p-3 text-xs text-zinc-300">
              <p className="font-medium text-white">
                {validation.status === "compatible" ? "Compatible fixed/adaptive comparison" :
                  validation.status === "mismatched" ? "Incompatible comparison" : "Comparison evidence incomplete"}
              </p>
              {validation.reasons.length > 0 && <>
                <ul className="mt-1 list-disc pl-4">
                  {validation.reasons.map((reason) => <li key={reason}>{reason}</li>)}
                </ul>
                <p className="mt-1">Individual run details remain available. Comparative deltas are withheld.</p>
              </>}
            </div>
          )}

          {comparedRuns.length < 2 ? (
            <p className="py-5 text-xs text-white/50">
              Select at least two runs above to view side-by-side comparison metrics.
            </p>
          ) : (
            <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-12">
              {/* Comparison Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:col-span-7">
                {comparedRuns.map((exp) => {
                  const m = metricsCache[exp.id];
                  return (
                    <div
                      key={exp.id}
                      className="rounded-xl border border-white/15 bg-black/75 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-white">
                          {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                        </span>
                        <span className="text-[10px] tracking-[0.08em] text-white uppercase">
                          {exp.status}
                        </span>
                      </div>
                      <p className="mt-0.5 break-words text-[11px] text-zinc-400">{exp.name}</p>

                      <dl className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5 text-xs tabular-nums">
                        <div>
                          <dt className="text-[10px] text-zinc-400 uppercase">Avg Latency</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {fmtNum(m?.averageLatencyMs, 0, " ms")}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-zinc-400 uppercase">Throughput</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {fmtNum(m?.throughputRps, 1, " rps")}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-zinc-400 uppercase">Error Rate</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {m?.errorRate !== null && m?.errorRate !== undefined
                              ? `${(m.errorRate * 100).toFixed(2)}%`
                              : "—"}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-zinc-400 uppercase">Rejected</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {m?.rejectedRequests !== null && m?.rejectedRequests !== undefined
                              ? m.rejectedRequests
                              : "—"}
                          </dd>
                        </div>
                      </dl>
                    </div>
                  );
                })}
              </div>

              {/* Comparison chart requires verified compatibility. */}
              {validation.status === "compatible" && <div className="flex flex-col justify-between rounded-xl border border-white/15 bg-black/75 p-4 lg:col-span-5">
                <h3 className="text-xs font-semibold tracking-[0.08em] text-zinc-200 uppercase">
                  Throughput &amp; Latency Comparison
                </h3>
                <div className="mt-3 space-y-3">
                  {comparedRuns.map((exp) => {
                    const m = metricsCache[exp.id];
                    const rpsPct =
                      m?.throughputRps !== null && m?.throughputRps !== undefined
                        ? Math.max(4, (m.throughputRps / maxRps) * 100)
                        : 0;
                    const latPct =
                      m?.averageLatencyMs !== null && m?.averageLatencyMs !== undefined
                        ? Math.max(4, (m.averageLatencyMs / maxLat) * 100)
                        : 0;
                    return (
                      <div key={exp.id} className="space-y-1">
                        <div className="flex justify-between text-[11px] text-zinc-200">
                          <span className="min-w-0 break-words font-medium">
                            {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                          </span>
                          <span className="tabular-nums text-zinc-400">
                            {fmtNum(m?.throughputRps, 1, " rps")} ·{" "}
                            {fmtNum(m?.averageLatencyMs, 0, " ms")}
                          </span>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/5">
                          <div
                            className="h-full rounded-full bg-white"
                            style={{ width: `${rpsPct}%` }}
                          />
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/5">
                          <div
                            className="h-full rounded-full bg-white"
                            style={{ width: `${latPct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
                <div className="mt-3 flex items-center gap-4 text-[10px] text-white/50">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-white" />
                    Throughput (RPS)
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-white" />
                    Avg Latency (ms)
                  </span>
                </div>
              </div>}
            </div>
          )}
        </>
      )}
    </section>
  );
}
