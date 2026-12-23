import { useState } from "react";
import { Sidebar, useSidebarSessionState } from "../components/Sidebar";
import { ServicesConstellationSection } from "../components/constellation/ServicesConstellationSection";
import { ServiceDashboardSection } from "../components/observability/ServiceDashboardSection";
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

export function ServicesPage({
  onNavigate,
  serviceData,
  onSelectService,
}: ServicesPageProps) {
  const [sidebarExpanded, toggleSidebar] = useSidebarSessionState();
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

  const handleBackToConstellation = () => {
    const el = document.getElementById("services");
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="min-h-screen bg-[#071318] text-white">
      <Sidebar
        expanded={sidebarExpanded}
        onToggleExpanded={toggleSidebar}
        activeId="services"
        onNavigateTo={onNavigate}
      />

      <main
        className={`pt-14 transition-[padding] duration-300 ease-out lg:pt-0 ${
          sidebarExpanded ? "lg:pl-[244px]" : "lg:pl-[72px]"
        }`}
      >
        {/* Minimal real backend connectivity bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-[#040E12]/90 px-6 py-2 text-[11px] sm:px-10 md:px-14">
          <div className="flex items-center gap-2 text-white/65">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                health
                  ? health.status === "healthy"
                    ? "bg-[#00D6FF]"
                    : "bg-amber-400"
                  : "bg-white/35"
              }`}
            />
            <span>
              {health
                ? `Gateway ${health.status} · Persistence ${health.components.persistence ?? "unknown"} · ${health.serviceCount} services`
                : healthError
                  ? `Backend unreachable (${healthError}) — showing honest unavailable states`
                  : "Connecting to /api/v1/health…"}
            </span>
          </div>
          {selectedServiceId && (
            <span className="text-[10px] font-medium tracking-[0.16em] text-[#00D6FF] uppercase">
              Selected: {selectedServiceId}
            </span>
          )}
        </div>

        {/* Preserved interactive 3D five-service constellation */}
        <ServicesConstellationSection
          serviceData={mergedConstellationData}
          onSelectService={handleSelectService}
        />

        {/* Five vertically stacked single-screen (1440×900) real-data service dashboards */}
        {CONSTELLATION_SERVICES.map((service) => (
          <ServiceDashboardSection
            key={service.id}
            service={service}
            telemetry={telemetry[service.id]}
            isSelected={selectedServiceId === service.id}
            onBackToConstellation={handleBackToConstellation}
            onRefresh={refresh}
            refreshing={refreshing}
          />
        ))}
      </main>
    </div>
  );
}
