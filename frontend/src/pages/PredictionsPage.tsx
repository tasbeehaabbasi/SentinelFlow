import { Sidebar, useSidebarSessionState } from "../components/Sidebar";
import { DetailedPredictionRecordsTable } from "../components/predictions/DetailedPredictionRecordsTable";
import { HistoricalMetricRelationshipsSection } from "../components/predictions/HistoricalMetricRelationshipsSection";
import { LatestRiskEstimateCard } from "../components/predictions/LatestRiskEstimateCard";
import { PredictionEngineStatusPanel } from "../components/predictions/PredictionEngineStatusPanel";
import { PredictionHistoryPanel } from "../components/predictions/PredictionHistoryPanel";
import { ServiceSpecificRiskPanel } from "../components/predictions/ServiceSpecificRiskPanel";
import { usePredictiveIntelligence } from "../hooks/usePredictiveIntelligence";

interface PredictionsPageProps {
  onNavigate?: (href: string) => void;
}

export function PredictionsPage({ onNavigate }: PredictionsPageProps) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();
  const {
    health,
    healthError,
    predictionAvailability,
    engineStatus,
    latestPrediction,
    predictionHistory,
    serviceRiskBreakdown,
    filters,
    setFilters,
    experiments,
    experimentsLoading,
    experimentsError,
    selectedExperimentId,
    setSelectedExperimentId,
    selectedServiceKey,
    setSelectedServiceKey,
    gatewaySamples,
    serviceSamples,
    metricsLoading,
    metricsError,
    measuredFeatures,
    measuredFeaturesError,
    experimentResults,
    resultsLoading,
    resultsError,
    refreshMetrics,
  } = usePredictiveIntelligence();

  const predictionLive = predictionAvailability.enabled && engineStatus.available;

  return (
    <div className="min-h-screen bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="predictions"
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
              <p className="text-[10px] font-medium tracking-[0.22em] text-[#00D6FF] uppercase">
                SentinelFlow
              </p>
              <h1 className="mt-1 text-2xl font-semibold tracking-[-0.03em] text-white sm:text-3xl">
                Predictive Intelligence
              </h1>
              <p className="mt-1 max-w-xl text-xs text-white/60 sm:text-sm">
                ML-powered degradation forecasting and risk estimation.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 font-medium ${
                  predictionLive
                    ? "border-emerald-400/35 bg-emerald-500/10 text-emerald-300"
                    : "border-violet-400/35 bg-violet-500/10 text-violet-200"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    predictionLive ? "bg-emerald-400" : "bg-violet-300"
                  }`}
                />
                {predictionLive ? "Prediction API: Available" : "Prediction API: Pending Backend"}
              </span>
              <span className="rounded-full border border-white/10 bg-[#0A171E] px-3 py-1 text-white/65">
                {health
                  ? `Monitoring: ${health.status}`
                  : healthError
                    ? "Monitoring: Unavailable"
                    : "Monitoring: Connecting…"}
              </span>
            </div>
          </header>

          <LatestRiskEstimateCard
            prediction={latestPrediction}
            apiAvailable={predictionAvailability.enabled}
            availabilityReason={predictionAvailability.reason}
          />

          <PredictionEngineStatusPanel status={engineStatus} />

          <div className="grid grid-cols-1 items-stretch gap-6 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <PredictionHistoryPanel
                predictions={predictionHistory}
                filters={filters}
                onChangeFilters={setFilters}
                apiAvailable={predictionAvailability.enabled}
              />
            </div>
            <div className="lg:col-span-5">
              <ServiceSpecificRiskPanel
                items={serviceRiskBreakdown}
                apiAvailable={predictionAvailability.enabled}
              />
            </div>
          </div>

          <HistoricalMetricRelationshipsSection
            experiments={experiments}
            experimentsLoading={experimentsLoading}
            experimentsError={experimentsError}
            selectedExperimentId={selectedExperimentId}
            onSelectExperimentId={setSelectedExperimentId}
            selectedServiceKey={selectedServiceKey}
            onSelectServiceKey={setSelectedServiceKey}
            gatewaySamples={gatewaySamples}
            serviceSamples={serviceSamples}
            loading={metricsLoading}
            error={metricsError}
            measuredFeatures={measuredFeatures}
            measuredFeaturesError={measuredFeaturesError}
            experimentResults={experimentResults}
            resultsLoading={resultsLoading}
            resultsError={resultsError}
            onRefresh={() => {
              void refreshMetrics();
            }}
          />

          <DetailedPredictionRecordsTable
            records={predictionHistory}
            apiAvailable={predictionAvailability.enabled}
          />
        </div>
      </main>
    </div>
  );
}
