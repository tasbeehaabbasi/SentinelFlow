import { PageHeader, StatusBadge } from "../components/ui/InnerPagePrimitives";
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

export function PredictionsPage(_props: PredictionsPageProps = {}) {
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
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main>
        <div className="mx-auto max-w-[1440px] space-y-6 px-4 pt-6 pb-8 sm:px-6 lg:px-8">
          <PageHeader
            eyebrow="03 · Predictions"
            title="Predictive Intelligence"
            description="ML-powered degradation forecasting and risk estimation."
            actions={
              <>
                <StatusBadge
                  tone={predictionLive ? "healthy" : "neutral"}
                  label={predictionLive ? "Prediction API: Available" : "Prediction API: Pending Backend"}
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
