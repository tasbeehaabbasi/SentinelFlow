import type { PredictionEngineStatusDto } from "../../types/predictions";
import { EyebrowLabel, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatUtc } from "./predictionFormat";

interface PredictionEngineStatusPanelProps {
  status: PredictionEngineStatusDto;
}

const LOADING_LABEL: Record<PredictionEngineStatusDto["loadingStatus"], string> = {
  loaded: "Loaded",
  unconfigured: "Unconfigured",
  failed: "Failed to load",
  pending_api: "Pending",
};

const REQUEST_LABEL: Record<PredictionEngineStatusDto["requestStatus"], string> = {
  ready: "Ready",
  pending_api: "Pending",
  error: "Error",
};

export function PredictionEngineStatusPanel({ status }: PredictionEngineStatusPanelProps) {
  const rows = [
    { label: "Model availability", value: status.available ? "Available" : "Unavailable" },
    { label: "Model version", value: status.modelVersion ?? "—", mono: true },
    { label: "Loading status", value: LOADING_LABEL[status.loadingStatus] },
    { label: "Last successful prediction", value: formatUtc(status.lastSuccessfulPredictionAt) },
    { label: "Request status", value: REQUEST_LABEL[status.requestStatus] },
  ];

  return (
    <SurfaceCard asMotion={false} aria-label="Prediction Engine and Model Status" className="flex h-full flex-col justify-between">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/12 pb-3">
          <div>
            <EyebrowLabel>Prediction Engine &amp; Model Status</EyebrowLabel>
            <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-lg font-medium tracking-[-0.02em] text-white">
              Model runtime
            </h2>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/25 bg-white/10 px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium text-white uppercase">
            <span className="h-1.5 w-1.5 rounded-full bg-white" />
            {status.available ? "Model ready" : "Model unavailable"}
          </span>
        </div>

        <dl className="mt-3 divide-y divide-white/10">
          {rows.map((row) => (
            <div key={row.label} className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5">
              <dt className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
                {row.label}
              </dt>
              <dd
                className={`min-w-0 break-words text-right text-sm font-semibold text-white ${
                  row.mono ? "font-['IBM_Plex_Mono',monospace] text-xs" : ""
                }`}
              >
                {row.value}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      {status.error && (
        <div className="mt-3 rounded-xl border border-white/12 bg-black/60 px-3.5 py-2.5">
          <p className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
            Status detail
          </p>
          <p className="mt-1 break-words text-xs leading-relaxed text-zinc-200">{status.error}</p>
        </div>
      )}
    </SurfaceCard>
  );
}
