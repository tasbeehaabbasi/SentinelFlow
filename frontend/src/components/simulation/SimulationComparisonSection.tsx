import {
  SCENARIO_TITLE_BY_KEY,
  type ExperimentRecordDto,
  type SimulationRunMetricsSummary,
} from "../../types/simulation";

interface SimulationComparisonSectionProps {
  history: ExperimentRecordDto[];
  comparedIds: string[];
  metricsCache: Record<string, SimulationRunMetricsSummary>;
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
  onToggleCompare,
}: SimulationComparisonSectionProps) {
  const comparedRuns = comparedIds
    .map((id) => history.find((e) => e.id === id))
    .filter((e): e is ExperimentRecordDto => Boolean(e));

  const maxRps = Math.max(
    1,
    ...comparedRuns.map((r) => metricsCache[r.id]?.throughputRps ?? 0),
  );
  const maxLat = Math.max(
    1,
    ...comparedRuns.map((r) => metricsCache[r.id]?.averageLatencyMs ?? 0),
  );

  let deltaNote: string | null = null;
  if (comparedRuns.length >= 2) {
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
      className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Side-by-Side Comparison
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Compare Experiment Runs
          </h2>
        </div>
        {deltaNote && (
          <span className="rounded-full border border-[#00D6FF]/35 bg-[#0050FF]/15 px-3 py-1 text-xs font-medium text-[#00D6FF]">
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
                      ? "border-[#00D6FF]/70 bg-[#0050FF]/20 text-white"
                      : "border-white/10 bg-[#071318]/75 text-white/60 hover:border-white/25 hover:text-white"
                  }`}
                >
                  {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]} · {exp.name.slice(-8)}
                </button>
              );
            })}
          </div>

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
                      className="rounded-xl border border-white/10 bg-[#071318]/80 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-white">
                          {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                        </span>
                        <span className="text-[10px] tracking-[0.08em] text-[#00D6FF] uppercase">
                          {exp.status}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-white/45">{exp.name}</p>

                      <dl className="mt-3 grid grid-cols-2 gap-2.5 text-xs tabular-nums">
                        <div>
                          <dt className="text-[10px] text-white/45 uppercase">Avg Latency</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {fmtNum(m?.averageLatencyMs, 0, " ms")}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-white/45 uppercase">Throughput</dt>
                          <dd className="mt-0.5 font-semibold text-[#00D6FF]">
                            {fmtNum(m?.throughputRps, 1, " rps")}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-white/45 uppercase">Error Rate</dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {m?.errorRate !== null && m?.errorRate !== undefined
                              ? `${(m.errorRate * 100).toFixed(2)}%`
                              : "—"}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-[10px] text-white/45 uppercase">Rejected</dt>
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

              {/* Simple Comparison Bar Chart */}
              <div className="flex flex-col justify-between rounded-xl border border-white/10 bg-[#071318]/80 p-4 lg:col-span-5">
                <h3 className="text-xs font-semibold tracking-[0.08em] text-white/80 uppercase">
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
                        <div className="flex justify-between text-[11px] text-white/75">
                          <span className="truncate font-medium">
                            {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                          </span>
                          <span className="tabular-nums text-white/55">
                            {fmtNum(m?.throughputRps, 1, " rps")} ·{" "}
                            {fmtNum(m?.averageLatencyMs, 0, " ms")}
                          </span>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.07]">
                          <div
                            className="h-full rounded-full bg-[#00D6FF]"
                            style={{ width: `${rpsPct}%` }}
                          />
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.07]">
                          <div
                            className="h-full rounded-full bg-[#0050FF]"
                            style={{ width: `${latPct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
                <div className="mt-3 flex items-center gap-4 text-[10px] text-white/50">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#00D6FF]" />
                    Throughput (RPS)
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#0050FF]" />
                    Avg Latency (ms)
                  </span>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
