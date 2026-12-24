import type { SeriesInsight } from "./analyticsInsights";

export function InsightLine({ insight }: { insight: SeriesInsight }) {
  const tone =
    insight.status === "insight"
      ? "border-[#00D6FF]/25 text-[#d7f6ff]"
      : insight.status === "insufficient"
        ? "border-amber-400/25 text-amber-100"
        : "border-white/10 text-white/55";
  return (
    <p className={`mt-2 rounded-lg border bg-[#071318]/70 px-3 py-2 text-xs leading-relaxed ${tone}`}>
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
    <article className="flex min-h-[180px] flex-col justify-between rounded-2xl border border-dashed border-white/15 bg-[#0A171E]/70 p-4">
      <div>
        <span className="text-[10px] font-medium tracking-[0.16em] text-white/40 uppercase">{label}</span>
        <h3 className="mt-2 text-base font-semibold text-white">{title}</h3>
        <p className="mt-2 text-xs leading-relaxed text-white/50">{explanation}</p>
      </div>
    </article>
  );
}
