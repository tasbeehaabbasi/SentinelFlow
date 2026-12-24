import type { CooldownRecoveryDto } from "../../types/controller";
import { formatRate, formatSeconds } from "./controllerFormat";

interface CooldownRecoveryPanelProps {
  recovery: CooldownRecoveryDto | null;
}

export function CooldownRecoveryPanel({ recovery }: CooldownRecoveryPanelProps) {
  const progress =
    recovery?.recoveryProgress !== null &&
    recovery?.recoveryProgress !== undefined &&
    Number.isFinite(recovery.recoveryProgress)
      ? Math.min(1, Math.max(0, recovery.recoveryProgress))
      : null;

  const fields = [
    {
      label: "Cooldown status",
      value: recovery?.cooldownActive === null || recovery?.cooldownActive === undefined
        ? "—"
        : recovery.cooldownActive
          ? "Active"
          : "Inactive",
    },
    { label: "Remaining cooldown", value: formatSeconds(recovery?.remainingCooldownSeconds) },
    { label: "Recovery stage", value: recovery?.recoveryStage ?? "—" },
    { label: "Current recovery rate", value: formatRate(recovery?.currentRecoveryRateRps) },
    { label: "Target baseline", value: formatRate(recovery?.targetBaselineRps) },
    { label: "Recovery progress", value: progress === null ? "—" : `${Math.round(progress * 100)}%` },
  ];

  return (
    <section aria-label="Cooldown and Recovery" className="rounded-2xl border border-violet-400/25 bg-[#0A171E]/85 p-5">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/10 pb-3">
        <div>
          <span className="text-[10px] font-medium tracking-[0.18em] text-violet-300 uppercase">
            Cooldown and recovery
          </span>
          <h2 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-white">Recovery state</h2>
        </div>
        <span className="rounded border border-violet-400/35 bg-violet-500/10 px-2 py-0.5 text-[10px] font-medium tracking-[0.08em] text-violet-200 uppercase">
          Awaiting controller integration
        </span>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-2.5 md:grid-cols-3">
        {fields.map((field) => (
          <div key={field.label} className="rounded-xl border border-white/10 bg-[#071318]/80 px-3 py-2.5">
            <dt className="text-[10px] tracking-[0.08em] text-white/40 uppercase">{field.label}</dt>
            <dd className="mt-1 text-sm font-semibold text-white/80">{field.value}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
        <div
          className="h-full rounded-full bg-violet-400/80"
          style={{ width: progress === null ? "0%" : `${progress * 100}%` }}
        />
      </div>
      <p className="mt-2 text-[11px] text-white/40">
        The track stays empty until a recovery progress value is returned. It is not a simulated cooldown.
      </p>
    </section>
  );
}
