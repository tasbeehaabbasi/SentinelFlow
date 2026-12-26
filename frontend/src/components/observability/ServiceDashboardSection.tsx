import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  HelpCircle,
  RefreshCw,
  XCircle,
} from "lucide-react";
import type { ConstellationServiceConfig } from "../../types/constellation";
import type { MetricSample, ServiceTelemetryState } from "../../services/observabilityApi";
import { ObservabilityChart } from "./ObservabilityChart";

interface ServiceDashboardSectionProps {
  service: ConstellationServiceConfig;
  telemetry: ServiceTelemetryState;
  isSelected: boolean;
  onBackToConstellation: () => void;
  onRefresh: () => void;
  refreshing: boolean;
}

const PRIORITY_STYLE = {
  critical: "border-white/35 bg-[#0a0a0ad9] text-white",
  normal: "border-white/20 bg-[#0a0a0ad9] text-zinc-200",
  background: "border-white/15 bg-[#0a0a0ad9] text-zinc-400",
} as const;

const HEALTH_META = {
  healthy: { label: "Healthy", Icon: CheckCircle2, text: "text-white" },
  degraded: { label: "Degraded", Icon: AlertTriangle, text: "text-zinc-200" },
  unavailable: { label: "Unavailable", Icon: XCircle, text: "text-white" },
  unknown: { label: "No Data", Icon: HelpCircle, text: "text-zinc-400" },
} as const;

function fmtNum(val: number | null | undefined, digits = 1, suffix = ""): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtErr(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${(val * 100).toFixed(2)}%`;
}

function fmtUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(11, 19)} UTC`;
}

function freshnessLabel(freshness: ServiceTelemetryState["freshness"]): string {
  if (freshness === "fresh") return "Fresh";
  if (freshness === "stale") return "Stale (>3s)";
  return "No data";
}

function freshnessClass(freshness: ServiceTelemetryState["freshness"]): string {
  if (freshness === "fresh") return "text-white";
  if (freshness === "stale") return "text-zinc-300";
  return "text-zinc-500";
}

function evidenceText(telemetry: ServiceTelemetryState): string {
  if (!telemetry.completeness) return "Unavailable";
  if (telemetry.completeness.evidenceComplete) return "Complete";
  return `Incomplete (${telemetry.completeness.droppedCount} drop / ${telemetry.completeness.rejectedCount} rej)`;
}

function computeSeriesRange(
  samples: MetricSample[],
  accessor: (s: MetricSample) => number | null,
): { min: number | null; max: number | null } {
  const vals = samples
    .map(accessor)
    .filter((v): v is number => v !== null && Number.isFinite(v));
  if (vals.length === 0) return { min: null, max: null };
  return { min: Math.min(...vals), max: Math.max(...vals) };
}

function GaugeBar({
  label,
  valueText,
  ratio,
  meta,
}: {
  label: string;
  valueText: string;
  ratio: number | null;
  meta: string;
  color?: string;
}) {
  const pct =
    ratio !== null && Number.isFinite(ratio)
      ? Math.max(0, Math.min(100, ratio * 100))
      : 0;

  return (
    <div className="flex flex-col justify-between border border-white/15 bg-[#0a0a0ad9] p-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.08em] text-zinc-400 uppercase">
          {label}
        </span>
        <span className="font-['IBM_Plex_Mono',monospace] text-sm font-medium text-white tabular-nums xl:text-base">
          {valueText}
        </span>
      </div>
      <div className="mt-2 h-1.5 w-full overflow-hidden bg-white/10">
        <div
          className="h-full bg-white transition-[width] duration-300"
          style={{ width: `${ratio === null ? 0 : pct}%` }}
        />
      </div>
      <p className="mt-1 truncate text-[10px] text-zinc-400">{meta}</p>
    </div>
  );
}

