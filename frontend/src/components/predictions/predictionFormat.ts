import type { PredictionRiskLabel, PredictionResultDto } from "../../types/predictions";

/** Prototype labeling horizon from the approved ML contract. Not a live measurement. */
export const PREDICTION_HORIZON_LABEL = "5 seconds";

export const RISK_PRESENTATION: Record<
  PredictionRiskLabel,
  { title: string; badge: string; accent: string; bar: string }
> = {
  low: {
    title: "Low",
    badge: "border-white/25 bg-[#0a0a0ad9] text-zinc-200",
    accent: "text-zinc-200",
    bar: "#d4d4d8",
  },
  watch: {
    title: "Watch",
    badge: "border-white/35 bg-[#0a0a0ad9] text-white",
    accent: "text-white",
    bar: "#e4e4e7",
  },
  elevated: {
    title: "Elevated",
    badge: "border-white/55 bg-white/10 text-white",
    accent: "text-white",
    bar: "#f4f4f5",
  },
  critical: {
    title: "Critical",
    badge: "border-white bg-white text-black",
    accent: "text-white",
    bar: "#ffffff",
  },
};

const KNOWN_LABELS = new Set<PredictionRiskLabel>(["low", "watch", "elevated", "critical"]);

export function isKnownRiskLabel(value: string | null | undefined): value is PredictionRiskLabel {
  return value !== null && value !== undefined && KNOWN_LABELS.has(value as PredictionRiskLabel);
}

/** Band a real probability into the controller thresholds. Never call this for a missing score. */
export function riskLabelForScore(score: number): PredictionRiskLabel {
  if (score >= 0.7) return "critical";
  if (score >= 0.45) return "elevated";
  if (score >= 0.3) return "watch";
  return "low";
}

export function hasAvailableScore(
  prediction: PredictionResultDto | null | undefined,
): prediction is PredictionResultDto & { riskScore: number } {
  return (
    prediction != null &&
    prediction.status === "available" &&
    prediction.riskScore !== null &&
    Number.isFinite(prediction.riskScore)
  );
}

export function presentationFor(
  prediction: PredictionResultDto | null | undefined,
): (typeof RISK_PRESENTATION)[PredictionRiskLabel] | null {
  if (!hasAvailableScore(prediction)) return null;
  const label = isKnownRiskLabel(prediction.riskLabel)
    ? prediction.riskLabel
    : riskLabelForScore(prediction.riskScore);
  return RISK_PRESENTATION[label];
}

export function classificationText(prediction: PredictionResultDto | null | undefined): string {
  if (!hasAvailableScore(prediction)) return "Pending";
  if (prediction.riskLabel && prediction.riskLabel.trim()) {
    return isKnownRiskLabel(prediction.riskLabel)
      ? RISK_PRESENTATION[prediction.riskLabel].title
      : prediction.riskLabel;
  }
  return RISK_PRESENTATION[riskLabelForScore(prediction.riskScore)].title;
}

/** Missing scores stay an em dash. A real 0 is shown as 0.0%. */
export function formatRiskPercent(score: number | null | undefined): string {
  if (score === null || score === undefined || !Number.isFinite(score)) return "—";
  return `${(score * 100).toFixed(1)}%`;
}

export function formatRiskDelta(delta: number | null): string {
  if (delta === null || !Number.isFinite(delta)) return "—";
  const pct = delta * 100;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(1)}%`;
}

export function formatUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 19)} UTC`;
}

export function formatUtcTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(11, 19)} UTC`;
}

export function formatMeasured(value: number | null | undefined, digits: number, suffix = ""): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const rendered = Number.isInteger(value) && digits === 0 ? String(value) : value.toFixed(digits);
  return suffix ? `${rendered} ${suffix}` : rendered;
}
