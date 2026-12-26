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
      className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex items-center justify-between gap-3 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Simulation History
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Previous Experiment Runs
          </h2>
        </div>
        <span className="text-xs text-zinc-400 tabular-nums">{history.length} runs</span>
      </div>

      {loading ? (
        <p className="py-5 text-xs text-white/50">Loading persisted experiment history…</p>
      ) : error ? (
        <p className="py-5 text-xs text-zinc-200">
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
                  isInspected ? "bg-white/35" : "hover:bg-white/5"
                }`}
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-white">
                      {SCENARIO_TITLE_BY_KEY[exp.scenarioKey]}
                    </span>
                    <span className="rounded border border-white/15 bg-white/5 px-2 py-0.5 text-[10px] font-medium text-zinc-300 uppercase">
                      {exp.status}
                    </span>
                    <span className="text-[11px] text-zinc-400 tabular-nums">
                      {fmtUtcShort(exp.startedAt ?? exp.createdAt)}
                    </span>
                  </div>
                  <p className="mt-0.5 break-words text-[11px] text-zinc-400">
                    {exp.name} · {exp.trafficConfig.users} users · {exp.trafficConfig.durationSeconds}s
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-4 text-xs tabular-nums">
                  <span className="text-zinc-300">
                    RPS:{" "}
                    <strong className="text-white">
                      {m?.throughputRps !== null && m?.throughputRps !== undefined
                        ? m.throughputRps.toFixed(1)
                        : "—"}
                    </strong>
                  </span>
                  <span className="text-zinc-300">
                    Avg Lat:{" "}
                    <strong className="text-white">
                      {m?.averageLatencyMs !== null && m?.averageLatencyMs !== undefined
                        ? `${Math.round(m.averageLatencyMs)} ms`
                        : "—"}
                    </strong>
                  </span>
                  <span className="text-zinc-300">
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
                        ? "border-white/35 bg-white/35 text-white"
                        : "border-white/15 bg-white/5 text-zinc-200 hover:border-white/35 hover:text-white"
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
