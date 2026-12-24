import type { SimulationScenarioDefinition } from "../../types/simulation";
import { ScenarioFramePlayer } from "./ScenarioFramePlayer";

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
      className={`group flex min-h-0 w-full flex-col justify-between rounded-2xl border p-3.5 text-left transition-colors duration-200 focus-visible:ring-2 focus-visible:ring-[#00D6FF] focus-visible:outline-none disabled:cursor-wait disabled:opacity-80 ${
        running
          ? "border-[#00D6FF]/75 bg-[#0A171E] ring-1 ring-[#00D6FF]/25"
          : selected
            ? "border-[#0050FF]/70 bg-[#0A171E]/95"
            : "border-white/10 bg-[#0A171E]/75 hover:border-[#00D6FF]/40 hover:bg-[#0A171E]"
      }`}
    >
      {/* Card Header: Scenario Name + Small Running Indicator */}
      <div className="flex items-center justify-between gap-2 pb-2.5">
        <h3 className="truncate text-[15px] font-semibold tracking-[-0.015em] text-white">
          {scenario.title}
        </h3>

        {running ? (
          <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-[#00D6FF]/40 bg-[#0050FF]/20 px-2.5 py-0.5 text-[10px] font-medium tracking-[0.08em] text-[#00D6FF] uppercase">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#00D6FF]" />
            Running
          </span>
        ) : selected && switching ? (
          <span className="shrink-0 text-[10px] font-medium tracking-[0.08em] text-white/60 uppercase">
            Starting…
          </span>
        ) : null}
      </div>

      {/* Scenario Particle Sequence Animation Container */}
      <div
        data-animation-slot={scenario.key}
        className="min-h-[118px] w-full flex-1 overflow-hidden rounded-xl border border-white/[0.08] bg-[#040A0E]"
      >
        {scenario.animationAsset ?? (
          <ScenarioFramePlayer
            basePath={scenario.frameSequence.basePath}
            frameCount={scenario.frameSequence.frameCount}
            fps={scenario.frameSequence.fps}
            label={scenario.title}
          />
        )}
      </div>
    </button>
  );
}
