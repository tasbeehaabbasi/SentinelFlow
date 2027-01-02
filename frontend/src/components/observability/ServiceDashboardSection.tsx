import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import { motion } from "framer-motion";
import type { ConstellationServiceConfig, ConstellationServiceId } from "../../types/constellation";
import type { MetricSample, ServiceTelemetryState } from "../../services/observabilityApi";
import { deriveFreshness, isContinuousSample, newestSample } from "../../services/observabilityApi";
import {
  ActionButton,
  INNER_STAGGER_CONTAINER,
  StatusBadge,
  SurfaceCard,
} from "../ui/InnerPagePrimitives";
import { ObservabilityChart } from "./ObservabilityChart";

interface ServiceDashboardSectionProps {
  service: ConstellationServiceConfig;
  telemetry: ServiceTelemetryState;
  isSelected?: boolean;
  onBackToConstellation?: () => void;
  onRefresh: () => void;
  refreshing: boolean;
  profileVerified?: boolean;
}

const PRIORITY_LABEL = {
  critical: "Critical priority",
  normal: "Normal priority",
  background: "Background priority",
} as const;

const HEALTH_META = {
  healthy: { label: "Healthy", tone: "healthy" as const, Icon: CheckCircle2 },
  degraded: { label: "Degraded", tone: "warning" as const, Icon: AlertTriangle },
  unavailable: { label: "Unavailable", tone: "danger" as const, Icon: XCircle },
  unknown: { label: "Awaiting data", tone: "neutral" as const, Icon: HelpCircle },
} as const;

type ChartMetric = "latency" | "rps" | "cpu" | "queue" | "errors";
const DASHBOARD_CHARTS: Record<ConstellationServiceId, readonly ChartMetric[]> = {
  identity: ["latency", "rps", "cpu", "errors"],
  core_api: ["rps", "queue", "latency", "errors"],
  query: ["rps", "latency", "queue", "errors"],
  worker: ["queue", "cpu", "rps", "errors"],
  heavy_compute: ["cpu", "latency", "errors", "queue"],
};
const CHART_TITLES: Record<ConstellationServiceId, readonly string[]> = {
  identity: ["Verification P95 Latency Over Time", "Throughput (RPS) vs Baseline", "Simulated Service CPU", "Error ratio"],
  core_api: ["Burst Throughput (RPS) vs Baseline", "Gateway Queue Depth", "P95 Latency", "Error ratio"],
  query: ["Read Throughput (RPS) Trajectory", "P95 Query Latency", "Queue Depth Under Load", "Error ratio"],
  worker: ["Background Queue Depth Over Time", "Simulated Worker CPU", "Worker Throughput", "Error ratio"],
  heavy_compute: ["Simulated Compute CPU", "P95 Compute Latency", "Error Rate (Ratio 0–1)", "Gateway Queue Depth"],
};
const CHART_METRICS: Record<ChartMetric, {
  field: keyof Pick<MetricSample, "latencyMs" | "rps" | "cpu" | "queueDepth" | "errorRate">;
  source: "gateway" | "service";
  title: string; subtitle: string; unit: string; kind: "area" | "line" | "bar";
  fixedMax?: number;
}> = {
  latency: { field: "latencyMs", source: "gateway", title: "P95 latency", subtitle: "Trailing 10s gateway p95", unit: "ms", kind: "area" },
  rps: { field: "rps", source: "gateway", title: "Throughput", subtitle: "Trailing 10s gateway throughput", unit: "RPS", kind: "line" },
  cpu: { field: "cpu", source: "service", title: "Simulated service CPU", subtitle: "Service CPU utilization", unit: "%", kind: "line", fixedMax: 100 },
  queue: { field: "queueDepth", source: "gateway", title: "Gateway queue depth", subtitle: "Current gateway queue depth", unit: "", kind: "line" },
  errors: { field: "errorRate", source: "gateway", title: "Error ratio", subtitle: "Gateway failed request ratio (0–1)", unit: "", kind: "bar", fixedMax: 1 },
};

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

