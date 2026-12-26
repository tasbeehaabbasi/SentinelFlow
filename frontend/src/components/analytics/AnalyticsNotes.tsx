import type { SeriesInsight } from "./analyticsInsights";

export function InsightLine({ insight }: { insight: SeriesInsight }) {
  const tone =
    insight.status === "insight"
      ? "border-white/35 text-zinc-100"
      : insight.status === "insufficient"
        ? "border-white/35 text-zinc-200"
        : "border-white/15 text-zinc-400";
  return (
    <p className={`mt-2 rounded-lg border bg-black/75 px-3 py-2 text-xs leading-relaxed ${tone}`}>
      {insight.text}
    </p>
  );
}

export function ReservedAnalyticsCard({
  title,
  label,
  explanation,
}: {
  title: string;
  label: "Data Not Available" | "Under Development" | "Coming Soon";
  explanation: string;
}) {
  return (
    <article className="flex min-h-[180px] flex-col justify-between rounded-2xl border border-dashed border-white/15 bg-[#0a0a0ad9] p-4">
      <div>
        <span className="text-[10px] font-medium tracking-[0.16em] text-zinc-400 uppercase">{label}</span>
        <h3 className="mt-2 text-base font-semibold text-white">{title}</h3>
        <p className="mt-2 text-xs leading-relaxed text-white/50">{explanation}</p>
      </div>
    </article>
  );
}
