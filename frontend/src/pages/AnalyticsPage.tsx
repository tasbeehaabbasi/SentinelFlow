import { EyebrowLabel, PageHeader, SurfaceCard } from "../components/ui/InnerPagePrimitives";
import { InsightLine } from "../components/analytics/AnalyticsNotes";
import { peakInsight, trendInsight } from "../components/analytics/analyticsInsights";
import { HistoricalMetricRelationshipsSection } from "../components/predictions/HistoricalMetricRelationshipsSection";
import { historicalQuality, useAnalyticsDashboard } from "../hooks/useAnalyticsDashboard";
import { CONSTELLATION_SERVICES } from "../types/constellation";
import { SCENARIO_TITLE_BY_KEY, SIMULATION_SCENARIOS } from "../types/simulation";

interface AnalyticsPageProps {
  onNavigate?: (href: string) => void;
}

function fmt(value: number, digits: number): string {
  return Number.isInteger(value) && digits === 0 ? String(value) : value.toFixed(digits);
}

export function AnalyticsPage(_props: AnalyticsPageProps = {}) {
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

  const fixedRuns = model.experiments.filter((exp) => exp.policyMode === "fixed");
  const adaptiveRuns = model.experiments.filter((exp) => exp.policyMode === "adaptive");
  const fixedCompleted = fixedRuns.filter((exp) => exp.status === "completed").length;
  const adaptiveCompleted = adaptiveRuns.filter((exp) => exp.status === "completed").length;
  const fixed = model.selectedExperiment?.policyMode === "fixed" ? model.selectedExperiment : model.partner;
  const adaptive = model.selectedExperiment?.policyMode === "adaptive" ? model.selectedExperiment : model.partner;

  return (
    <div className="mx-auto max-w-[1180px] space-y-4 px-6 pt-5 pb-14">
      <PageHeader
        accent
        eyebrow="Analytics"
        title="Analytics"
        description="Experiment and service filters, fixed-versus-adaptive policy comparison, measured metric relationships, and raw historical samples."
      />

      <section aria-label="Analytics scope" className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <SurfaceCard accent asMotion={false} className="lg:col-span-7">
          <EyebrowLabel accent>Scope filters</EyebrowLabel>
          <div className="mt-4 flex flex-col gap-3 sm:flex-row">
            <label className="min-w-0 flex-1 text-[10px] tracking-[0.08em] text-zinc-300 uppercase">
              Experiment
              <select
                aria-label="Select analytics experiment"
                value={model.selectedExperimentId}
                onChange={(event) => model.setSelectedExperimentId(event.target.value)}
                className="mt-1.5 w-full rounded-xl border border-white/15 bg-black px-3 py-2 text-xs normal-case tracking-normal text-white focus:border-[#DCEDFF] focus:outline-none"
              >
                <option value="latest-window">Latest service window</option>
                {model.experiments.map((experiment) => (
                  <option key={experiment.id} value={experiment.id}>
                    {SCENARIO_TITLE_BY_KEY[experiment.scenarioKey]} · {experiment.name} · {experiment.status}
                  </option>
                ))}
              </select>
            </label>
            <label className="min-w-0 flex-1 text-[10px] tracking-[0.08em] text-zinc-300 uppercase">
              Service
              <select
                aria-label="Select analytics service"
                value={model.selectedServiceKey}
                onChange={(event) =>
                  model.setSelectedServiceKey(event.target.value as typeof model.selectedServiceKey)
                }
                className="mt-1.5 w-full rounded-xl border border-white/15 bg-black px-3 py-2 text-xs normal-case tracking-normal text-white focus:border-[#DCEDFF] focus:outline-none"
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
            <p className="mt-3 text-xs text-zinc-200">{model.experimentsError}</p>
          )}
          {!model.experimentsLoading && !model.catalogueComplete && !model.experimentsError && (
            <p className="mt-3 text-xs text-zinc-400">Catalogue is incomplete. Counts reflect loaded runs only.</p>
          )}
          <div className="mt-4 rounded-xl border border-white/12 bg-black/75 p-3.5">
            <p className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.14em] text-white uppercase">
              Scenario settings
            </p>
            {model.selectedExperiment ? (
              <p className="mt-1 text-sm text-zinc-200">
                {scenario} · policy mode {model.selectedExperiment.policyMode} ·{" "}
                {model.selectedExperiment.trafficConfig.users} users · spawn{" "}
                {model.selectedExperiment.trafficConfig.spawnRate} ·{" "}
                {model.selectedExperiment.trafficConfig.durationSeconds}s
              </p>
            ) : (
              <p className="mt-1 text-sm text-zinc-400">
                Latest service window is not a scenario run. Scenario settings appear when an experiment is selected.
              </p>
            )}
            <p className="mt-1 text-[11px] text-zinc-400">
              These figures are the recorded experiment configuration, not measured throughput.
            </p>
          </div>
        </SurfaceCard>

        <SurfaceCard accent asMotion={false} className="lg:col-span-5">
          <EyebrowLabel accent>Recorded experiments by scenario</EyebrowLabel>
          <p className="mt-1.5 text-[11px] text-zinc-400">Catalogue counts. Not operational measurements.</p>
          <ul className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
            {SIMULATION_SCENARIOS.map((item) => {
              const count = model.experiments.filter((row) => row.scenarioKey === item.key).length;
              return (
                <li key={item.key} className="min-w-0 rounded-xl border border-white/12 bg-black/60 px-3 py-2">
                  <p className="break-words text-xs font-medium text-white">{item.title}</p>
                  <p className="text-[11px] text-zinc-400 tabular-nums">
                    {model.experimentsLoading ? "…" : model.experimentsError ? "Unavailable" :
                      `${count} ${count === 1 ? "run" : "runs"}`}
                  </p>
                </li>
              );
            })}
          </ul>
        </SurfaceCard>
      </section>

      <SurfaceCard accent asMotion={false} aria-label="Fixed versus adaptive comparison">
        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-white/12 pb-3">
          <div>
            <EyebrowLabel accent>Policy comparison</EyebrowLabel>
            <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-xl font-medium tracking-[-0.02em] text-white">
              Fixed versus adaptive runs
            </h2>
          </div>
          <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400 tabular-nums">
            {model.experiments.length} total experiments
          </span>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="rounded-xl border border-white/15 bg-black/75 p-4">
            <p className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.14em] text-zinc-400 uppercase">
              Fixed baseline policy
            </p>
            <p className="mt-2 font-['Space_Grotesk',sans-serif] text-3xl font-semibold text-white tabular-nums">
              {model.experimentsLoading || model.experimentsError ? "—" : fixedRuns.length}
            </p>
            <p className="mt-1 text-xs text-zinc-400 tabular-nums">
              {fixedCompleted} completed · static token-bucket limits
            </p>
          </div>
          <div className="rounded-xl border border-white/15 bg-black/75 p-4">
            <p className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.14em] text-zinc-400 uppercase">
              Adaptive controller policy
            </p>
            <p className="mt-2 font-['Space_Grotesk',sans-serif] text-3xl font-semibold text-white tabular-nums">
              {model.experimentsLoading || model.experimentsError ? "—" : adaptiveRuns.length}
            </p>
            <p className="mt-1 text-xs text-zinc-400 tabular-nums">
              {adaptiveCompleted} completed · risk-driven rate adjustments
            </p>
          </div>
        </div>

        <p className="mt-3 text-xs text-zinc-400">
          {model.experimentsError ? "Experiment catalogue unavailable." : adaptiveRuns.length === 0
            ? "No adaptive-policy experiments are recorded in the catalogue yet. Paired outcome comparison will populate once fixed and adaptive runs exist for the same scenario."
            : "Counts reflect persisted experiment metadata. Select specific runs in Experiments → Comparison to inspect side-by-side results."}
        </p>
        <label className="mt-3 block text-xs text-zinc-300">
          Comparison run
          <select aria-label="Select comparison run" value={model.partnerId}
            disabled={!model.selectedExperiment} onChange={(event) => model.setPartnerId(event.target.value)}
            className="ml-2 rounded-xl border border-white/15 bg-black px-3 py-2">
            <option value="">Select a paired run</option>
            {model.experiments.filter((run) => run.id !== model.selectedExperimentId &&
              run.policyMode !== model.selectedExperiment?.policyMode).map((run) =>
              <option key={run.id} value={run.id}>{run.name} · {run.policyMode}</option>)}
          </select>
        </label>
        {model.comparisonLoading ? <p className="mt-2 text-xs">Loading comparison evidence…</p> :
          model.comparisonError ? <p role="status" className="mt-2 text-xs">{model.comparisonError}</p> :
          model.partnerId && model.validation.status !== "compatible" ?
            <p role="status" className="mt-2 text-xs">Comparison withheld. {model.validation.reasons.join(" ")}</p> :
          model.partnerId && fixed && adaptive && model.validation.status === "compatible" && (
            <div className="mt-3 grid gap-3 md:grid-cols-2" aria-label="Validated run outcomes">
              {[fixed, adaptive].map((run) => {
                const metric = model.comparison.metrics[run.id];
                const value = (n: number | null | undefined, suffix: string) =>
                  n != null && Number.isFinite(n) ? `${n.toFixed(1)}${suffix}` : "Unavailable";
                return <div key={run.id} className="rounded-xl border border-white/15 bg-black/75 p-3 text-xs">
                  <p className="text-white">{run.policyMode} · {run.name}</p>
                  <p>Run-wide mean latency {value(metric?.averageLatencyMs, " ms")}</p>
                  <p>Run-wide mean throughput {value(metric?.throughputRps, " rps")}</p>
                  <p>Mean error rate {value(metric?.errorRate == null ? null : metric.errorRate * 100, "%")}</p>
                </div>;
              })}
            </div>
          )}
      </SurfaceCard>

      <p className="text-xs text-zinc-400">
        Historical scope · {model.samples.length} samples loaded for the selected service.
        {model.sampleLimitHit ? " The API limit was reached. Earlier or additional samples may be missing." : ""}
        {" "}Historical values do not represent live telemetry.
      </p>

      {model.results && (
        <p className="text-xs text-zinc-400">
          Evidence {model.results.completeness.evidenceComplete ? "complete" : "incomplete"} ·{" "}
          {model.results.metricSummary.totalSamples} stored samples
          {model.results.metricSummary.firstObservedAt
            ? ` · ${model.results.metricSummary.firstObservedAt} to ${model.results.metricSummary.lastObservedAt ?? "—"}`
            : ""}
          {model.sampleLimitHit ? " · this view is truncated at the request limit" : ""}
        </p>
      )}
      {model.resultsError && model.selectedExperimentId !== "latest-window" && (
        <p className="text-xs text-zinc-200">{model.resultsError}</p>
      )}

      <div className="grid grid-cols-[repeat(auto-fit,minmax(180px,1fr))] gap-2.5">
        <InsightLine insight={trendInsight(latencyValues, "Latency", "ms")} />
        <InsightLine insight={trendInsight(cpuValues, "CPU utilization", "%")} />
        <InsightLine insight={trendInsight(rpsValues, "Request rate", "rps")} />
        <InsightLine insight={peakInsight(peaks, "error rate", (value) => value.toFixed(3))} />
        <InsightLine insight={trendInsight(queueValues, "Queue depth", "count")} />
      </div>

      <HistoricalMetricRelationshipsSection
        experiments={model.experiments}
        experimentsLoading={model.experimentsLoading}
        experimentsError={model.experimentsError}
        selectedExperimentId={model.selectedExperimentId}
        onSelectExperimentId={model.setSelectedExperimentId}
        selectedServiceKey={model.selectedServiceKey}
        onSelectServiceKey={model.setSelectedServiceKey}
        gatewaySamples={model.gatewaySamples}
        serviceSamples={model.serviceSamples}
        loading={model.loading}
        error={model.error}
        measuredFeatures={model.measuredFeatures}
        measuredFeaturesError={model.error}
        experimentResults={model.results}
        resultsLoading={model.loading}
        resultsError={model.resultsError}
        onRefresh={model.reload}
        latestScopeId="latest-window"
      />

      <SurfaceCard accent asMotion={false} aria-label="Historical records">
        <div className="flex flex-wrap items-end justify-between gap-2 border-b border-white/12 pb-3">
          <div>
            <EyebrowLabel accent>Historical records</EyebrowLabel>
            <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-xl font-medium tracking-[-0.02em] text-white">
              Samples behind the selected scope
            </h2>
          </div>
          <span className="font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400 tabular-nums">
            {orderedHistory.length} rows
          </span>
        </div>
        <div className="mt-3 max-h-[420px] overflow-auto">
          <table className="w-full min-w-[760px] border-collapse text-left text-xs">
            <thead className="sticky top-0 bg-[#0a0a0ce6] text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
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
                  <td colSpan={8} className="py-8 text-center text-zinc-400">
                    Loading historical samples…
                  </td>
                </tr>
              ) : model.error ? (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-zinc-200">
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
                  <tr key={`${sample.observedAt}-${sample.source}-${index}`} className="border-t border-white/12">
                    <td className="py-2 pr-3 tabular-nums text-zinc-200">{sample.observedAt}</td>
                    <td className="py-2 pr-3 text-zinc-300">{sample.source}</td>
                    <td className="py-2 pr-3 tabular-nums">{sample.cpu === null ? "Unavailable" : fmt(sample.cpu, 1)}</td>
                    <td className="py-2 pr-3 tabular-nums">
                      {sample.latencyMs === null ? "Unavailable" : fmt(sample.latencyMs, 0)}
                    </td>
                    <td className="py-2 pr-3 tabular-nums">{sample.rps === null ? "Unavailable" : fmt(sample.rps, 1)}</td>
                    <td className="py-2 pr-3 tabular-nums">
                      {sample.errorRate === null ? "Unavailable" : sample.errorRate.toFixed(3)}
                    </td>
                    <td className="py-2 pr-3 tabular-nums">
                      {sample.queueDepth === null ? "Unavailable" : String(sample.queueDepth)}
                    </td>
                    <td className="py-2 text-zinc-400">{historicalQuality(sample)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </SurfaceCard>
    </div>
  );
}