function evidenceText(telemetry: ServiceTelemetryState): string {
  if (!telemetry.completeness) return "Unavailable";
  if (telemetry.completeness.evidenceComplete) return "Complete";
  return `Incomplete (${telemetry.completeness.droppedCount} drop / ${telemetry.completeness.rejectedCount} rej)`;
}

// Compact CPU history for dashboards whose four existing charts cover other metrics.
function CpuHistory({ samples }: { samples: MetricSample[] }) {
  const points = samples.map((sample, index) => ({
    x: samples.length > 1 ? 2 + index * 116 / (samples.length - 1) : 60,
    y: sample.cpu !== null && Number.isFinite(sample.cpu) ? 16 - Math.max(0, Math.min(100, sample.cpu)) * 0.14 : null,
  }));
  if (!points.some((point) => point.y !== null)) return null;
  return (
    <svg viewBox="0 0 120 18" role="img" aria-label="Service CPU history chart" className="h-4 w-1/3" preserveAspectRatio="none">
      {points.map((point, index) => {
        if (point.y === null) return null;
        const previous = points[index - 1];
        return previous && previous.y !== null
          ? <line key={index} x1={previous.x} y1={previous.y} x2={point.x} y2={point.y} stroke="#DCEDFF" strokeWidth="1.5" />
          : <circle key={index} cx={point.x} cy={point.y} r="2" fill="#DCEDFF" />;
      })}
    </svg>
  );
}

type CardSurface = "default" | "deep";
// Distinct balanced surface arrangements per service so no two pages look like identical copies.
const SERVICE_SURFACES: Record<
  ConstellationServiceId,
  {
    hero: CardSurface;
    queue: CardSurface;
    metadata: CardSurface;
    metrics: [CardSurface, CardSurface, CardSurface, CardSurface];
    charts: [CardSurface, CardSurface, CardSurface, CardSurface];
  }
> = {
  identity: {
    hero: "default", queue: "deep", metadata: "default",
    metrics: ["default", "deep", "default", "default"],
    charts: ["deep", "default", "default", "deep"],
  },
  core_api: {
    hero: "deep", queue: "default", metadata: "default",
    metrics: ["deep", "default", "default", "deep"],
    charts: ["default", "deep", "default", "default"],
  },
  query: {
    hero: "default", queue: "default", metadata: "deep",
    metrics: ["default", "default", "deep", "default"],
    charts: ["default", "default", "deep", "default"],
  },
  worker: {
    hero: "default", queue: "deep", metadata: "default",
    metrics: ["default", "default", "default", "deep"],
    charts: ["deep", "default", "deep", "default"],
  },
  heavy_compute: {
    hero: "default", queue: "default", metadata: "deep",
    metrics: ["deep", "default", "deep", "default"],
    charts: ["default", "deep", "default", "deep"],
  },
};

