import { Sidebar, useSidebarSessionState } from "../components/Sidebar";
import { ScenarioCard } from "../components/simulation/ScenarioCard";
import { SimulationComparisonSection } from "../components/simulation/SimulationComparisonSection";
import { SimulationHistorySection } from "../components/simulation/SimulationHistorySection";
import { SimulationResultsSection } from "../components/simulation/SimulationResultsSection";
import { SystemHealthMonitor } from "../components/simulation/SystemHealthMonitor";
import { useSimulationCenter } from "../hooks/useSimulationCenter";
import { SIMULATION_SCENARIOS } from "../types/simulation";

interface SimulationCenterPageProps {
  onNavigate?: (href: string) => void;
}

export function SimulationCenterPage({ onNavigate }: SimulationCenterPageProps) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();
  const {
    healthSnapshot,
    selectedScenarioKey,
    runningExperiment,
    inspectedExperiment,
    inspectedResults,
    inspectedMetrics,
    history,
    historyLoading,
    historyError,
    switchingScenario,
    actionError,
    policyMode,
    metricsCache,
    comparedIds,
    selectScenario,
    stopActiveScenario,
    revisitRun,
    toggleCompareRun,
  } = useSimulationCenter();

  return (
    <div className="min-h-screen bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="experiments"
        onNavigateTo={onNavigate}
      />

      <main
        className={`pt-14 transition-[padding] duration-300 ease-out lg:pt-0 ${
          sidebarExpanded ? "lg:pl-[244px]" : "lg:pl-[72px]"
        }`}
      >
        {/* Initial 1440×900 desktop viewport: Header + Health Monitor + 3×2 Scenario Grid */}
        <div className="flex flex-col gap-4 px-5 py-5 sm:px-8 lg:h-[100dvh] lg:max-h-[100dvh] lg:min-h-[640px] lg:gap-3.5 lg:px-8 lg:py-4">
          {/* SECTION 1 — PAGE HEADER */}
          <header className="flex w-full flex-wrap items-end justify-between gap-3 border-b border-white/10 pb-3">
            <div>
              <h1 className="text-2xl font-semibold tracking-[-0.03em] text-white sm:text-[26px]">
                Simulation Center
              </h1>
              <p className="mt-0.5 text-xs text-white/60 sm:text-[13px]">
                Execute controlled gateway traffic scenarios, monitor live system health, and compare experiment outcomes.
              </p>
            </div>
            <div className="flex items-center gap-2 text-[11px]">
              <span className="rounded-full border border-white/10 bg-[#0A171E] px-2.5 py-1 text-white/65">
                Controller:{" "}
                <span className="font-medium text-[#00D6FF] uppercase">{policyMode}</span>
              </span>
              {switchingScenario && (
                <span className="rounded-full border border-[#00D6FF]/35 bg-[#0050FF]/15 px-2.5 py-1 text-[#00D6FF]">
                  Switching simulation…
                </span>
              )}
            </div>
          </header>

          {/* SECTION 2 — REAL-TIME SYSTEM HEALTH */}
          <SystemHealthMonitor snapshot={healthSnapshot} />

          {actionError && (
            <div
              role="alert"
              className="rounded-xl border border-amber-400/35 bg-amber-500/10 px-4 py-2 text-xs text-amber-200"
            >
              {actionError}
            </div>
          )}

          {/* SECTION 3 — SIMULATION SCENARIOS (3 × 2 Grid) */}
          <section
            aria-label="Simulation Scenarios"
            className="grid min-h-0 flex-1 grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 lg:grid-rows-2"
          >
            {SIMULATION_SCENARIOS.map((scenario) => {
              const isRunning =
                runningExperiment !== null &&
                runningExperiment.scenarioKey === scenario.key;
              const isSelected = selectedScenarioKey === scenario.key;
              return (
                <ScenarioCard
                  key={scenario.key}
                  scenario={scenario}
                  selected={isSelected}
                  running={isRunning}
                  switching={switchingScenario}
                  onSelect={(key) => {
                    void selectScenario(key);
                  }}
                />
              );
            })}
          </section>
        </div>

        {/* Lower sections below the initial viewport: Results, History, Comparison */}
        <div className="space-y-6 border-t border-white/10 px-5 py-6 sm:px-8">
          <SimulationResultsSection
            experiment={inspectedExperiment}
            results={inspectedResults}
            metrics={inspectedMetrics}
            onStopActive={() => {
              void stopActiveScenario();
            }}
            stopping={switchingScenario}
          />

          <SimulationHistorySection
            history={history}
            loading={historyLoading}
            error={historyError}
            inspectedId={inspectedExperiment?.id ?? null}
            metricsCache={metricsCache}
            onRevisit={(id) => {
              void revisitRun(id);
            }}
          />

          <SimulationComparisonSection
            history={history}
            comparedIds={comparedIds}
            metricsCache={metricsCache}
            onToggleCompare={toggleCompareRun}
          />
        </div>
      </main>
    </div>
  );
}
