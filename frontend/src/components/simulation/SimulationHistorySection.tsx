import {
  SCENARIO_TITLE_BY_KEY,
  type ExperimentRecordDto,
  type SimulationRunMetricsSummary,
} from "../../types/simulation";

interface SimulationHistorySectionProps {
  history: ExperimentRecordDto[];
  loading: boolean;
  error: string | null;
  inspectedId: string | null;
  metricsCache: Record<string, SimulationRunMetricsSummary>;
  onRevisit: (experimentId: string) => void;
}

function fmtUtcShort(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 19)} UTC`;
}

export function SimulationHistorySection({
  history,
  loading,
  error,
  inspectedId,
  metricsCache,
  onRevisit,
}: SimulationHistorySectionProps) {
  return (
    <section
      aria-label="Simulation History"
      className="rounded-2xl border border-white/10 bg-[#0A171E]/75 p-5"
    >
      <div className="flex items-center justify-between gap-3 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Simulation History
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Previous Experiment Runs
          </h2>
        </div>
        <span className="text-xs text-white/45 tabular-nums">{history.length} runs</span>
      </div>

      {loading ? (
        <p className="py-5 text-xs text-white/50">Loading persisted experiment history…</p>
      ) : error ? (
        <p className="py-5 text-xs text-amber-300">
          History unavailable: {error}
        </p>
      ) : history.length === 0 ? (
        <p className="py-5 text-xs text-white/50">
          No simulation runs recorded yet. Click a scenario card above to run your first experiment.
        </p>
      ) : (
        <div className="mt-3 divide-y divide-white/[0.07]">
          {history.map((exp) => {
            const m = metricsCache[exp.id];
            const isInspected = exp.id === inspectedId;
            return (
              <div
                key={exp.id}
                className={`flex flex-wrap items-center justify-between gap-3 rounded-lg px-3 py-2.5 transition-colors ${
                  isInspected ? "bg-[#0050FF]/12" : "hover:bg-white/[0.03]"
                }`}
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-white">
                      {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                    </span>
                    <span className="rounded border border-white/10 bg-white/[0.03] px-2 py-0.5 text-[10px] font-medium text-white/70 uppercase">
                      {exp.status}
                    </span>
                    <span className="text-[11px] text-white/45 tabular-nums">
                      {fmtUtcShort(exp.startedAt ?? exp.createdAt)}
                    </span>
                  </div>
                  <p className="mt-0.5 truncate text-[11px] text-white/45">
                    {exp.name} · {exp.trafficConfig.users} users · {exp.trafficConfig.durationSeconds}s
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-4 text-xs tabular-nums">
                  <span className="text-white/65">
                    RPS:{" "}
                    <strong className="text-white">
                      {m?.throughputRps !== null && m?.throughputRps !== undefined
                        ? m.throughputRps.toFixed(1)
                        : "—"}
                    </strong>
                  </span>
                  <span className="text-white/65">
                    Avg Lat:{" "}
                    <strong className="text-white">
                      {m?.averageLatencyMs !== null && m?.averageLatencyMs !== undefined
                        ? `${Math.round(m.averageLatencyMs)} ms`
                        : "—"}
                    </strong>
                  </span>
                  <span className="text-white/65">
                    Err:{" "}
                    <strong className="text-white">
                      {m?.errorRate !== null && m?.errorRate !== undefined
                        ? `${(m.errorRate * 100).toFixed(2)}%`
                        : "—"}
                    </strong>
                  </span>

                  <button
                    type="button"
                    onClick={() => onRevisit(exp.id)}
                    className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      isInspected
                        ? "border-[#00D6FF]/60 bg-[#00D6FF]/15 text-[#00D6FF]"
                        : "border-white/15 bg-white/[0.03] text-white/80 hover:border-[#00D6FF]/45 hover:text-white"
                    }`}
                  >
                    {isInspected ? "Viewing" : "View Results"}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
