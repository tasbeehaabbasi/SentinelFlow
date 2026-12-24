import {
  SCENARIO_TITLE_BY_KEY,
  type ExperimentRecordDto,
  type ExperimentResultsDto,
  type SimulationRunMetricsSummary,
} from "../../types/simulation";

interface SimulationResultsSectionProps {
  experiment: ExperimentRecordDto | null;
  results: ExperimentResultsDto | null;
  metrics: SimulationRunMetricsSummary | null;
  onStopActive: () => void;
  stopping: boolean;
}

function fmtNum(val: number | null | undefined, digits = 1, suffix = ""): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtInt(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return String(Math.round(val));
}

function fmtPct(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${(val * 100).toFixed(2)}%`;
}

export function SimulationResultsSection({
  experiment,
  results,
  metrics,
  onStopActive,
  stopping,
}: SimulationResultsSectionProps) {
  const isActive =
    experiment !== null &&
    (experiment.status === "starting" ||
      experiment.status === "running" ||
      experiment.status === "stopping");

  return (
    <section
      aria-label="Simulation Results"
      className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-3.5">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
            Simulation Results
          </span>
          <h2 className="mt-1 text-xl font-semibold tracking-[-0.02em] text-white">
            {experiment
              ? `${SCENARIO_TITLE_BY_KEY[experiment.scenarioKey]} · ${experiment.name}`
              : "No simulation run selected"}
          </h2>
          {experiment && (
            <p className="mt-0.5 text-xs text-white/55">
              Status: <span className="font-medium text-white/85">{experiment.status}</span> ·
              Policy: <span className="font-medium text-white/85">{experiment.policyMode}</span>
              {experiment.failureReason ? ` · ${experiment.failureReason}` : ""}
            </p>
          )}
        </div>

        {isActive && (
          <button
            type="button"
            onClick={onStopActive}
            disabled={stopping}
            className="rounded-lg border border-rose-400/40 bg-rose-500/10 px-3.5 py-1.5 text-xs font-medium text-rose-200 transition-colors hover:border-rose-400/70 hover:bg-rose-500/20 disabled:opacity-50"
          >
            {stopping ? "Stopping…" : "Stop Active Run"}
          </button>
        )}
      </div>

      {!experiment ? (
        <p className="py-6 text-sm text-white/50">
          Select any scenario card above to start a simulation run or choose a completed run from Simulation History below.
        </p>
      ) : (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Total Requests
              </p>
              <p className="mt-1 text-lg font-semibold text-white tabular-nums">
                {fmtInt(metrics?.totalRequestsReceived)}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Processed
              </p>
              <p className="mt-1 text-lg font-semibold text-[#00D6FF] tabular-nums">
                {fmtInt(metrics?.successfullyProcessedRequests)}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Rejected
              </p>
              <p className="mt-1 text-lg font-semibold text-white tabular-nums">
                {fmtInt(metrics?.rejectedRequests)}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Avg Latency (p95)
              </p>
              <p className="mt-1 text-lg font-semibold text-white tabular-nums">
                {fmtNum(metrics?.averageLatencyMs, 0, " ms")}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Peak Latency
              </p>
              <p className="mt-1 text-lg font-semibold text-white tabular-nums">
                {fmtNum(metrics?.peakLatencyMs, 0, " ms")}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Throughput
              </p>
              <p className="mt-1 text-lg font-semibold text-[#00D6FF] tabular-nums">
                {fmtNum(metrics?.throughputRps, 1, " rps")}
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-[#071318]/80 p-3">
              <p className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
                Error Rate
              </p>
              <p className="mt-1 text-lg font-semibold text-white tabular-nums">
                {fmtPct(metrics?.errorRate)}
              </p>
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#071318]/65 px-3.5 py-2.5 text-xs text-white/60">
            <div className="flex flex-wrap items-center gap-4">
              <span>
                HTTP 429:{" "}
                <strong className="font-medium text-white/85">
                  {metrics?.http429Count !== null && metrics?.http429Count !== undefined
                    ? metrics.http429Count
                    : "Not exposed by backend"}
                </strong>
              </span>
              <span>
                HTTP 503:{" "}
                <strong className="font-medium text-white/85">
                  {metrics?.http503Count !== null && metrics?.http503Count !== undefined
                    ? metrics.http503Count
                    : "Not exposed by backend"}
                </strong>
              </span>
              <span>
                Peak Simulated CPU:{" "}
                <strong className="font-medium text-white/85">
                  {fmtNum(metrics?.peakCpuPct, 1, "%")}
                </strong>
              </span>
            </div>
            {results && (
              <span>
                Evidence:{" "}
                <strong
                  className={
                    results.completeness.evidenceComplete ? "text-[#00D6FF]" : "text-amber-300"
                  }
                >
                  {results.completeness.evidenceComplete ? "Complete" : "Partial"}
                </strong>{" "}
                ({results.metricSummary.totalSamples} samples)
              </span>
            )}
          </div>
        </>
      )}
    </section>
  );
}
