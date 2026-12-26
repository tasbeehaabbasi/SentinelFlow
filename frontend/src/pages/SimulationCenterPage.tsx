import { AlertTriangle } from "lucide-react";
import { motion } from "framer-motion";
import { ScenarioCard } from "../components/simulation/ScenarioCard";
import { SimulationComparisonSection } from "../components/simulation/SimulationComparisonSection";
import { SimulationHistorySection } from "../components/simulation/SimulationHistorySection";
import { SimulationResultsSection } from "../components/simulation/SimulationResultsSection";
import { SystemHealthMonitor } from "../components/simulation/SystemHealthMonitor";
import {
  INNER_STAGGER_CONTAINER,
  INNER_STAGGER_ITEM,
  PageHeader,
  StatusBadge,
} from "../components/ui/InnerPagePrimitives";
import { useSimulationCenter } from "../hooks/useSimulationCenter";
import { SIMULATION_SCENARIOS } from "../types/simulation";

interface SimulationCenterPageProps {
  onNavigate?: (href: string) => void;
}

export function SimulationCenterPage(_props: SimulationCenterPageProps = {}) {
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
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main>
        <div className="mx-auto flex max-w-[1440px] flex-col gap-5 px-5 pt-6 pb-8 sm:px-8">
          <PageHeader
            eyebrow="02 · Experiments"
            title="Simulation Center"
            description="Execute controlled gateway traffic scenarios, monitor live system health, and compare experiment outcomes."
            actions={
              <>
                <StatusBadge
                  tone="neutral"
                  label={`Controller: ${policyMode.toUpperCase()}`}
                />
                {switchingScenario && (
                  <StatusBadge tone="warning" label="Switching simulation…" />
                )}
              </>
            }
          />

          <SystemHealthMonitor snapshot={healthSnapshot} />

          {actionError && (
            <div
              role="alert"
              className="flex items-center gap-2 border border-white/35 bg-[#0a0a0ad9] px-4 py-2.5 text-xs text-white"
            >
              <AlertTriangle className="h-4 w-4 shrink-0 text-zinc-200" aria-hidden="true" />
              <span>{actionError}</span>
            </div>
          )}

          <motion.section
            variants={INNER_STAGGER_CONTAINER}
            initial="hidden"
            animate="visible"
            aria-label="Simulation Scenarios"
            className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3"
          >
            {SIMULATION_SCENARIOS.map((scenario) => {
              const isRunning =
                runningExperiment !== null &&
                runningExperiment.scenarioKey === scenario.key;
              const isSelected = selectedScenarioKey === scenario.key;
              return (
                <motion.div key={scenario.key} variants={INNER_STAGGER_ITEM}>
                  <ScenarioCard
                    scenario={scenario}
                    selected={isSelected}
                    running={isRunning}
                    switching={switchingScenario}
                    onSelect={(key) => {
                      void selectScenario(key);
                    }}
                  />
                </motion.div>
              );
            })}
          </motion.section>
        </div>

        <div className="mx-auto max-w-[1440px] space-y-6 border-t border-white/15 px-5 py-6 sm:px-8">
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
