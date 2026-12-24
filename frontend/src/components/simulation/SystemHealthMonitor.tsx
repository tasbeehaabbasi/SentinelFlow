import type { GatewayOperationalStatus, SystemHealthSnapshot } from "../../types/simulation";

interface SystemHealthMonitorProps {
  snapshot: SystemHealthSnapshot;
}

const STATUS_STYLES: Record<
  GatewayOperationalStatus,
  { dot: string; text: string; border: string }
> = {
  Online: {
    dot: "bg-[#00D6FF]",
    text: "text-[#00D6FF]",
    border: "border-[#00D6FF]/30",
  },
  Busy: {
    dot: "bg-amber-400",
    text: "text-amber-300",
    border: "border-amber-400/30",
  },
  Overloaded: {
    dot: "bg-rose-400",
    text: "text-rose-300",
    border: "border-rose-400/35",
  },
  Unavailable: {
    dot: "bg-white/35",
    text: "text-white/55",
    border: "border-white/10",
  },
};

function fmtVal(val: number | null, digits = 1, suffix = ""): string {
  if (val === null || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

export function SystemHealthMonitor({ snapshot }: SystemHealthMonitorProps) {
  const statusMeta = STATUS_STYLES[snapshot.gatewayStatus];

  return (
    <section
      aria-label="Real-Time System Health Monitor"
      className="w-full rounded-2xl border border-white/10 bg-[#0A171E]/85 px-4 py-3"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-[10px] font-medium tracking-[0.18em] text-[#00D6FF] uppercase">
          Real-Time System Health
        </span>
        <span className="text-[11px] text-white/45">
          {snapshot.loading
            ? "Connecting to /api/v1/health…"
            : snapshot.error
              ? `Backend unreachable (${snapshot.error})`
              : snapshot.lastUpdatedAt
                ? `Updated ${snapshot.lastUpdatedAt.slice(11, 19)} UTC`
                : "Awaiting active telemetry"}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
        {/* 1. Gateway Status */}
        <div
          className={`flex flex-col justify-between rounded-xl border bg-[#071318]/80 px-3.5 py-2.5 ${statusMeta.border}`}
        >
          <span className="text-[10px] tracking-[0.1em] text-white/45 uppercase">
            Gateway Status
          </span>
          <div className="mt-1 flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${statusMeta.dot}`} />
            <span className={`text-base font-semibold tracking-[-0.01em] ${statusMeta.text}`}>
              {snapshot.gatewayStatus}
            </span>
          </div>
        </div>

        {/* 2. Current Processing Rate */}
        <div className="flex flex-col justify-between rounded-xl border border-white/10 bg-[#071318]/80 px-3.5 py-2.5">
          <span className="text-[10px] tracking-[0.1em] text-white/45 uppercase">
            Processing Rate
          </span>
          <p className="mt-1 text-base font-semibold tracking-[-0.02em] text-white tabular-nums">
            {fmtVal(snapshot.processingRateRps, 1)}
            <span className="ml-1 text-[11px] font-normal text-white/45">req/s</span>
          </p>
        </div>

        {/* 3. Active Requests (Gateway queue depth) */}
        <div className="flex flex-col justify-between rounded-xl border border-white/10 bg-[#071318]/80 px-3.5 py-2.5">
          <span className="text-[10px] tracking-[0.1em] text-white/45 uppercase">
            Active Requests
          </span>
          <p className="mt-1 text-base font-semibold tracking-[-0.02em] text-white tabular-nums">
            {snapshot.activeRequests !== null ? snapshot.activeRequests : "—"}
          </p>
        </div>

        {/* 4. Rejected Requests */}
        <div className="flex flex-col justify-between rounded-xl border border-white/10 bg-[#071318]/80 px-3.5 py-2.5">
          <span className="text-[10px] tracking-[0.1em] text-white/45 uppercase">
            Rejected Requests
          </span>
          <p className="mt-1 text-base font-semibold tracking-[-0.02em] text-white tabular-nums">
            {snapshot.rejectedRequests !== null ? snapshot.rejectedRequests : "—"}
          </p>
        </div>

        {/* 5. Current System Latency */}
        <div className="col-span-2 flex flex-col justify-between rounded-xl border border-white/10 bg-[#071318]/80 px-3.5 py-2.5 sm:col-span-1">
          <span className="text-[10px] tracking-[0.1em] text-white/45 uppercase">
            System Latency
          </span>
          <p className="mt-1 text-base font-semibold tracking-[-0.02em] text-[#00D6FF] tabular-nums">
            {fmtVal(snapshot.systemLatencyMs, 0, " ms")}
          </p>
        </div>
      </div>
    </section>
  );
}
