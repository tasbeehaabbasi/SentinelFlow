import { Activity, Check, Loader2 } from "lucide-react";
import type { SimulationScenarioDefinition } from "../../types/simulation";

interface ScenarioCardProps {
  scenario: SimulationScenarioDefinition;
  selected: boolean;
  running: boolean;
  switching: boolean;
  onSelect: (key: SimulationScenarioDefinition["key"]) => void;
}

export function ScenarioCard({
  scenario,
  selected,
  running,
  switching,
  onSelect,
}: ScenarioCardProps) {
  return (
    <button
      type="button"
      data-scenario-card={scenario.key}
      aria-pressed={selected || running}
      disabled={switching}
      onClick={() => onSelect(scenario.key)}
      className={`group flex min-h-0 w-full cursor-pointer flex-col justify-between border bg-[#0a0a0ad9] p-4 text-left transition-colors duration-200 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white disabled:cursor-wait disabled:opacity-80 ${
        running
          ? "border-2 border-white bg-white/[0.06]"
          : selected
            ? "border-2 border-white/80 bg-white/[0.04]"
            : "border-white/15 hover:border-white/50"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-['IBM_Plex_Sans',system-ui,sans-serif] text-[15px] font-medium text-white">
          {scenario.title}
        </h3>

        {running ? (
          <span className="inline-flex shrink-0 items-center gap-1.5 border border-white bg-white px-2 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium tracking-[0.06em] text-black uppercase">
            <Activity className="h-3 w-3 animate-pulse" aria-hidden="true" />
            Running
          </span>
        ) : selected && switching ? (
          <span className="inline-flex shrink-0 items-center gap-1 border border-white/40 px-2 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium text-zinc-200 uppercase">
            <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
            Starting…
          </span>
        ) : selected ? (
          <span className="inline-flex shrink-0 items-center gap-1 border border-white/50 px-2 py-0.5 font-['IBM_Plex_Mono',monospace] text-[10px] font-medium text-white uppercase">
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
