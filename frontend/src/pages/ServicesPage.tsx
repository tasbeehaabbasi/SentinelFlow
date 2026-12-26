import { useState } from "react";
import { ArrowDownRight } from "lucide-react";
import { motion } from "framer-motion";
import { ServiceDashboardSection } from "../components/observability/ServiceDashboardSection";
import {
  ActionButton,
  INNER_STAGGER_CONTAINER,
  INNER_STAGGER_ITEM,
  PageHeader,
  StatusBadge,
} from "../components/ui/InnerPagePrimitives";
import { useServicesObservability } from "../hooks/useServicesObservability";
import {
  CONSTELLATION_SERVICES,
  type ConstellationServiceData,
  type ConstellationServiceId,
} from "../types/constellation";

interface ServicesPageProps {
  onNavigate?: (href: string) => void;
  serviceData?: Partial<Record<ConstellationServiceId, ConstellationServiceData>>;
  onSelectService?: (destinationId: ConstellationServiceId) => void;
}

const PRIORITY_LABEL: Record<string, string> = {
  critical: "High",
  normal: "Normal",
  background: "Low",
};

function fmtRps(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${val.toFixed(1)} RPS`;
}

function fmtLatency(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return `${val.toFixed(0)} ms`;
}

export function ServicesPage({
  serviceData,
  onSelectService,
}: ServicesPageProps) {
  const [selectedServiceId, setSelectedServiceId] =
    useState<ConstellationServiceId | null>(null);

  const { health, healthError, telemetry, constellationData, refreshing, refresh } =
    useServicesObservability();

  const mergedConstellationData = serviceData ?? constellationData;

  const handleSelectService = (destinationId: ConstellationServiceId) => {
    setSelectedServiceId(destinationId);
    onSelectService?.(destinationId);
    const el = document.getElementById(`dashboard-${destinationId}`);
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const handleBackToTop = () => {
    const el = document.getElementById("services");
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const healthTone = health
    ? health.status === "healthy"
      ? "healthy"
      : "warning"
    : healthError
      ? "danger"
      : "neutral";

  const healthLabel = health
    ? `Gateway ${health.status} · ${health.serviceCount} services`
    : healthError
      ? `Backend unreachable (${healthError})`
      : "Connecting to /api/v1/health…";

  return (
    <div className="min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main>
        <section
          id="services"
          aria-label="SentinelFlow Services"
          className="mx-auto max-w-[1360px] px-5 pt-8 pb-14 sm:px-8 lg:px-12"
        >
          <PageHeader
            eyebrow="01 · Services"
            title="Five Simulated Services"
            description="Select any service below to scroll directly to its observability dashboard."
            actions={
              <>
                <StatusBadge tone={healthTone} label={healthLabel} />
                <ActionButton
                  type="button"
                  onClick={refresh}
                  disabled={refreshing}
                >
                  {refreshing ? "Refreshing…" : "Refresh"}
                </ActionButton>
              </>
            }
          />

          <motion.div
            variants={INNER_STAGGER_CONTAINER}
            initial="hidden"
            animate="visible"
            aria-label="Service navigation cards"
            className="mt-8 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5"
          >
            {CONSTELLATION_SERVICES.map((svc) => {
              const cardData = mergedConstellationData[svc.id];
              const isSelected = selectedServiceId === svc.id;
              const statusTone =
                cardData?.status === "healthy"
                  ? "healthy"
                  : cardData?.status === "degraded"
                    ? "warning"
                    : cardData?.status === "unavailable"
                      ? "danger"
                      : "neutral";
              const statusText =
                cardData?.status === "healthy"
                  ? "Healthy"
                  : cardData?.status === "degraded"
                    ? "Degraded"
                    : cardData?.status === "unavailable"
                      ? "Unavailable"
                      : "No data";

              return (
                <motion.button
                  key={svc.id}
                  variants={INNER_STAGGER_ITEM}
                  type="button"
                  data-service-card={svc.id}
                  onClick={() => handleSelectService(svc.id)}
                  className={`group flex cursor-pointer flex-col justify-between border bg-[#0a0a0ad9] p-4 text-left transition-colors hover:border-white/50 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white ${
                    isSelected ? "border-white/65" : "border-white/15"
                  }`}
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-['IBM_Plex_Mono',monospace] text-[11px] text-zinc-400">
                        {svc.index} · {PRIORITY_LABEL[svc.priority] ?? svc.priority}
                      </span>
                      <ArrowDownRight
                        className="h-3.5 w-3.5 text-zinc-400 transition-transform group-hover:translate-x-0.5 group-hover:translate-y-0.5 group-hover:text-white"
                        aria-hidden="true"
                      />
                    </div>

                    <h2 className="mt-2.5 text-base font-medium text-white">
                      {svc.displayName}
                    </h2>
                    <p className="mt-1 text-xs leading-relaxed text-zinc-400">
                      {svc.responsibility}
                    </p>
                  </div>

                  <div className="mt-4 space-y-2 border-t border-white/10 pt-3">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-zinc-400">Baseline</span>
                      <span className="font-['IBM_Plex_Mono',monospace] text-zinc-200 tabular-nums">
                        {svc.baselineRps} RPS
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-zinc-400">Observed</span>
                      <span className="font-['IBM_Plex_Mono',monospace] text-white tabular-nums">
                        {fmtRps(cardData?.metrics.rps)} · {fmtLatency(cardData?.metrics.p95LatencyMs)}
                      </span>
                    </div>
                    <div className="pt-1">
                      <StatusBadge tone={statusTone} label={statusText} />
                    </div>
                  </div>
                </motion.button>
              );
            })}
          </motion.div>
        </section>

        {/* Five vertically stacked real-data service dashboards */}
        {CONSTELLATION_SERVICES.map((service) => (
          <ServiceDashboardSection
            key={service.id}
            service={service}
            telemetry={telemetry[service.id]}
            isSelected={selectedServiceId === service.id}
            onBackToConstellation={handleBackToTop}
            onRefresh={refresh}
            refreshing={refreshing}
          />
        ))}
      </main>
    </div>
  );
}
