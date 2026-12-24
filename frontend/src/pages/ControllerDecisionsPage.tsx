import { Sidebar, useSidebarSessionState } from "../components/Sidebar";
import { ControllerStatusPanel } from "../components/controller/ControllerStatusPanel";
import { CooldownRecoveryPanel } from "../components/controller/CooldownRecoveryPanel";
import { CurrentConditionsSection } from "../components/controller/CurrentConditionsSection";
import { DecisionHistoryTable } from "../components/controller/DecisionHistoryTable";
import { LatestDecisionCard } from "../components/controller/LatestDecisionCard";
import { ProposedAppliedPanel } from "../components/controller/ProposedAppliedPanel";
import { ServiceLevelControlSection } from "../components/controller/ServiceLevelControlSection";
import { useControllerDecisions } from "../hooks/useControllerDecisions";
import { SCENARIO_TITLE_BY_KEY } from "../types/simulation";

interface ControllerDecisionsPageProps {
  onNavigate?: (href: string) => void;
}

export function ControllerDecisionsPage({ onNavigate }: ControllerDecisionsPageProps) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();
  const model = useControllerDecisions();
  const experiment = model.selectedExperiment;

  return (
    <div className="min-h-screen bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="controller"
        onNavigateTo={onNavigate}
      />
      <main
        className={`pt-14 transition-[padding] duration-300 ease-out lg:pt-0 ${
          sidebarExpanded ? "lg:pl-[244px]" : "lg:pl-[72px]"
        }`}
      >
        <div className="mx-auto max-w-[1440px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
          <header className="flex flex-wrap items-end justify-between gap-4 border-b border-white/10 pb-4">
            <div>
              <p className="text-[10px] font-medium tracking-[0.22em] text-[#00D6FF] uppercase">SentinelFlow</p>
              <h1 className="mt-1 text-2xl font-semibold tracking-[-0.03em] text-white sm:text-3xl">
                Controller Decisions
              </h1>
              <p className="mt-1 max-w-2xl text-xs text-white/60 sm:text-sm">
                Understand how SentinelFlow evaluates system conditions and manages traffic control decisions.
              </p>
            </div>
            <div className="flex max-w-xl flex-wrap items-center justify-end gap-2 text-[11px]">
              <span className="rounded-full border border-violet-400/35 bg-violet-500/10 px-3 py-1 font-medium text-violet-200">
                Controller API: Pending
              </span>
              <span className="rounded-full border border-white/10 bg-[#0A171E] px-3 py-1 text-white/65">
                {model.health
                  ? `Monitoring: ${model.health.status}`
                  : model.healthError
                    ? "Monitoring: Unavailable"
                    : "Monitoring: Connecting…"}
              </span>
            </div>
          </header>

          <section aria-label="Experiment context" className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Context
              label="Experiment"
              value={
                model.experimentsLoading
                  ? "Loading…"
                  : model.experimentsError
                    ? "Unavailable"
                    : (experiment?.name ?? "No experiment recorded")
              }
            />
            <Context
              label="Policy mode"
              value={experiment ? experiment.policyMode : "—"}
              note="Recorded on the experiment. This does not mean the controller is applying changes."
            />
            <Context
              label="Scenario"
              value={experiment ? SCENARIO_TITLE_BY_KEY[experiment.scenarioKey] : "—"}
            />
            {model.experiments.length > 0 && (
              <div className="sm:col-span-3">
                <label className="text-[10px] tracking-[0.08em] text-white/40 uppercase" htmlFor="controller-experiment">
                  Experiment context
                </label>
                <select
                  id="controller-experiment"
                  aria-label="Select experiment context"
                  value={experiment?.id ?? ""}
                  onChange={(event) => model.setSelectedExperimentId(event.target.value)}
                  className="mt-1 w-full max-w-md rounded-lg border border-white/15 bg-[#071318] px-3 py-1.5 text-xs text-white/90 focus:border-[#00D6FF] focus:outline-none"
                >
                  {model.experiments.map((row) => (
                    <option key={row.id} value={row.id}>
                      {SCENARIO_TITLE_BY_KEY[row.scenarioKey]} · {row.name} · {row.policyMode} · {row.status}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </section>

          <CurrentConditionsSection
            selectedServiceKey={model.selectedServiceKey}
            onSelectServiceKey={model.setSelectedServiceKey}
            conditions={model.conditions}
            gatewaySamples={model.gatewaySamples}
            loading={model.conditionsLoading}
            error={model.conditionsError}
            onRefresh={() => {
              void model.refreshConditions();
            }}
          />

          <ControllerStatusPanel status={model.controllerStatus} pendingMessage={model.availability.reason} />

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <LatestDecisionCard decision={model.latestDecision} apiAvailable={model.availability.enabled} />
            <ProposedAppliedPanel decision={model.latestDecision} />
          </div>

          <ServiceLevelControlSection states={model.serviceStates} />
          <DecisionHistoryTable records={model.decisions} apiAvailable={model.availability.enabled} />
          <CooldownRecoveryPanel recovery={model.recovery} />
        </div>
      </main>
    </div>
  );
}

function Context({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-xl border border-white/10 bg-[#0A171E]/85 px-3.5 py-3">
      <p className="text-[10px] tracking-[0.1em] text-white/40 uppercase">{label}</p>
      <p className="mt-1 text-sm font-semibold text-white">{value}</p>
      {note && <p className="mt-1 text-[11px] leading-relaxed text-white/45">{note}</p>}
    </div>
  );
}
