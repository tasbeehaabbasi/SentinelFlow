import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import { motion } from "framer-motion";
import type { ConstellationServiceConfig } from "../../types/constellation";
import type { MetricSample, ServiceTelemetryState } from "../../services/observabilityApi";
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

export function ServiceDashboardSection({
  service,
  telemetry,
  onRefresh,
  refreshing,
}: ServiceDashboardSectionProps) {
  const gw = telemetry.latestGateway;
  const svc = telemetry.latestService;
  const primary = gw ?? svc;
  const health = HEALTH_META[telemetry.derivedHealth];

  const queueDepth = gw?.queueDepth ?? null;
  const queueCap = 50;
  const queuePct =
    queueDepth !== null && Number.isFinite(queueDepth)
      ? Math.max(0, Math.min(100, (queueDepth / queueCap) * 100))
      : null;

  const emptyMsg = telemetry.error
    ? "Metrics service returned an error."
    : "No persisted samples recorded yet.";

  return (
    <section
      id={`dashboard-${service.id}`}
      data-service-dashboard={service.id}
      data-layout-variant={service.dashboardVariant}
      aria-label={`${service.displayName} Observability Dashboard`}
      className="mt-6"
    >
      <motion.div
        variants={INNER_STAGGER_CONTAINER}
        initial="hidden"
        animate="visible"
        className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-4"
      >
        {/* Wide Hero Service Card */}
        <SurfaceCard className="md:col-span-2">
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
                Baseline limit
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
        <SurfaceCard className="flex flex-col items-center justify-between text-center">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Queue fill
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
              {queuePct !== null && (
                <circle
                  cx="60"
                  cy="60"
                  r="50"
                  fill="none"
                  stroke="#f4f4f5"
                  strokeWidth="8"
                  strokeLinecap="round"
                  strokeDasharray={`${(queuePct / 100) * 314.16} 314.16`}
                  className="transition-[stroke-dasharray] duration-700 ease-out motion-reduce:transition-none"
                />
              )}
            </svg>
            <span className="absolute font-['Space_Grotesk',sans-serif] text-2xl font-medium text-white tabular-nums">
              {queueDepth !== null ? queueDepth : "—"}
            </span>
          </div>
          <p className="text-xs text-zinc-400">Cap {queueCap} per service</p>
        </SurfaceCard>

        {/* Metadata & Freshness Card */}
        <SurfaceCard className="flex flex-col justify-between">
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Telemetry metadata
          </span>
          <dl className="mt-3 space-y-2.5 text-xs">
            <div>
              <dt className="text-zinc-400">Data freshness</dt>
              <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-white">
                {freshnessLabel(telemetry.freshness)}
              </dd>
            </div>
            <div>
              <dt className="text-zinc-400">Evidence</dt>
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
        <SurfaceCard>
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            CPU
          </span>
          <p className="mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtNum(svc?.cpu, 1, "%")}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Service utilization</p>
        </SurfaceCard>

        <SurfaceCard>
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            P95 latency
          </span>
          <p className="mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtNum(gw?.latencyMs, 0, " ms")}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Trailing 10s gateway p95</p>
        </SurfaceCard>

        <SurfaceCard>
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Throughput
          </span>
          <p className="mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtNum(gw?.rps, 1)}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Requests per second</p>
        </SurfaceCard>

        <SurfaceCard>
          <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
            Error rate
          </span>
          <p className="mt-3 font-['Space_Grotesk',sans-serif] text-4xl font-medium text-white tabular-nums">
            {fmtErr(gw?.errorRate)}
          </p>
          <p className="mt-1 text-xs text-zinc-400">Share of requests</p>
        </SurfaceCard>

        {/* Wide Charts */}
        <ObservabilityChart
          title={service.primaryChartTitle}
          subtitle="Trailing 10s p95 latency (ms)"
          unit="ms"
          samples={telemetry.gatewaySamples}
          accessor={(s: MetricSample) => s.latencyMs}
          kind="area"
          linePattern="solid"
          legendLabel="Gateway p95 latency"
          referenceValue={1000}
          referenceLabel="1000 ms"
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[240px] md:col-span-2"
        />

        <ObservabilityChart
          title={service.secondaryChartTitle}
          subtitle="Trailing 10s throughput (RPS)"
          unit="RPS"
          samples={telemetry.gatewaySamples}
          accessor={(s: MetricSample) => s.rps}
          kind="line"
          linePattern="dashed"
          legendLabel="Gateway RPS"
          referenceValue={service.baselineRps}
          referenceLabel={`Baseline ${service.baselineRps} RPS`}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[240px] md:col-span-2"
        />

        <ObservabilityChart
          title={service.tertiaryChartTitle}
          subtitle="Service CPU utilization (%)"
          unit="%"
          samples={telemetry.serviceSamples}
          accessor={(s: MetricSample) => s.cpu}
          kind="line"
          linePattern="dotted"
          legendLabel="Service CPU (%)"
          fixedMax={100}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[220px] md:col-span-2"
        />

        <ObservabilityChart
          title="Error ratio"
          subtitle="Gateway failed request ratio (0–1)"
          unit=""
          samples={telemetry.gatewaySamples}
          accessor={(s: MetricSample) => s.errorRate}
          kind="bar"
          legendLabel="Error ratio"
          referenceValue={0.05}
          referenceLabel="0.05"
          fixedMax={0.35}
          valueFormatter={(v) => v.toFixed(2)}
          loading={telemetry.loading}
          error={telemetry.error}
          emptyMessage={emptyMsg}
          className="min-h-[220px] md:col-span-2"
        />
      </motion.div>
    </section>
  );
}
