import { AlertTriangle, Eye, HelpCircle, OctagonAlert, ShieldCheck } from "lucide-react";
import { CONSTELLATION_SERVICES } from "../../types/constellation";
import type { PredictionResultDto } from "../../types/predictions";
import {
  PREDICTION_HORIZON_LABEL,
  classificationText,
  formatRiskPercent,
  formatUtc,
  hasAvailableScore,
  presentationFor,
} from "./predictionFormat";

interface LatestRiskEstimateCardProps {
  prediction: PredictionResultDto | null;
  apiAvailable: boolean;
  availabilityReason: string;
}

function RiskGauge({ score, color }: { score: number | null; color: string }) {
  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  const hasScore = score !== null && Number.isFinite(score);
  const clamped = hasScore ? Math.min(1, Math.max(0, score)) : 0;
  const dash = hasScore ? circumference * clamped : 0;

  return (
    <svg viewBox="0 0 140 140" className="h-[148px] w-[148px]" aria-hidden="true">
      <circle cx="70" cy="70" r="62" fill="none" stroke="rgba(244, 244, 245,0.22)" strokeWidth="1" />
      <circle
        cx="70"
        cy="70"
        r={radius}
        fill="none"
        stroke="rgba(244, 244, 245,0.08)"
        strokeWidth="8"
      />
      {hasScore && (
        <circle
          cx="70"
          cy="70"
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth="8"
          strokeLinecap="round"
          strokeDasharray={`${dash} ${circumference - dash}`}
          transform="rotate(-90 70 70)"
          className="transition-[stroke-dasharray] duration-700 ease-out motion-reduce:transition-none"
        />
      )}
      {!hasScore && (
        <circle
          cx="70"
          cy="70"
          r={radius}
          fill="none"
          stroke="rgba(244, 244, 245,0.45)"
          strokeWidth="8"
          strokeLinecap="round"
          strokeDasharray="2 10"
          transform="rotate(-90 70 70)"
        />
      )}
    </svg>
  );
}

export function LatestRiskEstimateCard({
  prediction,
  apiAvailable,
  availabilityReason,
}: LatestRiskEstimateCardProps) {
  const scored = hasAvailableScore(prediction);
  const tone = presentationFor(prediction);
  const labelTitle = tone
    ? classificationText(prediction)
    : apiAvailable
      ? (prediction?.status ?? "Unavailable")
      : "Unavailable";
  const RiskIcon = !scored
    ? HelpCircle
    : labelTitle === "Critical"
      ? OctagonAlert
      : labelTitle === "Elevated"
        ? AlertTriangle
        : labelTitle === "Watch"
          ? Eye
          : ShieldCheck;
  const matchedService = prediction
    ? CONSTELLATION_SERVICES.find(
        (service) =>
          service.backendServiceId === prediction.serviceId || service.id === prediction.serviceKey,
      )
    : undefined;

  return (
    <section
      aria-label="Latest Risk Estimate"
      className="relative overflow-hidden rounded-2xl border border-white/25 bg-[#0a0a0ad9] p-6 sm:p-7"
    >
      <div className="relative flex flex-col gap-6 xl:flex-row xl:items-center xl:justify-between">
        <div className="flex items-center gap-5 sm:gap-7">
          <div className="relative shrink-0">
            <RiskGauge score={scored ? prediction.riskScore : null} color={tone?.bar ?? "#71717a"} />
            <div className="absolute inset-0 flex flex-col items-center justify-center">
              <span
                data-testid="latest-risk-probability"
                className={`text-3xl font-semibold tracking-[-0.04em] tabular-nums ${
                  tone ? tone.accent : "text-zinc-400"
                }`}
              >
                {scored ? formatRiskPercent(prediction.riskScore) : "—"}
              </span>
              <span className="mt-0.5 text-[10px] tracking-[0.14em] text-zinc-400 uppercase">
                Probability
              </span>
            </div>
          </div>

          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[10px] font-medium tracking-[0.2em] text-white uppercase">
                Latest Risk Estimate
              </span>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-medium tracking-[0.08em] uppercase ${
                  tone
                    ? tone.badge
                    : "border-white/20 bg-black/75 text-zinc-400"
                }`}
              >
                <RiskIcon className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>
                  {tone
                    ? classificationText(prediction)
                    : apiAvailable
                      ? (prediction?.status ?? "Unavailable")
                      : "Awaiting Prediction API"}
                </span>
              </span>
            </div>
            <h2 className="mt-2 text-xl font-semibold tracking-[-0.03em] text-white sm:text-2xl">
              Predicted degradation probability
            </h2>
            <p className="mt-2 max-w-xl text-sm leading-relaxed text-zinc-400">
              {scored
                ? "Calibrated near-term estimate from the observation window attached to this prediction."
                : apiAvailable
                  ? (prediction?.reason ?? "No valid prediction sample is available yet.")
                  : `${availabilityReason}. Missing predictions stay blank and are never shown as 0%.`}
            </p>
          </div>
        </div>

        <dl className="grid w-full grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-2.5">
          <Meta label="Risk classification" value={classificationText(prediction)} />
          <Meta label="Prediction horizon" value={PREDICTION_HORIZON_LABEL} accent />
          <Meta label="Associated service" value={matchedService?.displayName ?? "—"} />
          <Meta
            label="Prediction status"
            value={prediction ? prediction.status : apiAvailable ? "unavailable" : "pending"}
          />
          <Meta label="Prediction timestamp" value={formatUtc(prediction?.createdAt)} />
          <Meta
            label="Model version"
            value={prediction?.modelVersion ?? "—"}
            mono
          />
        </dl>
      </div>
    </section>
  );
}

function Meta({
  label,
  value,
  accent = false,
  mono = false,
}: {
  label: string;
  value: string;
  accent?: boolean;
  mono?: boolean;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-white/15 bg-black/75 px-3 py-2.5">
      <dt className="text-[10px] tracking-[0.08em] text-zinc-400 uppercase">{label}</dt>
      <dd
        className={`mt-1 break-words text-sm font-semibold ${
          accent ? "text-white" : "text-white"
        } ${mono ? "font-mono text-xs font-medium" : ""}`}
      >
        {value}
      </dd>
    </div>
  );
}
