import type { PredictionEngineStatusDto } from "../../types/predictions";
import { formatUtc } from "./predictionFormat";

interface PredictionEngineStatusPanelProps {
  status: PredictionEngineStatusDto;
}

const LOADING_LABEL: Record<PredictionEngineStatusDto["loadingStatus"], string> = {
  loaded: "Loaded",
  unconfigured: "Unconfigured",
  failed: "Failed to load",
  pending_api: "Pending API",
};

const REQUEST_LABEL: Record<PredictionEngineStatusDto["requestStatus"], string> = {
  ready: "Ready",
  pending_api: "Pending API",
  error: "Error",
};

export function PredictionEngineStatusPanel({ status }: PredictionEngineStatusPanelProps) {
  return (
    <section
      aria-label="Prediction Engine and Model Status"
      className="rounded-2xl border border-white/15 bg-[#0a0a0ad9] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/15 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-white uppercase">
            Prediction Engine &amp; Model Status
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">
            Model runtime
          </h2>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-medium uppercase ${
            status.available
              ? "border-white/35 bg-white/35 text-white"
              : "border-white/35 bg-white/35 text-white"
          }`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              status.available ? "bg-white" : "bg-white"
            }`}
          />
          {status.available ? "Model ready" : "Model unavailable"}
        </span>
      </div>

      <dl className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Tile label="Model availability" value={status.available ? "Available" : "Unavailable"} />
        <Tile label="Model version" value={status.modelVersion ?? "—"} mono />
        <Tile label="Loading status" value={LOADING_LABEL[status.loadingStatus]} />
        <Tile label="Last successful prediction" value={formatUtc(status.lastSuccessfulPredictionAt)} />
        <Tile label="Request status" value={REQUEST_LABEL[status.requestStatus]} />
        <Tile label="Error information" value={status.error ?? "None"} />
      </dl>
    </section>
  );
}

function Tile({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-xl border border-white/15 bg-black/75 p-3">
      <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{label}</dt>
      <dd
        className={`mt-1 text-sm font-semibold text-white ${mono ? "truncate font-mono text-xs" : ""}`}
        title={value}
      >
        {value}
      </dd>
    </div>
  );
}