function HeaderActions({
  onRefresh,
  onBackToConstellation,
  refreshing,
}: {
  onRefresh: () => void;
  onBackToConstellation: () => void;
  refreshing: boolean;
}) {
  return (
    <div className="flex shrink-0 items-center gap-2">
      <button
        type="button"
        onClick={onRefresh}
        disabled={refreshing}
        className="inline-flex cursor-pointer items-center gap-1.5 border border-white/25 bg-[#0a0a0ad9] px-3 py-1.5 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium text-white transition-colors hover:border-white hover:bg-white/10 disabled:opacity-50"
      >
        <RefreshCw className={`h-3 w-3 text-white ${refreshing ? "animate-spin" : ""}`} />
        <span>Refresh</span>
      </button>
      <button
        type="button"
        onClick={onBackToConstellation}
        className="inline-flex cursor-pointer items-center gap-1.5 border border-white/25 bg-[#0a0a0ad9] px-3 py-1.5 font-['IBM_Plex_Mono',monospace] text-[11px] font-medium text-white transition-colors hover:border-white hover:bg-white/10"
      >
        <ArrowUp className="h-3 w-3 text-white" />
        <span>Back to top</span>
      </button>
    </div>
  );
}

function ServiceBadges({
  service,
  telemetry,
}: {
  service: ConstellationServiceConfig;
  telemetry: ServiceTelemetryState;
}) {
  const health = HEALTH_META[telemetry.derivedHealth];
  const HealthIcon = health.Icon;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="font-['IBM_Plex_Mono',monospace] text-[11px] font-medium tracking-[0.2em] text-zinc-300 uppercase">
        Service {service.index} · {service.id}
      </span>
      <span
        className={`inline-flex items-center border px-2 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.1em] uppercase ${PRIORITY_STYLE[service.priority]}`}
      >
        {service.priority}
      </span>
      <span
        className={`inline-flex items-center gap-1.5 border border-white/20 bg-[#0a0a0ad9] px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium ${health.text}`}
      >
        <HealthIcon className="h-3 w-3 shrink-0" aria-hidden="true" />
        {health.label}
      </span>
    </div>
  );
}

function MetadataPairs({
  service,
  telemetry,
  primary,
  compact = false,
}: {
  service: ConstellationServiceConfig;
  telemetry: ServiceTelemetryState;
  primary: MetricSample | null;
  compact?: boolean;
}) {
  return (
    <dl
      className={
        compact
          ? "grid grid-cols-2 gap-x-3 gap-y-2 text-[10.5px]"
          : "grid grid-cols-2 gap-x-3 gap-y-2 text-[11px] sm:grid-cols-3"
      }
    >
      <div className={compact ? "col-span-2" : ""}>
        <dt className="text-[9.5px] tracking-[0.08em] text-zinc-400 uppercase">
          Workload Route{service.workloadRoutes.length > 1 ? "s" : ""}
        </dt>
        <dd className="mt-0.5 truncate font-medium text-zinc-100">
          {service.workloadRoutes.join(" · ")}
        </dd>
      </div>
      <div>
        <dt className="text-[9.5px] tracking-[0.08em] text-zinc-400 uppercase">
          Data Freshness
        </dt>
        <dd className={`mt-0.5 font-medium ${freshnessClass(telemetry.freshness)}`}>
          {freshnessLabel(telemetry.freshness)}
        </dd>
      </div>
      <div>
        <dt className="text-[9.5px] tracking-[0.08em] text-zinc-400 uppercase">
          Last Observed
        </dt>
        <dd className="mt-0.5 font-medium text-zinc-200 tabular-nums">
          {fmtUtc(primary?.observedAt)}
        </dd>
      </div>
      <div>
        <dt className="text-[9.5px] tracking-[0.08em] text-zinc-400 uppercase">
          Evidence Integrity
        </dt>
        <dd className="mt-0.5 truncate font-medium text-zinc-200">
          {evidenceText(telemetry)}
        </dd>
      </div>
      <div>
        <dt className="text-[9.5px] tracking-[0.08em] text-zinc-400 uppercase">
          Internal Endpoint
        </dt>
        <dd className="mt-0.5 truncate font-mono text-[10px] text-zinc-300">
          {service.internalUrl}
        </dd>
      </div>
    </dl>
  );
}

/**
 * 01 · Identity — Verification Command Console
 * Composition: Full-height left vertical metric rail + right stacked hero latency
 *              chart above side-by-side RPS and Error Ratio panels.
 */
