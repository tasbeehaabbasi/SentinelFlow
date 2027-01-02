import { EyebrowLabel, PageHeader, StatusBadge, SurfaceCard } from "../components/ui/InnerPagePrimitives";
import { ControllerStatusPanel } from "../components/controller/ControllerStatusPanel";
import { CooldownRecoveryPanel } from "../components/controller/CooldownRecoveryPanel";
import { CurrentConditionsSection } from "../components/controller/CurrentConditionsSection";
import { DecisionHistoryTable } from "../components/controller/DecisionHistoryTable";
import { LatestDecisionCard } from "../components/controller/LatestDecisionCard";
import { ServiceLevelControlSection } from "../components/controller/ServiceLevelControlSection";
import { useControllerDecisions } from "../hooks/useControllerDecisions";
import { SCENARIO_TITLE_BY_KEY } from "../types/simulation";

export function ControllerDecisionsPage(_props: { onNavigate?: (href: string) => void } = {}) {
  const model = useControllerDecisions();
  const selected = model.selectedExperiment;

  return (
    <div className="mx-auto max-w-[1180px] space-y-4 px-6 pt-5 pb-14">
      <PageHeader
        accent
        eyebrow="Adaptive control"
        title="Controller Decisions"
        description="Proposed, validated, applied, rejected, and failed rate-limit actions alongside cooldown recovery and per-service control slots."
        actions={
          <>
            <StatusBadge
              tone={model.availability.enabled ? "healthy" : "neutral"}
              label={model.availability.enabled ? "Controller runtime available" : "Awaiting controller integration"}
            />
            {selected && (
              <StatusBadge
                tone="neutral"
                label={`${SCENARIO_TITLE_BY_KEY[selected.scenarioKey]} · ${selected.policyMode}`}
              />
            )}
          </>
        }
      />

      <SurfaceCard accent asMotion={false} aria-label="Experiment context">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-[240px]">
            <EyebrowLabel accent>Context source</EyebrowLabel>
            <p className="mt-1.5 text-xs text-zinc-400">
              {selected
                ? `Run ${selected.id.slice(0, 8)} · ${SCENARIO_TITLE_BY_KEY[selected.scenarioKey]} (${selected.policyMode})`
                : "No persisted experiment run selected yet."}
            </p>
          </div>
          <label className="flex flex-col gap-1 text-[11px] text-zinc-400">
            <span className="font-['IBM_Plex_Mono',monospace] tracking-[0.08em] uppercase">
              Persisted experiment
            </span>
            <select
              id="controller-experiment"
              value={selected?.id ?? ""}
              onChange={(event) => model.setSelectedExperimentId(event.target.value)}
              disabled={model.experimentsLoading || model.experiments.length === 0}
              className="rounded-xl border border-white/15 bg-black px-3 py-2 text-xs text-zinc-200 focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF] disabled:opacity-50"
            >
              {model.experiments.length === 0 ? (
                <option value="">No persisted experiments</option>
              ) : (
                model.experiments.map((experiment) => (
                  <option key={experiment.id} value={experiment.id}>
                    {`${SCENARIO_TITLE_BY_KEY[experiment.scenarioKey]} · ${experiment.name} · ${experiment.policyMode} · ${experiment.id.slice(0, 8)}`}
                  </option>
                ))
              )}
            </select>
          </label>
        </div>
        {model.experimentsError && (
          <p className="mt-2 text-xs text-zinc-200">{model.experimentsError}</p>
        )}
      </SurfaceCard>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <LatestDecisionCard
            decision={model.latestDecision}
            apiAvailable={model.controlHistoryAvailable}
          />
        </div>
        <div className="lg:col-span-5">
          <CooldownRecoveryPanel recovery={model.recovery} />
        </div>
      </div>

      <CurrentConditionsSection
        selectedServiceKey={model.selectedServiceKey}
        onSelectServiceKey={model.setSelectedServiceKey}
        conditions={model.conditions}
        gatewaySamples={model.gatewaySamples}
        loading={model.conditionsLoading}
        error={model.conditionsError}
        onRefresh={model.refreshConditions}
      />

      <ControllerStatusPanel
        status={model.controllerStatus}
        pendingMessage={model.availability.reason}
      />
      {model.healthError && <p role="alert" className="text-xs text-zinc-300">{model.healthError}</p>}

      <ServiceLevelControlSection states={model.serviceStates} />

      <DecisionHistoryTable
        records={model.decisions}
        apiAvailable={model.controlHistoryAvailable}
        error={model.controlHistoryError}
      />
    </div>
  );
}
