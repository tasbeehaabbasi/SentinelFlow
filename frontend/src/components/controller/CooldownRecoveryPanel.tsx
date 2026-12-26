import type { CooldownRecoveryDto } from "../../types/controller";
import { EyebrowLabel, SurfaceCard } from "../ui/InnerPagePrimitives";
import { formatRate, formatSeconds } from "./controllerFormat";

interface CooldownRecoveryPanelProps {
  recovery: CooldownRecoveryDto | null;
}

const RING_RADIUS = 46;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

export function CooldownRecoveryPanel({ recovery }: CooldownRecoveryPanelProps) {
  const progress =
    recovery?.recoveryProgress !== null &&
    recovery?.recoveryProgress !== undefined &&
    Number.isFinite(recovery.recoveryProgress)
      ? Math.min(1, Math.max(0, recovery.recoveryProgress))
      : null;

  const dashOffset =
    progress === null ? RING_CIRCUMFERENCE : RING_CIRCUMFERENCE * (1 - progress);

  const fields = [
    {
      label: "Cooldown status",
      value:
        recovery?.cooldownActive === null || recovery?.cooldownActive === undefined
          ? "—"
          : recovery.cooldownActive
            ? "Active"
            : "Inactive",
    },
    { label: "Remaining cooldown", value: formatSeconds(recovery?.remainingCooldownSeconds) },
    { label: "Recovery stage", value: recovery?.recoveryStage ?? "—" },
    { label: "Current recovery rate", value: formatRate(recovery?.currentRecoveryRateRps) },
    { label: "Target baseline", value: formatRate(recovery?.targetBaselineRps) },
  ];

  return (
    <SurfaceCard accent asMotion={false} aria-label="Cooldown and Recovery" className="flex h-full flex-col justify-between">
      <div>
        <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/12 pb-3">
          <div>
            <EyebrowLabel accent>Cooldown and recovery</EyebrowLabel>
            <h2 className="mt-1.5 font-['Space_Grotesk',sans-serif] text-xl font-medium tracking-[-0.02em] text-white">
              Recovery ring
            </h2>
          </div>
          <span className="rounded-full border border-white/20 bg-white/10 px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.08em] text-white uppercase">
            {recovery?.cooldownActive === true ? "Cooldown active" : "Awaiting controller"}
          </span>
        </div>

        <div className="mt-5 flex flex-col items-center gap-5 sm:flex-row">
          <div className="relative flex h-32 w-32 shrink-0 items-center justify-center">
            <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90" aria-hidden="true">
              <circle
                cx="60"
                cy="60"
                r={RING_RADIUS}
                fill="none"
                stroke="rgba(255,255,255,0.1)"
                strokeWidth="8"
              />
              <circle
                cx="60"
                cy="60"
                r={RING_RADIUS}
                fill="none"
                stroke="#DCEDFF"
                strokeWidth="8"
                strokeLinecap="round"
                strokeDasharray={RING_CIRCUMFERENCE}
                strokeDashoffset={dashOffset}
                className="transition-[stroke-dashoffset] duration-700 ease-out motion-reduce:transition-none"
              />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
              <span className="font-['Space_Grotesk',sans-serif] text-2xl font-semibold text-white tabular-nums">
                {progress === null ? "—" : `${Math.round(progress * 100)}%`}
              </span>
              <span className="font-['IBM_Plex_Mono',monospace] text-[9px] tracking-[0.14em] text-zinc-400 uppercase">
                Recovery
              </span>
            </div>
          </div>

          <dl className="w-full min-w-0 flex-1 divide-y divide-white/10">
            {fields.map((field) => (
              <div key={field.label} className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1 py-2">
                <dt className="font-['IBM_Plex_Mono',monospace] text-[10px] tracking-[0.08em] text-zinc-400 uppercase">
                  {field.label}
                </dt>
                <dd className="min-w-0 break-words text-right text-sm font-semibold text-zinc-200 tabular-nums">
                  {field.value}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </div>

      <p className="mt-4 text-[11px] text-zinc-400">
        The ring stays empty until a recovery progress value is returned. It is not a simulated cooldown.
      </p>
    </SurfaceCard>
  );
}
