import { motion } from "framer-motion";
import type {
  ConstellationServiceConfig,
  ConstellationServiceData,
  DataFreshnessState,
} from "../../types/constellation";

const FRESHNESS_LABEL: Record<DataFreshnessState, string> = {
  fresh: "Fresh",
  stale: "Stale",
  unavailable: "Unavailable",
};

function formatRps(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "Unavailable";
  return value.toFixed(1);
}

function formatLatency(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "Unavailable";
  return `${value.toFixed(0)} ms`;
}

function formatErrorRate(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "Unavailable";
  return `${(value * 100).toFixed(2)}%`;
}

interface ServicePreviewCardProps {
  service: ConstellationServiceConfig;
  data: ConstellationServiceData;
  onActivate?: (service: ConstellationServiceConfig) => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
  className?: string;
}

/**
 * Compact hover tooltip displaying strictly the four required metrics:
 * RPS, P95 Latency, Error Rate, and Data Freshness.
 */
export function ServicePreviewCard({
  service,
  data,
  onMouseEnter,
  onMouseLeave,
  className = "",
}: ServicePreviewCardProps) {
  const freshnessText = FRESHNESS_LABEL[data.metrics.dataFreshness];

  return (
    <motion.div
      role="dialog"
      aria-label={`${service.name} service preview`}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0, transition: { duration: 0.16, ease: [0.22, 1, 0.36, 1] } }}
      exit={{ opacity: 0, y: 4, transition: { duration: 0.12, ease: [0.22, 1, 0.36, 1] } }}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className={`w-[236px] rounded-xl border border-[#00D6FF]/25 bg-[#040E12]/95 p-3.5 text-left shadow-[0_12px_36px_rgba(0,0,0,0.65)] backdrop-blur-md ${className}`}
    >
      <h3 className="text-sm font-semibold tracking-[-0.015em] text-white">
        {service.displayName}
      </h3>

      <dl className="mt-2.5 grid grid-cols-2 gap-x-4 gap-y-2.5 border-t border-white/10 pt-2.5">
        <div>
          <dt className="text-[10px] tracking-[0.08em] text-white/45 uppercase">RPS</dt>
          <dd className="mt-0.5 text-xs font-medium text-[#00D6FF] tabular-nums">
            {formatRps(data.metrics.rps)}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
            P95 Latency
          </dt>
          <dd className="mt-0.5 text-xs font-medium text-white tabular-nums">
            {formatLatency(data.metrics.p95LatencyMs)}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
            Error Rate
          </dt>
          <dd className="mt-0.5 text-xs font-medium text-white tabular-nums">
            {formatErrorRate(data.metrics.errorRate)}
          </dd>
        </div>
        <div>
          <dt className="text-[10px] tracking-[0.08em] text-white/45 uppercase">
            Data Freshness
          </dt>
          <dd
            className={`mt-0.5 text-xs font-medium ${
              data.metrics.dataFreshness === "fresh"
                ? "text-[#00D6FF]"
                : data.metrics.dataFreshness === "stale"
                  ? "text-amber-300"
                  : "text-white/55"
            }`}
          >
            {freshnessText}
          </dd>
        </div>
      </dl>
    </motion.div>
  );
}