function IdentityLayout({
  service,
  telemetry,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: Omit<ServiceDashboardSectionProps, "isSelected">) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const emptyMsg = telemetry.error
    ? "Backend metrics endpoint returned an error."
    : "No persisted verification samples recorded yet.";

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 lg:grid lg:grid-cols-12">
      {/* Left vertical command rail */}
      <aside className="flex min-h-0 flex-col justify-between gap-2 rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-3.5 lg:col-span-3">
        <div>
          <ServiceBadges service={service} telemetry={telemetry} />
          <h2 className="mt-1.5 text-xl font-semibold tracking-[-0.03em] text-white xl:text-2xl">
            {service.displayName}
          </h2>
          <p className="mt-1 text-[11.5px] leading-snug text-zinc-400">
            {service.responsibility}
          </p>

          <div className="mt-3 border-t border-white/15 pt-2.5">
            <p className="text-[10px] font-medium tracking-[0.14em] text-zinc-400 uppercase">
              P95 Verification Latency
            </p>
            <p className="mt-0.5 text-2xl font-semibold tracking-[-0.03em] text-white tabular-nums xl:text-3xl">
              {fmtNum(primary?.latencyMs, 0, " ms")}
            </p>
            <p className="mt-0.5 text-[10px] text-zinc-400">Trailing 10s gateway window</p>
          </div>

          <dl className="mt-2.5 divide-y divide-white/[0.07] border-y border-starlight/[0.07] text-[11.5px]">
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Throughput (RPS)</dt>
              <dd className="font-semibold text-white tabular-nums">
                {fmtNum(primary?.rps, 1)}
              </dd>
            </div>
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Baseline Limit</dt>
              <dd className="font-medium text-zinc-200 tabular-nums">
                {service.baselineRps} RPS
              </dd>
            </div>
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Error Ratio</dt>
              <dd className="font-semibold text-white tabular-nums">
                {fmtErr(primary?.errorRate)}
              </dd>
            </div>
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Queue Depth</dt>
              <dd className="font-semibold text-white tabular-nums">
                {gw?.queueDepth ?? "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Simulated CPU</dt>
              <dd className="font-semibold text-white tabular-nums">
                {fmtNum(svc?.cpu, 1, "%")}
              </dd>
            </div>
            <div className="flex items-center justify-between py-1.5">
              <dt className="text-white/50">Sample Count</dt>
              <dd className="font-semibold text-white tabular-nums">
                {primary?.sampleCount ?? "—"}
              </dd>
            </div>
          </dl>
        </div>

        <div className="space-y-2.5">
          <MetadataPairs service={service} telemetry={telemetry} primary={primary} compact />
          <div className="flex items-center gap-2 border-t border-white/15 pt-2.5">
            <HeaderActions
              onRefresh={onRefresh}
              onBackToConstellation={onBackToConstellation}
              refreshing={refreshing}
            />
          </div>
        </div>
      </aside>

      {/* Right stacked analytical stage */}
      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:col-span-9">
        <ObservabilityChart
          title={service.primaryChartTitle}
          subtitle="Gateway trailing 10s p95 latency (ms) — null gaps preserved"
          unit="ms"
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.latencyMs}
          kind="area"
          color="#f4f4f5"
          referenceValue={1000}
          referenceLabel="1000 ms label threshold"
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[210px] flex-[1.3] lg:min-h-0"
        />
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 md:grid-cols-2">
          <ObservabilityChart
            title={service.secondaryChartTitle}
            subtitle={`Token bucket limit: ${service.baselineRps} RPS`}
            unit="rps"
            samples={telemetry.gatewaySamples}
            accessor={(s) => s.rps}
            kind="line"
            color="#f4f4f5"
            referenceValue={service.baselineRps}
            referenceLabel={`${service.baselineRps} RPS`}
            loading={telemetry.loading}
            error={telemetry.error}
            emptyMessage={emptyMsg}
            className="min-h-[170px] lg:min-h-0"
          />
          <ObservabilityChart
            title="Verification Error Ratio"
            subtitle="Gateway 5xx / failed ratio (0–1, 0.05 = 5%)"
            unit=""
            samples={telemetry.gatewaySamples}
            accessor={(s) => s.errorRate}
            kind="bar"
            color="#f4f4f5"
            referenceValue={0.05}
            referenceLabel="5%"
            fixedMax={0.35}
            valueFormatter={(v) => v.toFixed(2)}
            loading={telemetry.loading}
            error={telemetry.error}
            emptyMessage={emptyMsg}
            className="min-h-[170px] lg:min-h-0"
          />
        </div>
      </div>
    </div>
  );
}

/**
 * 02 · Core API — Split Dual-Hero Gateway Control Deck
 * Composition: Compact header -> 2 equal hero charts -> horizontal capacity ribbon
 *              -> asymmetric bottom latency chart + live utilization/status card.
 */
