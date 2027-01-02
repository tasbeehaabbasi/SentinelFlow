import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from "lucide-react";
import type { GatewayOperationalStatus, SystemHealthSnapshot } from "../../types/simulation";

interface SystemHealthMonitorProps {
  snapshot: SystemHealthSnapshot;
  readOnly?: boolean;
}

const STATUS_STYLES: Record<
  GatewayOperationalStatus,
  { Icon: typeof CheckCircle2; text: string; border: string }
> = {
  Online: {
    Icon: CheckCircle2,
    text: "text-white",
    border: "border-white/30",
  },
  Busy: {
    Icon: AlertTriangle,
    text: "text-zinc-200",
    border: "border-zinc-400/50",
  },
  Overloaded: {
    Icon: XCircle,
    text: "text-white",
    border: "border-white/55",
  },
  Unavailable: {
    Icon: HelpCircle,
    text: "text-zinc-400",
    border: "border-white/15",
  },
};

function fmtVal(val: number | null, digits = 1, suffix = ""): string {
  if (val === null || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

export function SystemHealthMonitor({ snapshot, readOnly = false }: SystemHealthMonitorProps) {
  const statusMeta = STATUS_STYLES[snapshot.gatewayStatus];
  const StatusIcon = statusMeta.Icon;

  return (
    <section
      aria-label={readOnly ? "Historical System Health Monitor" : "Real-Time System Health Monitor"}
      className="w-full rounded-[20px] border border-white/12 bg-[#0a0a0ce6] px-5 py-4"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.18em] text-zinc-300 uppercase">
            {readOnly ? "Historical System Health" : "Real-Time System Health"}
        </span>
        <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
          {snapshot.loading
            ? "Connecting to /api/v1/health…"
            : snapshot.error
              ? `Backend unreachable (${snapshot.error})`
              : snapshot.lastUpdatedAt
                ? `Updated ${snapshot.lastUpdatedAt.slice(11, 19)} UTC`
                : "Awaiting active telemetry"}
        </span>
      </div>

      <div className="grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
        <div
          className={`flex flex-col justify-between rounded-xl border bg-black/75 px-3.5 py-2.5 ${statusMeta.border}`}
        >
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
            Gateway Status
          </span>
          <div className="mt-1 flex items-center gap-2">
            <StatusIcon className={`h-4 w-4 shrink-0 ${statusMeta.text}`} aria-hidden="true" />
            <span className={`font-['IBM_Plex_Mono',monospace] text-base font-medium ${statusMeta.text}`}>
              {snapshot.gatewayStatus}
            </span>
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-xl border border-white/12 bg-black/75 px-3.5 py-2.5">
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
            Processing Rate
          </span>
          <p className="mt-1 font-['IBM_Plex_Mono',monospace] text-base font-medium text-white tabular-nums">
            {fmtVal(snapshot.processingRateRps, 1)}
            <span className="ml-1 text-[11px] font-normal text-zinc-400">req/s</span>
          </p>
        </div>

        <div className="flex flex-col justify-between rounded-xl border border-white/12 bg-black/75 px-3.5 py-2.5">
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
            Active Requests
          </span>
          <p className="mt-1 font-['IBM_Plex_Mono',monospace] text-base font-medium text-white tabular-nums">
            {snapshot.activeRequests !== null ? snapshot.activeRequests : "—"}
          </p>
        </div>

        <div className="flex flex-col justify-between rounded-xl border border-white/12 bg-black/75 px-3.5 py-2.5">
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
            Rejected Requests
          </span>
          <p className="mt-1 font-['IBM_Plex_Mono',monospace] text-base font-medium text-white tabular-nums">
            {snapshot.rejectedRequests !== null ? snapshot.rejectedRequests : "—"}
          </p>
        </div>

        <div className="col-span-2 flex flex-col justify-between rounded-xl border border-white/12 bg-black/75 px-3.5 py-2.5 sm:col-span-1">
          <span className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.1em] text-zinc-400 uppercase">
            System Latency
          </span>
          <p className="mt-1 font-['IBM_Plex_Mono',monospace] text-base font-medium text-white tabular-nums">
            {fmtVal(snapshot.systemLatencyMs, 0, " ms")}
          </p>
        </div>
      </div>
    </section>
  );
}
