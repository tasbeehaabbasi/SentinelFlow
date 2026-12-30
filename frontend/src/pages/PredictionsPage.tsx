import { useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { PageHeader, StatusBadge } from "../components/ui/InnerPagePrimitives";
import { DetailedPredictionRecordsTable } from "../components/predictions/DetailedPredictionRecordsTable";
import { LatestRiskEstimateCard } from "../components/predictions/LatestRiskEstimateCard";
import { PredictionEngineStatusPanel } from "../components/predictions/PredictionEngineStatusPanel";
import { PredictionHistoryPanel } from "../components/predictions/PredictionHistoryPanel";
import { ServiceSpecificRiskPanel } from "../components/predictions/ServiceSpecificRiskPanel";
import { usePredictiveIntelligence } from "../hooks/usePredictiveIntelligence";

interface PredictionsPageProps {
  onNavigate?: (href: string) => void;
}

type PredictionsTab = "history" | "records";

export function PredictionsPage(_props: PredictionsPageProps = {}) {
  const [activeTab, setActiveTab] = useState<PredictionsTab>("history");

  const reduced = useReducedMotion();
  const {
    health,
    healthError,
    predictionAvailability,
    engineStatus,
    latestPrediction,
    predictionHistory,
    predictionError,
    serviceRiskBreakdown,
    filters,
    setFilters,
    experiments,
    selectedExperimentId,
    setSelectedExperimentId,
  } = usePredictiveIntelligence();

  const predictionLive = predictionAvailability.enabled && engineStatus.available;

  return (
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main className="mx-auto max-w-[1180px] space-y-6 px-6 pt-8 pb-20">
        <PageHeader
          accent
          eyebrow="03 · Predictions"
          title="Predictive Intelligence"
          description="ML-powered degradation forecasting and risk estimation."
          actions={
            <>
              <StatusBadge
                tone={predictionLive ? "healthy" : "neutral"}
                label={health?.operatingMode === "READ_ONLY"
                  ? "Prediction service: Historical reads"
                  : predictionLive ? "Prediction service: Connected" : "Prediction service: Not connected"}
              />
              <StatusBadge
                tone={health ? "healthy" : healthError ? "danger" : "neutral"}
                label={
                  health
                    ? `Monitoring: ${health.status}`
                    : healthError
                      ? "Monitoring: Unavailable"
                      : "Monitoring: Connecting…"
                }
              />
            </>
          }
        />

        {/* Hero risk card with gauge beside model/engine status */}
        <div className="grid grid-cols-1 items-stretch gap-5 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <LatestRiskEstimateCard
              prediction={latestPrediction}
              apiAvailable={predictionAvailability.enabled}
              availabilityReason={predictionAvailability.reason}
            />
          </div>
          <div className="lg:col-span-5">
            <PredictionEngineStatusPanel status={engineStatus} />
          </div>
        </div>

        {/* Five compact service risk tiles */}
        <ServiceSpecificRiskPanel
          items={serviceRiskBreakdown}
          apiAvailable={predictionAvailability.enabled}
        />

        {/* Tabs for History and Records (metric relationship charts moved to Analytics) */}
        <section aria-label="Prediction History and Records" className="space-y-4 pt-2">
          {predictionError && <p role="alert" className="text-sm text-zinc-300">{predictionError}</p>}
          <label className="flex items-center gap-3 text-xs text-zinc-300">
            Experiment history
            <select
              value={selectedExperimentId}
              onChange={(event) => setSelectedExperimentId(event.target.value)}
              className="rounded-lg border border-white/15 bg-black px-2.5 py-1.5"
            >
              {selectedExperimentId === "service-latest" && <option value="service-latest">No experiment selected</option>}
              {experiments.map((experiment) => (
                <option key={experiment.id} value={experiment.id}>{experiment.name}</option>
              ))}
            </select>
          </label>
          <div
            role="tablist"
            aria-label="Prediction views"
            className="flex flex-wrap gap-2"
          >
            {(
              [
                { id: "history", label: "Prediction History" },
                { id: "records", label: `Records (${predictionHistory.length})` },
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
            {activeTab === "history" && (
              <PredictionHistoryPanel
                predictions={predictionHistory}
                filters={filters}
                onChangeFilters={setFilters}
                apiAvailable={predictionAvailability.enabled}
              />
            )}

            {activeTab === "records" && (
              <DetailedPredictionRecordsTable
                records={predictionHistory}
                apiAvailable={predictionAvailability.enabled}
              />
            )}
          </motion.div>
        </section>
      </main>
    </div>
  );
}
