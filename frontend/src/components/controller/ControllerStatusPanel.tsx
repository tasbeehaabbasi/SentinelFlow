import type { ControllerStatusDto } from "../../types/controller";
import { formatSeconds, formatUtc } from "./controllerFormat";

interface ControllerStatusPanelProps {
  status: ControllerStatusDto | null;
  pendingMessage: string;
}

export function ControllerStatusPanel({ status, pendingMessage }: ControllerStatusPanelProps) {
  const available = Boolean(status?.available);
  return (
    <section aria-label="Controller Status" className="rounded-2xl border border-white/10 bg-[#0A171E]/85 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-violet-300 uppercase">
            Controller status
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">Adaptive controller</h2>
        </div>
        <span className="rounded-full border border-violet-400/35 bg-violet-500/10 px-2.5 py-1 text-[10px] font-medium tracking-[0.08em] text-violet-200 uppercase">
          {available ? "Available" : "Awaiting controller integration"}
        </span>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-5">
        <Tile label="Availability" value={available ? "Available" : "Pending"} />
        <Tile label="Operating state" value={status?.operatingState ?? "—"} />
        <Tile label="Last evaluation" value={formatUtc(status?.lastEvaluationAt)} />
        <Tile label="Evaluation frequency" value={formatSeconds(status?.evaluationIntervalSeconds)} />
        <Tile label="Controller experiment" value={status?.activeExperimentId ?? "—"} />
      </dl>
      <p className="mt-3 text-xs text-white/50">{status?.message ?? pendingMessage}</p>
    </section>
  );
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-white/10 bg-[#071318]/80 px-3 py-2.5">
      <dt className="text-[10px] tracking-[0.08em] text-white/40 uppercase">{label}</dt>
      <dd className="mt-1 truncate text-sm font-semibold text-white" title={value}>
        {value}
      </dd>
    </div>
  );
}