function CoreApiLayout({
  service,
  telemetry,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: Omit<ServiceDashboardSectionProps, "isSelected">) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const emptyMsg = telemetry.error
    ? "Backend metrics endpoint returned an error."
    : "No persisted Core API samples recorded yet.";
  const rpsUtil =
    primary?.rps !== null && primary?.rps !== undefined
      ? primary.rps / service.baselineRps
      : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/15 pb-2.5">
        <div>
          <ServiceBadges service={service} telemetry={telemetry} />
          <div className="mt-1 flex flex-wrap items-baseline gap-3">
            <h2 className="text-2xl font-semibold tracking-[-0.03em] text-white">
              {service.displayName}
            </h2>
            <p className="text-xs text-zinc-400">{service.responsibility}</p>
          </div>
        </div>
        <HeaderActions
          onRefresh={onRefresh}
          onBackToConstellation={onBackToConstellation}
          refreshing={refreshing}
        />
      </header>

      {/* Top equal dual hero charts */}
      <div className="grid min-h-0 flex-[1.15] grid-cols-1 gap-2.5 lg:grid-cols-2">
        <ObservabilityChart
          title={service.primaryChartTitle}
          subtitle={`POST /process + GET /items vs ${service.baselineRps} RPS baseline`}
          unit="rps"
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.rps}
          kind="area"
          color="#f4f4f5"
          referenceValue={service.baselineRps}
          referenceLabel={`${service.baselineRps} RPS`}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[190px] lg:min-h-0"
        />
        <ObservabilityChart
          title={service.secondaryChartTitle}
          subtitle="Instantaneous waiting requests (per-service cap 50)"
          unit=""
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.queueDepth}
          kind="bar"
          color="#f4f4f5"
          referenceValue={50}
          referenceLabel="Cap 50"
          fixedMax={55}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[190px] lg:min-h-0"
        />
      </div>

      {/* Central inline operational metric ribbon (no 6-card grid) */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-white/15 bg-[#0a0a0ad9] px-4 py-2">
        <div className="flex flex-wrap items-center gap-6">
          <div>
            <span className="block text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
              RPS Utilization
            </span>
            <span className="text-base font-semibold text-white tabular-nums">
              {rpsUtil !== null ? `${Math.round(rpsUtil * 100)}%` : "—"}
            </span>
          </div>
          <div>
            <span className="block text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
              P95 Latency
            </span>
            <span className="text-base font-semibold text-white tabular-nums">
              {fmtNum(primary?.latencyMs, 0, " ms")}
            </span>
          </div>
          <div>
            <span className="block text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
              Error Ratio
            </span>
            <span className="text-base font-semibold text-white tabular-nums">
              {fmtErr(primary?.errorRate)}
            </span>
          </div>
          <div>
            <span className="block text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
              Samples (10s)
            </span>
            <span className="text-base font-semibold text-white tabular-nums">
              {primary?.sampleCount ?? "—"}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {service.workloadRoutes.map((route) => (
            <span
              key={route}
              className="rounded-md border border-accent/25 bg-zinc-200/10 px-2.5 py-1 font-mono text-[11px] text-zinc-100"
            >
              {route}
            </span>
          ))}
        </div>
      </div>

      {/* Bottom asymmetric split: latency line chart + compact capacity/status deck */}
      <div className="grid min-h-0 flex-[0.95] grid-cols-1 gap-2.5 lg:grid-cols-12">
        <ObservabilityChart
          title="P95 Endpoint Latency"
          subtitle="Trailing 10s gateway response time (ms)"
          unit="ms"
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.latencyMs}
          kind="line"
          color="#f4f4f5"
          referenceValue={1000}
          referenceLabel="1000 ms"
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[160px] lg:col-span-7 lg:min-h-0"
        />
        <div className="flex min-h-0 flex-col justify-between gap-2 rounded-xl border border-white/15 bg-[#0a0a0ad9] p-3 lg:col-span-5">
          <div className="grid grid-cols-2 gap-2">
            <GaugeBar
              label="Simulated CPU"
              valueText={fmtNum(svc?.cpu, 1, "%")}
              ratio={svc?.cpu !== null && svc?.cpu !== undefined ? svc.cpu / 100 : null}
              meta="Service-level indicator"
              color="bg-zinc-200"
            />
            <GaugeBar
              label="Queue Fill"
              valueText={gw?.queueDepth !== null && gw?.queueDepth !== undefined ? `${gw.queueDepth} / 50` : "—"}
              ratio={gw?.queueDepth !== null && gw?.queueDepth !== undefined ? gw.queueDepth / 50 : null}
              meta="Per-service queue cap"
            />
          </div>
          <div className="border-t border-white/15 pt-2">
            <MetadataPairs service={service} telemetry={telemetry} primary={primary} compact={false} />
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * 03 · Query — Panoramic Read-Throughput Observatory
 * Composition: Borderless header with inline KPI counters -> full-width panoramic
 *              RPS timeline -> 3 equal bottom analytical & diagnostic panels.
 */
function QueryLayout({
  service,
  telemetry,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: Omit<ServiceDashboardSectionProps, "isSelected">) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const emptyMsg = telemetry.error
    ? "Backend metrics endpoint returned an error."
    : "No persisted Query samples recorded yet.";
  const latRange = computeSeriesRange(telemetry.gatewaySamples, (s) => s.latencyMs);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-white/15 pb-2.5">
        <div>
          <ServiceBadges service={service} telemetry={telemetry} />
          <h2 className="mt-1 text-2xl font-semibold tracking-[-0.03em] text-white">
            {service.displayName}
          </h2>
          <p className="mt-0.5 text-xs text-zinc-400">{service.responsibility}</p>
        </div>

        {/* Borderless inline editorial counters (distinct from boxed KPI cards) */}
        <div className="flex flex-wrap items-center gap-6">
          <div>
            <span className="block text-[10px] tracking-[0.12em] text-zinc-400 uppercase">
              Throughput
            </span>
            <span className="text-xl font-semibold text-white tabular-nums">
              {fmtNum(primary?.rps, 1)}
              <span className="ml-1 text-[11px] font-normal text-zinc-400">rps</span>
            </span>
          </div>
          <div className="h-7 w-[1px] bg-starlight/10" />
          <div>
            <span className="block text-[10px] tracking-[0.12em] text-zinc-400 uppercase">
              P95 Latency
            </span>
            <span className="text-xl font-semibold text-white tabular-nums">
              {fmtNum(primary?.latencyMs, 0, " ms")}
            </span>
          </div>
          <div className="h-7 w-[1px] bg-starlight/10" />
          <div>
            <span className="block text-[10px] tracking-[0.12em] text-zinc-400 uppercase">
              Error Rate
            </span>
            <span className="text-xl font-semibold text-white tabular-nums">
              {fmtErr(primary?.errorRate)}
            </span>
          </div>
          <HeaderActions
            onRefresh={onRefresh}
            onBackToConstellation={onBackToConstellation}
            refreshing={refreshing}
          />
        </div>
      </header>

      {/* Full-width panoramic read-throughput timeline */}
      <ObservabilityChart
        title={service.primaryChartTitle}
        subtitle={`High-throughput read workload (GET /search · ${service.baselineRps} RPS baseline token bucket)`}
        unit="rps"
        samples={telemetry.gatewaySamples}
        accessor={(s) => s.rps}
        kind="area"
        color="#f4f4f5"
        referenceValue={service.baselineRps}
        referenceLabel={`${service.baselineRps} RPS limit`}
        loading={telemetry.loading}
        error={telemetry.error}
        emptyMessage={emptyMsg}
        className="min-h-[210px] flex-[1.25] lg:min-h-0"
      />

      {/* Equal 3-column bottom analytical deck */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2.5 lg:grid-cols-3">
        <ObservabilityChart
          title={service.secondaryChartTitle}
          subtitle="Trailing 10s p95 latency (ms)"
          unit="ms"
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.latencyMs}
          kind="line"
          color="#f4f4f5"
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[170px] lg:min-h-0"
        />
        <ObservabilityChart
          title={service.tertiaryChartTitle}
          subtitle="Normal-priority queue depth (cap 50)"
          unit=""
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.queueDepth}
          kind="bar"
          color="#f4f4f5"
          referenceValue={50}
          referenceLabel="Cap 50"
          fixedMax={55}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[170px] lg:min-h-0"
        />
        <div className="flex min-h-0 flex-col justify-between rounded-xl border border-white/15 bg-[#0a0a0ad9] p-3.5">
          <div>
            <h3 className="text-[13px] font-semibold text-white">
              Query Window Diagnostics
            </h3>
            <p className="mt-0.5 text-[11px] text-zinc-400">
              Derived solely from fetched backend samples
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-[11px]">
              <div>
                <dt className="text-zinc-400">Min P95 Observed</dt>
                <dd className="font-semibold text-white tabular-nums">
                  {fmtNum(latRange.min, 0, " ms")}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Max P95 Observed</dt>
                <dd className="font-semibold text-white tabular-nums">
                  {fmtNum(latRange.max, 0, " ms")}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Simulated CPU</dt>
                <dd className="font-semibold text-white tabular-nums">
                  {fmtNum(svc?.cpu, 1, "%")}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Samples (10s)</dt>
                <dd className="font-semibold text-white tabular-nums">
                  {primary?.sampleCount ?? "—"}
                </dd>
              </div>
            </dl>
          </div>
          <div className="mt-2.5 border-t border-white/15 pt-2.5 text-[11px]">
            <div className="flex justify-between">
              <span className="text-zinc-400">Freshness</span>
              <span className={freshnessClass(telemetry.freshness)}>
                {freshnessLabel(telemetry.freshness)}
              </span>
            </div>
            <div className="mt-1 flex justify-between">
              <span className="text-zinc-400">Evidence</span>
              <span className="text-zinc-200">{evidenceText(telemetry)}</span>
            </div>
            <div className="mt-1 flex justify-between">
              <span className="text-zinc-400">Route · Port</span>
              <span className="font-mono text-[10.5px] text-white/70">
                GET /search · :8003
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * 04 · Worker — Queue & Backlog Asymmetric Monitor
 * Composition: Two stacked wide horizontal tracks on the left + right vertical
 *              backlog gauge, 2×2 KPIs, and mini CPU chart sidebar.
 */
function WorkerLayout({
  service,
  telemetry,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: Omit<ServiceDashboardSectionProps, "isSelected">) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const emptyMsg = telemetry.error
    ? "Backend metrics endpoint returned an error."
    : "No persisted Worker samples recorded yet.";

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/15 pb-2.5">
        <div>
          <ServiceBadges service={service} telemetry={telemetry} />
          <div className="mt-1 flex flex-wrap items-baseline gap-3">
            <h2 className="text-2xl font-semibold tracking-[-0.03em] text-white">
              {service.displayName}
            </h2>
            <p className="text-xs text-zinc-400">{service.responsibility}</p>
          </div>
        </div>
        <HeaderActions
          onRefresh={onRefresh}
          onBackToConstellation={onBackToConstellation}
          refreshing={refreshing}
        />
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2.5 lg:grid-cols-12">
        {/* Left wide stacked queue & job throughput tracks */}
        <div className="flex min-h-0 flex-col gap-2.5 lg:col-span-8">
          <ObservabilityChart
            title={service.primaryChartTitle}
            subtitle="Background-tier waiting depth (per-service cap 50, global cap 200)"
            unit=""
            samples={telemetry.gatewaySamples}
            accessor={(s) => s.queueDepth}
            kind="bar"
            color="#f4f4f5"
            referenceValue={50}
            referenceLabel="Cap 50"
            fixedMax={55}
            loading={telemetry.loading}
            error={telemetry.error}
            emptyMessage={emptyMsg}
            className="min-h-[190px] flex-1 lg:min-h-0"
          />
          <ObservabilityChart
            title={service.tertiaryChartTitle}
            subtitle={`POST /jobs completed rate vs ${service.baselineRps} RPS baseline`}
            unit="rps"
            samples={telemetry.gatewaySamples}
            accessor={(s) => s.rps}
            kind="line"
            color="#f4f4f5"
            referenceValue={service.baselineRps}
            referenceLabel={`${service.baselineRps} RPS`}
            loading={telemetry.loading}
            error={telemetry.error}
            emptyMessage={emptyMsg}
            className="min-h-[190px] flex-1 lg:min-h-0"
          />
        </div>

        {/* Right vertical backlog summary & mini CPU panel */}
        <aside className="flex min-h-0 flex-col gap-2.5 lg:col-span-4">
          <GaugeBar
            label="Queue Backlog Fill"
            valueText={
              gw?.queueDepth !== null && gw?.queueDepth !== undefined
                ? `${gw.queueDepth} / 50`
                : "—"
            }
            ratio={
              gw?.queueDepth !== null && gw?.queueDepth !== undefined
                ? gw.queueDepth / 50
                : null
            }
            meta="Absorbs load behind critical & normal tiers"
          />

          <div className="grid grid-cols-2 gap-2">
            <div className="rounded-xl border border-white/15 bg-[#0a0a0ad9] p-2.5">
              <p className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                P95 Latency
              </p>
              <p className="mt-0.5 text-base font-semibold text-white tabular-nums xl:text-lg">
                {fmtNum(primary?.latencyMs, 0, " ms")}
              </p>
            </div>
            <div className="rounded-xl border border-white/15 bg-[#0a0a0ad9] p-2.5">
              <p className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                Error Ratio
              </p>
              <p className="mt-0.5 text-base font-semibold text-white tabular-nums xl:text-lg">
                {fmtErr(primary?.errorRate)}
              </p>
            </div>
            <div className="rounded-xl border border-white/15 bg-[#0a0a0ad9] p-2.5">
              <p className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                Simulated CPU
              </p>
              <p className="mt-0.5 text-base font-semibold text-white tabular-nums xl:text-lg">
                {fmtNum(svc?.cpu, 1, "%")}
              </p>
            </div>
            <div className="rounded-xl border border-white/15 bg-[#0a0a0ad9] p-2.5">
              <p className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                Samples (10s)
              </p>
              <p className="mt-0.5 text-base font-semibold text-white tabular-nums xl:text-lg">
                {primary?.sampleCount ?? "—"}
              </p>
            </div>
          </div>

          <ObservabilityChart
            title={service.secondaryChartTitle}
            subtitle="Simulated CPU (0–100%, source=service)"
            unit="%"
            samples={telemetry.serviceSamples}
            accessor={(s) => s.cpu}
            kind="area"
            color="#f4f4f5"
            fixedMax={100}
            loading={telemetry.loading}
            error={telemetry.error}
            emptyMessage={emptyMsg}
            className="min-h-[150px] flex-1 lg:min-h-0"
          />

          <div className="rounded-xl border border-white/15 bg-surface/65 px-3 py-2 text-[11px]">
            <div className="flex justify-between">
              <span className="text-zinc-400">Route · Freshness</span>
              <span className={freshnessClass(telemetry.freshness)}>
                POST /jobs · {freshnessLabel(telemetry.freshness)}
              </span>
            </div>
            <div className="mt-1 flex justify-between">
              <span className="text-zinc-400">Evidence · Endpoint</span>
              <span className="font-mono text-[10px] text-white/70">
                {evidenceText(telemetry)} · :8004
              </span>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}

/**
 * 05 · Heavy Compute — Saturation & Stress Matrix View
 * Composition: Compact header -> Top 2×2 stress gauge matrix + primary CPU trend
 *              -> Bottom 3-panel split (P95 line, Error bar, Operational card).
 */
function HeavyComputeLayout({
  service,
  telemetry,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: Omit<ServiceDashboardSectionProps, "isSelected">) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const emptyMsg = telemetry.error
    ? "Backend metrics endpoint returned an error."
    : "No persisted Heavy Compute samples recorded yet.";

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2.5">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/15 pb-2.5">
        <div>
          <ServiceBadges service={service} telemetry={telemetry} />
          <div className="mt-1 flex flex-wrap items-baseline gap-3">
            <h2 className="text-2xl font-semibold tracking-[-0.03em] text-white">
              {service.displayName}
            </h2>
            <p className="text-xs text-zinc-400">{service.responsibility}</p>
          </div>
        </div>
        <HeaderActions
          onRefresh={onRefresh}
          onBackToConstellation={onBackToConstellation}
          refreshing={refreshing}
        />
      </header>

      {/* Top asymmetric saturation band: 2×2 live stress gauges + wide CPU trend */}
      <div className="grid min-h-0 flex-[1.05] grid-cols-1 gap-2.5 lg:grid-cols-12">
        <div className="grid grid-cols-2 gap-2 lg:col-span-5">
          <GaugeBar
            label="Simulated CPU"
            valueText={fmtNum(svc?.cpu, 1, "%")}
            ratio={svc?.cpu !== null && svc?.cpu !== undefined ? svc.cpu / 100 : null}
            meta="Degraded floor: 90%"
          />
          <GaugeBar
            label="Throughput"
            valueText={fmtNum(primary?.rps, 1, " rps")}
            ratio={
              primary?.rps !== null && primary?.rps !== undefined
                ? primary.rps / service.baselineRps
                : null
            }
            meta={`Baseline: ${service.baselineRps} RPS`}
            color="bg-[#38BDF8]"
          />
          <GaugeBar
            label="Queue Depth"
            valueText={
              gw?.queueDepth !== null && gw?.queueDepth !== undefined
                ? `${gw.queueDepth} / 50`
                : "—"
            }
            ratio={
              gw?.queueDepth !== null && gw?.queueDepth !== undefined
                ? gw.queueDepth / 50
                : null
            }
            meta="Global cap: 200"
            color="bg-zinc-200"
          />
          <GaugeBar
            label="Error Ratio"
            valueText={fmtErr(primary?.errorRate)}
            ratio={
              primary?.errorRate !== null && primary?.errorRate !== undefined
                ? Math.min(1, primary.errorRate / 0.28)
                : null
            }
            meta="Degraded label: ≥5%"
            color="bg-zinc-300"
          />
        </div>

        <ObservabilityChart
          title={service.primaryChartTitle}
          subtitle="Simulated CPU utilization (0–100%, earliest saturation indicator)"
          unit="%"
          samples={telemetry.serviceSamples}
          accessor={(s) => s.cpu}
          kind="area"
          color="#f4f4f5"
          referenceValue={90}
          referenceLabel="Degraded floor 90%"
          fixedMax={100}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[190px] lg:col-span-7 lg:min-h-0"
        />
      </div>

      {/* Bottom 3-panel stress breakdown */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-2.5 lg:grid-cols-12">
        <ObservabilityChart
          title={service.secondaryChartTitle}
          subtitle="Trailing 10s p95 compute latency (ms)"
          unit="ms"
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.latencyMs}
          kind="line"
          color="#f4f4f5"
          referenceValue={1000}
          referenceLabel="1000 ms"
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[170px] lg:col-span-5 lg:min-h-0"
        />
        <ObservabilityChart
          title={service.tertiaryChartTitle}
          subtitle="Gateway error ratio (0–1)"
          unit=""
          samples={telemetry.gatewaySamples}
          accessor={(s) => s.errorRate}
          kind="bar"
          color="#f4f4f5"
          referenceValue={0.05}
          referenceLabel="5%"
          fixedMax={0.35}
          valueFormatter={(v) => v.toFixed(2)}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[170px] lg:col-span-4 lg:min-h-0"
        />
        <div className="flex min-h-0 flex-col justify-between rounded-xl border border-white/15 bg-[#0a0a0ad9] p-3.5 lg:col-span-3">
          <h3 className="text-[13px] font-semibold text-white">Compute Node Context</h3>
          <MetadataPairs service={service} telemetry={telemetry} primary={primary} compact />
        </div>
      </div>
    </div>
  );
}

