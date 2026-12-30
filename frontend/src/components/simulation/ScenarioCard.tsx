import { Activity, Check, Loader2 } from "lucide-react";
import type { SimulationScenarioDefinition } from "../../types/simulation";

interface ScenarioCardProps {
  scenario: SimulationScenarioDefinition;
  selected: boolean;
  running: boolean;
  switching: boolean;
  disabled?: boolean;
  onSelect: (key: SimulationScenarioDefinition["key"]) => void;
}

export function ScenarioCard({
  scenario,
  selected,
  running,
  switching,
  disabled = false,
  onSelect,
}: ScenarioCardProps) {
  return (
    <button
      type="button"
      data-scenario-card={scenario.key}
      aria-pressed={selected || running}
      disabled={switching || disabled}
      onClick={() => onSelect(scenario.key)}
      className={`group flex min-h-0 w-full cursor-pointer flex-col justify-between rounded-[20px] border bg-[#0a0a0ce6] p-5 text-left transition-[border-color,box-shadow,transform] duration-200 hover:-translate-y-[2px] focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF] disabled:cursor-wait disabled:opacity-80 ${
        running
          ? "border-2 border-[#DCEDFF] bg-[#DCEDFF]/[0.07] shadow-[0_0_22px_rgba(140,192,255,0.16)]"
          : selected
            ? "border-2 border-[#DCEDFF]/80 bg-[#DCEDFF]/[0.04] shadow-[0_0_18px_rgba(140,192,255,0.12)]"
            : "border-white/12 hover:border-[#DCEDFF]/45 hover:shadow-[0_0_20px_rgba(140,192,255,0.1)]"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-['Space_Grotesk',sans-serif] text-base font-medium text-white">
          {scenario.title}
        </h3>

        {running ? (
          <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-[#DCEDFF] bg-[#DCEDFF] px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.06em] text-black uppercase">
            <Activity className="h-3 w-3 animate-pulse" aria-hidden="true" />
            Running
          </span>
        ) : selected && switching ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#DCEDFF]/50 px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium text-[#DCEDFF] uppercase">
            <Loader2 className="h-3 w-3 animate-spin text-[#DCEDFF]" aria-hidden="true" />
            Starting…
          </span>
        ) : selected ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#DCEDFF]/60 px-2.5 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium text-[#DCEDFF] uppercase">
            <Check className="h-3 w-3" aria-hidden="true" />
            Selected
          </span>
        ) : null}
      </div>

      <p className="mt-2 font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400">
        {scenario.preset.targetService
          ? `Target: ${scenario.preset.targetService}`
          : `Scenario: ${scenario.key}`}
      </p>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-2.5 font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400 tabular-nums">
        <span>
          {scenario.preset.users} users · {scenario.preset.spawnRate}/s
        </span>
        <span>{scenario.preset.durationSeconds}s</span>
      </div>
    </button>
  );
}
