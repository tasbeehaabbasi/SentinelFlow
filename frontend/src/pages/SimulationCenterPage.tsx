import { useState } from "react";
import { AlertTriangle, Square } from "lucide-react";
import { motion, useReducedMotion } from "framer-motion";
import { ScenarioCard } from "../components/simulation/ScenarioCard";
import { SimulationComparisonSection } from "../components/simulation/SimulationComparisonSection";
import { SimulationHistorySection } from "../components/simulation/SimulationHistorySection";
import { SimulationResultsSection } from "../components/simulation/SimulationResultsSection";
import { SystemHealthMonitor } from "../components/simulation/SystemHealthMonitor";
import {
  ActionButton,
  INNER_STAGGER_CONTAINER,
  INNER_STAGGER_ITEM,
  PageHeader,
  StatusBadge,
  SurfaceCard,
} from "../components/ui/InnerPagePrimitives";
import { useSimulationCenter } from "../hooks/useSimulationCenter";
import { SCENARIO_TITLE_BY_KEY, SIMULATION_SCENARIOS } from "../types/simulation";

interface SimulationCenterPageProps {
  onNavigate?: (href: string) => void;
}

type ExperimentsTab = "results" | "history" | "comparison";

export function SimulationCenterPage(_props: SimulationCenterPageProps = {}) {
  const reduced = useReducedMotion();
  const [activeTab, setActiveTab] = useState<ExperimentsTab>("results");

  const {
    healthSnapshot,
    readOnly,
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
    setPolicyMode,
    metricsCache,
    resultsCache,
    comparedIds,
    selectScenario,
    stopActiveScenario,
    revisitRun,
    toggleCompareRun,
  } = useSimulationCenter();

  const activeScenarioDef =
    SIMULATION_SCENARIOS.find(
      (s) => s.key === (runningExperiment?.scenarioKey ?? selectedScenarioKey),
    ) ?? SIMULATION_SCENARIOS[0];

  return (
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main className="mx-auto max-w-[1180px] space-y-6 px-6 pt-8 pb-20">
        <PageHeader
          accent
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

        {/* Compact health strip */}
        <SystemHealthMonitor snapshot={healthSnapshot} readOnly={readOnly} />
        {readOnly && <p role="status" className="text-sm text-zinc-300">
          Read-only gateway. Experiment actions are disabled.
        </p>}

        {actionError && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-[20px] border border-white/35 bg-[#0a0a0ce6] px-5 py-3 text-xs text-white"
          >
            <AlertTriangle className="h-4 w-4 shrink-0 text-zinc-200" aria-hidden="true" />
            <span>{actionError}</span>
          </div>
        )}

        {/* Split workspace: Scenario list (left) beside Active Run Panel (right) */}
        <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
          <motion.section
            variants={INNER_STAGGER_CONTAINER}
            initial="hidden"
            animate="visible"
            aria-label="Simulation Scenarios"
            className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:col-span-7"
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
                    disabled={readOnly}
                    onSelect={(key) => {
                      void selectScenario(key);
                    }}
                  />
                </motion.div>
              );
            })}
          </motion.section>

          {/* Active Run Panel with existing controls */}
          <SurfaceCard accent asMotion={false} className="lg:col-span-5">
            <span className="font-['IBM_Plex_Mono',monospace] text-[11px] tracking-[0.18em] text-zinc-400 uppercase">
              {runningExperiment ? "Active run" : "Scenario run panel"}
            </span>
            <h2 className="mt-2 font-['Space_Grotesk',sans-serif] text-2xl font-medium text-white">
              {runningExperiment
                ? SCENARIO_TITLE_BY_KEY[runningExperiment.scenarioKey]
                : selectedScenarioKey
                  ? activeScenarioDef.title
                  : "Select a scenario"}
            </h2>
            <p className="mt-2 text-sm leading-relaxed text-zinc-400">
              {runningExperiment
                ? `Run ${runningExperiment.name} is ${runningExperiment.status}. Clicking another scenario safely stops the current run first.`
                : "Click any scenario card on the left to create and start that controlled Locust run."}
            </p>

            <dl className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-3 border-t border-white/10 pt-4 text-xs">
              <div>
                <dt className="text-zinc-400">Users / spawn</dt>
                <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-white tabular-nums">
                  {activeScenarioDef.preset.users} · {activeScenarioDef.preset.spawnRate}/s
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Duration</dt>
                <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-white tabular-nums">
                  {activeScenarioDef.preset.durationSeconds}s
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Target service</dt>
                <dd className="mt-0.5 font-['IBM_Plex_Mono',monospace] text-zinc-200">
                  {activeScenarioDef.preset.targetService ?? "All services"}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Policy mode</dt>
                <dd className="mt-1 font-['IBM_Plex_Mono',monospace] text-zinc-200 uppercase">
                  {readOnly ? (
                    policyMode
                  ) : (
                    <select
                      aria-label="Experiment policy mode"
                      value={policyMode}
                      disabled={switchingScenario || Boolean(runningExperiment)}
                      onChange={(e) => setPolicyMode(e.target.value as "fixed" | "adaptive")}
                      className="rounded-lg border border-white/20 bg-black px-2 py-1 text-xs text-white uppercase focus:border-[#DCEDFF] focus:outline-none disabled:opacity-50"
                    >
                      <option value="fixed">fixed</option>
                      <option value="adaptive">adaptive</option>
                    </select>
                  )}
                </dd>
              </div>
            </dl>

            {runningExperiment && (
              <div className="mt-5 border-t border-white/10 pt-4">
                <ActionButton
                  type="button"
                  onClick={() => {
                    void stopActiveScenario();
                  }}
                  disabled={switchingScenario || readOnly}
                >
                  <Square className="h-3 w-3" aria-hidden="true" />
                  <span>{switchingScenario ? "Stopping…" : "Stop active run"}</span>
                </ActionButton>
              </div>
            )}
          </SurfaceCard>
        </div>

        {/* Tabbed lower section: Results, History, Comparison */}
        <section aria-label="Experiment Analysis Tabs" className="space-y-4 pt-2">
          <div
            role="tablist"
            aria-label="Experiment sections"
            className="flex flex-wrap gap-2"
          >
            {(
              [
                { id: "results", label: "Results" },
                { id: "history", label: `History (${history.length})` },
                { id: "comparison", label: `Comparison (${comparedIds.length})` },
              ] as const
            ).map((tab) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveTab(tab.id)}
                  className={`cursor-pointer rounded-full border px-4 py-2 font-['IBM_Plex_Mono',monospace] text-xs transition-all focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF] ${
                    selected
                      ? "border-[#DCEDFF] bg-[#DCEDFF] font-medium text-black shadow-[0_0_16px_rgba(140,192,255,0.22)]"
                      : "border-white/25 bg-[#0a0a0ce6] text-white hover:border-[#DCEDFF]/55"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <motion.div
            key={activeTab}
            initial={reduced ? false : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            {activeTab === "results" && (
              <SimulationResultsSection
                experiment={inspectedExperiment}
                results={inspectedResults}
                metrics={inspectedMetrics}
                onStopActive={() => {
                  void stopActiveScenario();
                }}
                stopping={switchingScenario}
                actionsDisabled={readOnly}
              />
            )}

            {activeTab === "history" && (
              <SimulationHistorySection
                history={history}
                loading={historyLoading}
                error={historyError}
                inspectedId={inspectedExperiment?.id ?? null}
                metricsCache={metricsCache}
                onRevisit={(id) => {
                  void revisitRun(id);
                  setActiveTab("results");
                }}
              />
            )}

            {activeTab === "comparison" && (
              <SimulationComparisonSection
                history={history}
                comparedIds={comparedIds}
                metricsCache={metricsCache}
                resultsCache={resultsCache}
                onToggleCompare={toggleCompareRun}
              />
            )}
          </motion.div>
        </section>
      </main>
    </div>
  );
}