export function ServiceDashboardSection({
  service,
  telemetry,
  isSelected,
  onBackToConstellation,
  onRefresh,
  refreshing,
}: ServiceDashboardSectionProps) {
  const layoutProps = {
    service,
    telemetry,
    onBackToConstellation,
    onRefresh,
    refreshing,
  };

  return (
    <section
      id={`dashboard-${service.id}`}
      data-service-dashboard={service.id}
      data-layout-variant={service.dashboardVariant}
      aria-label={`${service.displayName} Observability Dashboard`}
      className={`scroll-mt-14 border-t border-white/15 bg-transparent px-5 py-6 sm:px-8 lg:flex lg:h-[100dvh] lg:max-h-[100dvh] lg:min-h-[640px] lg:scroll-mt-0 lg:flex-col lg:overflow-hidden lg:px-7 lg:py-4 ${
        isSelected ? "ring-1 ring-white/30 ring-inset" : ""
      }`}
    >
      {service.dashboardVariant === "identity" && <IdentityLayout {...layoutProps} />}
      {service.dashboardVariant === "core_api" && <CoreApiLayout {...layoutProps} />}
      {service.dashboardVariant === "query" && <QueryLayout {...layoutProps} />}
      {service.dashboardVariant === "worker" && <WorkerLayout {...layoutProps} />}
      {service.dashboardVariant === "heavy_compute" && (
        <HeavyComputeLayout {...layoutProps} />
      )}
    </section>
  );
}
