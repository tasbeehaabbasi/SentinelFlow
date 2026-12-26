import { PageHeader, StatusBadge } from "../components/ui/InnerPagePrimitives";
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

export function ControllerDecisionsPage(_props: ControllerDecisionsPageProps = {}) {
  const model = useControllerDecisions();
  const experiment = model.selectedExperiment;

  return (
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main>
        <div className="mx-auto max-w-[1440px] space-y-6 px-4 pt-6 pb-8 sm:px-6 lg:px-8">
          <PageHeader
            eyebrow="04 · Controller"
            title="Controller Decisions"
            description="Understand how SentinelFlow evaluates system conditions and manages traffic control decisions."
            actions={
              <>
                <StatusBadge
                  tone={model.availability.enabled ? "healthy" : "neutral"}
                  label={model.availability.enabled ? "Controller API: Available" : "Controller API: Pending"}
                />
                <StatusBadge
                  tone={model.health ? "healthy" : model.healthError ? "danger" : "neutral"}
                  label={
                    model.health
                      ? `Monitoring: ${model.health.status}`
                      : model.healthError
                        ? "Monitoring: Unavailable"
                        : "Monitoring: Connecting…"
                  }
                />
              </>
            }
          />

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
                <label className="text-[10px] tracking-[0.08em] text-zinc-300 uppercase" htmlFor="controller-experiment">
                  Experiment context
                </label>
                <select
                  id="controller-experiment"
                  aria-label="Select experiment context"
                  value={experiment?.id ?? ""}
                  onChange={(event) => model.setSelectedExperimentId(event.target.value)}
                  className="mt-1 w-full max-w-md rounded-lg border border-white/15 bg-black px-3 py-1.5 text-xs text-white focus:border-white focus:outline-none"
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
    <div className="rounded-xl border border-white/15 bg-[#0a0a0ad9] px-3.5 py-3">
      <p className="text-[10px] tracking-[0.1em] text-zinc-400 uppercase">{label}</p>
      <p className="mt-1 text-sm font-semibold text-white">{value}</p>
      {note && <p className="mt-1 text-[11px] leading-relaxed text-zinc-400">{note}</p>}
    </div>
  );
}
