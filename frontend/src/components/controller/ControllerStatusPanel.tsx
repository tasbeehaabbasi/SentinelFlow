import type { ControllerStatusDto } from "../../types/controller";
import { EyebrowLabel, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatSeconds, formatUtc } from "./controllerFormat";

interface ControllerStatusPanelProps {
  status: ControllerStatusDto | null;
  pendingMessage: string;
}

export function ControllerStatusPanel({ status, pendingMessage }: ControllerStatusPanelProps) {
  const available = Boolean(status?.available);
  return (
    <SurfaceCard accent asMotion={false} aria-label="Controller Status">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/12 pb-3">
        <div>
          <EyebrowLabel accent>Controller status</EyebrowLabel>
          <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-lg font-medium tracking-[-0.02em] text-white">
            Adaptive controller
          </h2>
        </div>
        <span className="rounded-full border border-white/25 bg-white/10 px-2.5 py-1 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.08em] text-white uppercase">
          {status?.operatingMode === "READ_ONLY" ? "Read-only" : available ? "Available" : "Unavailable"}
        </span>
      </div>
      <dl className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
        <Tile label="Runtime availability" value={available ? "Available" : "Unavailable"} />
        <Tile label="Gateway mode" value={status?.operatingMode ?? "Unavailable"} />
        <Tile label="Controller dispatch" value={status?.dispatchState ?? "Unavailable"} />
        <Tile label="Adaptive enforcement" value={status?.enforcementState ?? "Unavailable"} />
        <Tile label="Operating state" value={status?.operatingState ?? "—"} />
        <Tile label="Last evaluation" value={formatUtc(status?.lastEvaluationAt)} />
        <Tile label="Evaluation frequency" value={formatSeconds(status?.evaluationIntervalSeconds)} />
        <Tile label="Controller experiment" value={status?.activeExperimentId ?? "—"} />
      </dl>
      <p className="mt-3 break-words text-xs leading-relaxed text-zinc-400">
        {status?.message ?? pendingMessage}
      </p>
    </SurfaceCard>
  );
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
      <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{label}</dt>
      <dd className="mt-1 break-words text-sm font-semibold text-white">{value}</dd>
    </div>
  );
}
