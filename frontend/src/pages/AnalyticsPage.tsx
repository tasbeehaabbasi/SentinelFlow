import { Sidebar, useSidebarSessionState } from "../components/Sidebar";
import { InsightLine, ReservedAnalyticsCard } from "../components/analytics/AnalyticsNotes";
import { peakInsight, trendInsight } from "../components/analytics/analyticsInsights";
import { ObservabilityChart } from "../components/observability/ObservabilityChart";
import { useAnalyticsDashboard } from "../hooks/useAnalyticsDashboard";
import { CONSTELLATION_SERVICES } from "../types/constellation";
import { SCENARIO_TITLE_BY_KEY, SIMULATION_SCENARIOS } from "../types/simulation";

interface AnalyticsPageProps {
  onNavigate?: (href: string) => void;
}

function fmt(value: number, digits: number): string {
  return Number.isInteger(value) && digits === 0 ? String(value) : value.toFixed(digits);
}

export function AnalyticsPage({ onNavigate }: AnalyticsPageProps) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();
  const model = useAnalyticsDashboard();
  const service = CONSTELLATION_SERVICES.find((item) => item.id === model.selectedServiceKey);
  const serviceSamples = service
    ? model.samples.filter((sample) => sample.serviceId === service.backendServiceId)
    : [];
  const gateway = serviceSamples.filter((sample) => sample.source === "gateway");
  const cpuSamples = serviceSamples.filter((sample) => sample.source === "service");
  const orderedHistory = [...serviceSamples].sort(
    (a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt),
  );

  const latencyValues = [...gateway]
    .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt))
    .filter((sample) => !sample.isStale && sample.latencyMs !== null)
    .map((sample) => sample.latencyMs as number);
  const rpsValues = [...gateway]
    .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt))
    .filter((sample) => !sample.isStale && sample.rps !== null)
    .map((sample) => sample.rps as number);
  const queueValues = [...gateway]
    .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt))
    .filter((sample) => !sample.isStale && sample.queueDepth !== null)
    .map((sample) => sample.queueDepth as number);
  const cpuValues = [...cpuSamples]
    .sort((a, b) => Date.parse(a.observedAt) - Date.parse(b.observedAt))
    .filter((sample) => !sample.isStale && sample.cpu !== null)
    .map((sample) => sample.cpu as number);

  const peaks = CONSTELLATION_SERVICES.map((item) => {
    const rates = model.samples
      .filter(
        (sample) =>
          sample.serviceId === item.backendServiceId &&
          sample.source === "gateway" &&
          !sample.isStale &&
          sample.errorRate !== null &&
          Number.isFinite(sample.errorRate),
      )
      .map((sample) => sample.errorRate as number);
    return rates.length
      ? { serviceName: item.displayName, value: Math.max(...rates) }
      : null;
  }).filter((row): row is { serviceName: string; value: number } => row !== null);

  const scenario = model.selectedExperiment
    ? SCENARIO_TITLE_BY_KEY[model.selectedExperiment.scenarioKey]
    : null;

  return (
    <div className="min-h-screen overflow-x-hidden bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="analytics"
        onNavigateTo={onNavigate}
      />
      <main
        className={`pt-14 transition-[padding] duration-300 ease-out lg:pt-0 ${
          sidebarExpanded ? "lg:pl-[244px]" : "lg:pl-[72px]"
        }`}
      >
        <div className="mx-auto max-w-[1440px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
          <header className="border-b border-white/10 pb-4">
            <p className="text-[10px] font-medium tracking-[0.22em] text-[#00D6FF] uppercase">SentinelFlow</p>
            <h1 className="mt-1 text-2xl font-semibold tracking-[-0.03em] sm:text-3xl">Analytics</h1>
            <p className="mt-1 max-w-2xl text-xs text-white/60 sm:text-sm">
              Historical measurements from recorded experiments, with short observations only where the samples support them.
            </p>
          </header>

          <section aria-label="Analytics scope" className="grid grid-cols-1 gap-3 lg:grid-cols-[1.4fr_1fr]">
            <div className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-4">
              <div className="flex flex-col gap-3 sm:flex-row">
                <label className="min-w-0 flex-1 text-[10px] tracking-[0.08em] text-white/40 uppercase">
                  Experiment
                  <select
                    aria-label="Select analytics experiment"
                    value={model.selectedExperimentId}
                    onChange={(event) => model.setSelectedExperimentId(event.target.value)}
                    className="mt-1 w-full rounded-lg border border-white/15 bg-[#071318] px-3 py-2 text-xs normal-case tracking-normal text-white focus:border-[#00D6FF] focus:outline-none"
                  >
                    <option value="latest-window">Latest service window</option>
                    {model.experiments.map((experiment) => (
                      <option key={experiment.id} value={experiment.id}>
                        {SCENARIO_TITLE_BY_KEY[experiment.scenarioKey]} · {experiment.name} · {experiment.status}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="min-w-0 flex-1 text-[10px] tracking-[0.08em] text-white/40 uppercase">
                  Service
                  <select
                    aria-label="Select analytics service"
                    value={model.selectedServiceKey}
                    onChange={(event) =>
                      model.setSelectedServiceKey(event.target.value as typeof model.selectedServiceKey)
                    }
                    className="mt-1 w-full rounded-lg border border-white/15 bg-[#071318] px-3 py-2 text-xs normal-case tracking-normal text-white focus:border-[#00D6FF] focus:outline-none"
                  >
                    {CONSTELLATION_SERVICES.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.displayName}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {model.experimentsError && (
                <p className="mt-3 text-xs text-amber-200">{model.experimentsError}</p>
              )}
              <div className="mt-4 rounded-xl border border-white/10 bg-[#071318]/80 p-3">
                <p className="text-[10px] tracking-[0.14em] text-[#00D6FF] uppercase">Scenario settings</p>
                {model.selectedExperiment ? (
                  <p className="mt-1 text-sm text-white/80">
                    {scenario} · policy mode {model.selectedExperiment.policyMode} ·{" "}
                    {model.selectedExperiment.trafficConfig.users} users · spawn{" "}
                    {model.selectedExperiment.trafficConfig.spawnRate} ·{" "}
                    {model.selectedExperiment.trafficConfig.durationSeconds}s
                  </p>
                ) : (
                  <p className="mt-1 text-sm text-white/55">
                    Latest service window is not a scenario run. Scenario settings appear when an experiment is selected.
                  </p>
                )}
                <p className="mt-1 text-[11px] text-white/40">
                  These figures are the recorded experiment configuration, not measured throughput.
                </p>
              </div>
            </div>

            <div className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-4">
              <p className="text-[10px] tracking-[0.14em] text-white/40 uppercase">Recorded experiments by scenario</p>
              <p className="mt-1 text-[11px] text-white/40">Catalogue counts. Not operational measurements.</p>
              <ul className="mt-3 grid grid-cols-2 gap-2">
                {SIMULATION_SCENARIOS.map((item) => {
                  const count = model.experiments.filter((row) => row.scenarioKey === item.key).length;
                  return (
                    <li key={item.key} className="rounded-lg border border-white/10 px-2.5 py-2">
                      <p className="truncate text-xs font-medium text-white">{item.title}</p>
                      <p className="text-[11px] text-white/50 tabular-nums">
                        {model.experimentsLoading ? "…" : `${count} ${count === 1 ? "run" : "runs"}`}
                      </p>
                    </li>
                  );
                })}
              </ul>
            </div>
          </section>

          {model.results && (
            <p className="text-xs text-white/55">
              Evidence {model.results.completeness.evidenceComplete ? "complete" : "incomplete"} ·{" "}
              {model.results.metricSummary.totalSamples} stored samples
              {model.results.metricSummary.firstObservedAt
                ? ` · ${model.results.metricSummary.firstObservedAt} to ${model.results.metricSummary.lastObservedAt ?? "—"}`
                : ""}
              {model.sampleLimitHit ? " · this view is truncated at the request limit" : ""}
            </p>
          )}
          {model.resultsError && model.selectedExperimentId !== "latest-window" && (
            <p className="text-xs text-amber-200">{model.resultsError}</p>
          )}

          <section aria-label="Measured analytics" className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div>
              <ObservabilityChart
                title="Response latency"
                subtitle={scenario ? `Measured during ${scenario}` : "Measured gateway p95"}
                unit="ms"
                samples={gateway}
                accessor={(sample) => sample.latencyMs}
                loading={model.loading}
                error={model.error}
                emptyMessage="No gateway latency samples for this selection."
                className="h-[240px]"
              />
              <InsightLine insight={trendInsight(latencyValues, "Latency", "ms")} />
            </div>
            <div>
              <ObservabilityChart
                title="CPU utilization"
                subtitle="Measured service CPU"
                unit="%"
                samples={cpuSamples}
                accessor={(sample) => sample.cpu}
                color="#0050FF"
                fixedMax={100}
                loading={model.loading}
                error={model.error}
                emptyMessage="No service CPU samples for this selection."
                className="h-[240px]"
              />
              <InsightLine insight={trendInsight(cpuValues, "CPU utilization", "%")} />
            </div>
            <div>
              <ObservabilityChart
                title="Requests per second"
                subtitle="Measured gateway throughput"
                unit=""
                samples={gateway}
                accessor={(sample) => sample.rps}
                color="#38BDF8"
                loading={model.loading}
                error={model.error}
                emptyMessage="No gateway throughput samples for this selection."
                className="h-[230px]"
              />
              <InsightLine insight={trendInsight(rpsValues, "Request rate", "rps")} />
            </div>
            <div>
              <ObservabilityChart
                title="Error rate"
                subtitle="Measured gateway error ratio"
                unit=""
                samples={gateway}
                accessor={(sample) => sample.errorRate}
                kind="bar"
                color="#38BDF8"
                fixedMax={0.35}
                valueFormatter={(value) => value.toFixed(2)}
                loading={model.loading}
                error={model.error}
                emptyMessage="No gateway error-rate samples for this selection."
                className="h-[230px]"
              />
              <InsightLine insight={peakInsight(peaks, "error rate", (value) => value.toFixed(3))} />
            </div>
            <div className="lg:col-span-2">
              <ObservabilityChart
                title="Queue depth"
                subtitle="Measured waiting requests"
                unit=""
                samples={gateway}
                accessor={(sample) => sample.queueDepth}
                kind="bar"
                color="#0050FF"
                loading={model.loading}
                error={model.error}
                emptyMessage="No queue-depth samples for this selection."
                className="h-[220px]"
              />
              <InsightLine insight={trendInsight(queueValues, "Queue depth", "count")} />
            </div>
          </section>

          <section aria-label="Historical records" className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-4 sm:p-5">
            <div className="flex flex-wrap items-end justify-between gap-2 border-b border-white/10 pb-3">
              <div>
                <span className="text-[10px] font-medium tracking-[0.18em] text-emerald-300 uppercase">
                  Historical records
                </span>
                <h2 className="mt-1 text-lg font-semibold">Samples behind these charts</h2>
              </div>
              <span className="text-xs text-white/45 tabular-nums">{orderedHistory.length} rows</span>
            </div>
            <div className="mt-3 max-h-[420px] overflow-auto">
              <table className="w-full min-w-[760px] border-collapse text-left text-xs">
                <thead className="sticky top-0 bg-[#0A171E] text-[10px] tracking-[0.08em] text-white/45 uppercase">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Observed</th>
                    <th className="py-2 pr-3 font-medium">Source</th>
                    <th className="py-2 pr-3 font-medium">CPU</th>
                    <th className="py-2 pr-3 font-medium">Latency</th>
                    <th className="py-2 pr-3 font-medium">RPS</th>
                    <th className="py-2 pr-3 font-medium">Error rate</th>
                    <th className="py-2 pr-3 font-medium">Queue</th>
                    <th className="py-2 font-medium">Quality</th>
                  </tr>
                </thead>
                <tbody>
                  {model.loading ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-white/45">
                        Loading historical samples…
                      </td>
                    </tr>
                  ) : model.error ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-amber-200">
                        {model.error}
                      </td>
                    </tr>
                  ) : orderedHistory.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-white/50">
                        No historical samples for this service and selection.
                      </td>
                    </tr>
                  ) : (
                    orderedHistory.map((sample, index) => (
                      <tr key={`${sample.observedAt}-${sample.source}-${index}`} className="border-t border-white/[0.06]">
                        <td className="py-2 pr-3 tabular-nums text-white/80">{sample.observedAt}</td>
                        <td className="py-2 pr-3 text-white/70">{sample.source}</td>
                        <td className="py-2 pr-3 tabular-nums">{sample.cpu === null ? "—" : fmt(sample.cpu, 1)}</td>
                        <td className="py-2 pr-3 tabular-nums">
                          {sample.latencyMs === null ? "—" : fmt(sample.latencyMs, 0)}
                        </td>
                        <td className="py-2 pr-3 tabular-nums">{sample.rps === null ? "—" : fmt(sample.rps, 1)}</td>
                        <td className="py-2 pr-3 tabular-nums">
                          {sample.errorRate === null ? "—" : sample.errorRate.toFixed(3)}
                        </td>
                        <td className="py-2 pr-3 tabular-nums">
                          {sample.queueDepth === null ? "—" : String(sample.queueDepth)}
                        </td>
                        <td className="py-2 text-white/60">{sample.isStale ? "Stale" : "Usable"}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section aria-label="Reserved analytics" className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <ReservedAnalyticsCard
              label="Data Not Available"
              title="Fixed versus adaptive outcomes"
              explanation="Policy mode is stored on each experiment, but no comparison endpoint pairs a fixed run with an adaptive run or reports outcome differences. This section will not infer a winner from mode alone."
            />
            <ReservedAnalyticsCard
              label="Under Development"
              title="Prediction quality"
              explanation="Degradation predictions are not exposed over HTTP yet, so accuracy against later latency or error rate cannot be calculated."
            />
            <ReservedAnalyticsCard
              label="Coming Soon"
              title="Controller effect on response time"
              explanation="Controller decisions are not recorded. A change in latency is not attributed to an intervention."
            />
          </section>
        </div>
      </main>
    </div>
  );
}