export function ServiceDashboardSection({
  service,
  telemetry,
  onRefresh,
  refreshing,
  profileVerified = false,
}: ServiceDashboardSectionProps) {
  const surfaces = SERVICE_SURFACES[service.id];
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = newestSample(gw, svc);
  const latency = primary?.latencyMs;
  const rps = primary?.rps;
  const errorRate = primary?.errorRate;
  const primarySource = primary?.source ?? "unavailable";
  const health = HEALTH_META[telemetry.derivedHealth];

  const gwFresh = deriveFreshness(gw) === "fresh";
  const gwContaminatedByPastExperiment =
    Boolean(gw && gw.experimentId !== null && isContinuousSample(svc) && !gwFresh);
  const queueDepth = gw && gwFresh && !gwContaminatedByPastExperiment ? (gw.queueDepth ?? null) : null;

  return (
    <section
      id={`dashboard-${service.id}`}
      data-service-dashboard={service.id}
      data-layout-variant={service.dashboardVariant}
      aria-label={`${service.displayName} Observability Dashboard`}
      className="service-dashboard mt-6"
    >
      <motion.div
        variants={INNER_STAGGER_CONTAINER}
        initial="hidden"
        animate="visible"
        className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-4"
      >
        {/* Wide Hero Service Card */}
        <SurfaceCard surface={surfaces.hero} className="service-hero md:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2 pr-8">
            <StatusBadge tone={health.tone} label={health.label} />
            <ActionButton type="button" onClick={onRefresh} disabled={refreshing}>
              {refreshing ? "Refreshing…" : "Refresh"}
            </ActionButton>
          </div>
          <h2 className="mt-4 font-['Space_Grotesk',sans-serif] text-2xl font-medium tracking-[-0.02em] text-white sm:text-3xl">
            {service.displayName}
          </h2>
          <p className="mt-1 text-sm text-zinc-400">
            {PRIORITY_LABEL[service.priority]} · {service.responsibility}
          </p>
          <div className="mt-6 flex flex-wrap gap-10 border-t border-white/10 pt-4">
            <div>
              <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-zinc-400 uppercase">
                {profileVerified ? "Configured limit" : "Reference baseline"}
              </span>
              <p className="mt-1 font-['Space_Grotesk',sans-serif] text-3xl font-medium text-white tabular-nums">
                {service.baselineRps} RPS
              </p>
            </div>
            <div>
              <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.16em] text-zinc-400 uppercase">
                Last observed
              </span>
              <p className="mt-1 font-['Space_Grotesk',sans-serif] text-2xl font-medium text-zinc-200 tabular-nums">
                {fmtUtc(primary?.observedAt)}
              </p>
            </div>
          </div>
        </SurfaceCard>

        {/* Queue Fill Gauge Card */}
        <SurfaceCard surface={surfaces.queue} className="service-queue flex flex-col items-center justify-between text-center">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Queue depth
          </span>
          <div className="relative my-3 flex h-28 w-28 items-center justify-center">
            <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90" aria-hidden="true">
              <circle
                cx="60"
                cy="60"
                r="50"
                fill="none"
                stroke="rgba(255,255,255,0.1)"
                strokeWidth="8"
              />
            </svg>
            <span className="absolute font-['Space_Grotesk',sans-serif] text-2xl font-medium text-white tabular-nums">
              {queueDepth !== null ? queueDepth : "—"}
            </span>
          </div>
          <p className="text-xs text-zinc-400">
            {queueDepth !== null ? "Current gateway queue" : "Live gateway inactive"}
          </p>
        </SurfaceCard>

        {/* Metadata & Freshness Card */}
        <SurfaceCard surface={surfaces.metadata} className="service-metadata flex flex-col justify-between">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Telemetry metadata
          </span>
          <dl className="mt-3 space-y-2.5 text-xs">
            <div>
              <dt className="text-zinc-400">Data freshness</dt>
              <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-white">
                {telemetry.loading ? "Loading…" : telemetry.error ? "Unavailable" :
                  isContinuousSample(primary) ? (primary?.metadata?.unavailable_reason ? "Unavailable" :
                    telemetry.freshness === "fresh" ? "Continuous · fresh" : "Continuous · stale") :
                    telemetry.freshness === "unavailable" ? "Unavailable" : `Recorded · ${freshnessLabel(telemetry.freshness)}`}
              </dd>
            </div>
            <div>
              <dt className="text-zinc-400">Observed samples</dt>
              <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-zinc-200 tabular-nums">
                {`${telemetry.serviceSamples.length} service · ${telemetry.gatewaySamples.length} gateway`}
              </dd>
            </div>
            <div>
              <dt className="text-zinc-400">Gateway evidence</dt>
              <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-zinc-200">
                {evidenceText(telemetry)}
              </dd>
            </div>
            <div>
              <dt className="text-zinc-400">Workload routes</dt>
              <dd className="mt-0.5 min-w-0 break-words font-['IBM_Plex_Mono',monospace] text-zinc-300">
                {service.workloadRoutes.join(" · ")}
              </dd>
            </div>
          </dl>
        </SurfaceCard>

        {/* 4 Metric Tiles */}
        <SurfaceCard surface={surfaces.metrics[0]} className="service-metric">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Simulated CPU
          </span>
          <div className="flex items-center justify-between gap-2">
            <p className="service-metric-value mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
              {fmtNum(svc?.cpu, 1, "%")}
            </p>
            {(service.id === "core_api" || service.id === "query") && <CpuHistory samples={telemetry.serviceSamples} />}
          </div>
          <p className="mt-1 text-xs text-zinc-400">Simulated utilization (0–100%)</p>
        </SurfaceCard>

        <SurfaceCard surface={surfaces.metrics[1]} className="service-metric">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            P95 latency
          </span>
          <p className="service-metric-value mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtNum(latency, 0, " ms")}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Trailing 10s {latency != null ? primarySource : "unavailable"} p95</p>
        </SurfaceCard>

        <SurfaceCard surface={surfaces.metrics[2]} className="service-metric">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Throughput
          </span>
          <p className="service-metric-value mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtNum(rps, 1)}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Requests per second · {rps != null ? primarySource : "unavailable"}</p>
        </SurfaceCard>

        <SurfaceCard surface={surfaces.metrics[3]} className="service-metric">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Error rate
          </span>
          <p className="service-metric-value mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtErr(errorRate)}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Share of requests · {errorRate != null ? primarySource : "unavailable"}</p>
        </SurfaceCard>

        {/* Each service retains its own chart order. Sources follow the metric contract. */}
        {DASHBOARD_CHARTS[service.id].map((key, index) => {
          const chart = CHART_METRICS[key];
          const hasValidGateway = telemetry.gatewaySamples.some((sample) => {
            const val = sample[chart.field];
            return val !== null && Number.isFinite(val);
          });
          const hasValidService = telemetry.serviceSamples.some((sample) => {
            const val = sample[chart.field];
            return val !== null && Number.isFinite(val);
          });
          const shouldFallbackToService =
            chart.source === "gateway" &&
            key !== "queue" &&
            !hasValidGateway &&
            (hasValidService || (isContinuousSample(primary) && primary?.source === "service"));
          const source = shouldFallbackToService ? "service" : chart.source;
          const chartSamples = source === "gateway" ? telemetry.gatewaySamples : telemetry.serviceSamples;
          const truncated = source === "gateway" ? telemetry.gatewayHistoryTruncated : telemetry.serviceHistoryTruncated;
          const coverage = truncated && chartSamples.length > 0
            ? ` · History truncated (${fmtUtc(chartSamples[0].observedAt)} → ${fmtUtc(chartSamples[chartSamples.length - 1].observedAt)})`
            : truncated
              ? " · History may be truncated"
              : "";
          return (
            <ObservabilityChart
              key={key}
              title={CHART_TITLES[service.id][index] ?? chart.title}
              subtitle={`${source === chart.source ? chart.subtitle : "Trailing 10s service measurements"}${coverage}`}
              unit={chart.unit}
              samples={chartSamples}
              accessor={(sample: MetricSample) => sample[chart.field]}
              kind={chart.kind}
              linePattern={index === 1 ? "dashed" : index === 2 ? "dotted" : "solid"}
              legendLabel={`${source === "gateway" ? "Gateway" : "Service"} · ${chart.title}`}
              referenceValue={key === "rps" ? service.baselineRps : undefined}
              referenceLabel={key === "rps" ? `Reference ${service.baselineRps} RPS` : undefined}
              fixedMax={chart.fixedMax}
              valueFormatter={key === "errors" ? (v) => v.toFixed(2) : undefined}
              loading={telemetry.loading}
              error={source === "gateway" ? telemetry.gatewayHistoryError : telemetry.serviceHistoryError}
              className={`service-chart md:col-span-2 ${
                surfaces.charts[index] === "deep"
                  ? "bg-[rgba(8,9,11,0.88)]"
                  : "bg-[rgba(37,40,43,0.76)]"
              }`}
            />
          );
        })}
      </motion.div>
    </section>
  );
}
