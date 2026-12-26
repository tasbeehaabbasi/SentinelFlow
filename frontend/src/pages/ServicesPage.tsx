import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { ServiceDashboardSection } from "../components/observability/ServiceDashboardSection";
import {
  ActionButton,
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
  selectedService?: ConstellationServiceId;
}

function isServiceId(value: string | null | undefined): value is ConstellationServiceId {
  return CONSTELLATION_SERVICES.some((s) => s.id === value);
}

export function ServicesPage({
  onSelectService,
  selectedService,
}: ServicesPageProps) {
  const reduced = useReducedMotion();
  const [selectedServiceId, setSelectedServiceId] = useState<ConstellationServiceId>(() => {
    if (isServiceId(selectedService)) return selectedService;
    if (typeof window !== "undefined") {
      const param = new URLSearchParams(window.location.search).get("service");
      if (isServiceId(param)) return param;
    }
    return "identity";
  });

  useEffect(() => {
    if (isServiceId(selectedService)) {
      setSelectedServiceId(selectedService);
    }
  }, [selectedService]);

  const { health, healthError, telemetry, refreshing, refresh } =
    useServicesObservability();

  const activeService =
    CONSTELLATION_SERVICES.find((s) => s.id === selectedServiceId) ??
    CONSTELLATION_SERVICES[0];

  const handleSelectService = (id: ConstellationServiceId) => {
    setSelectedServiceId(id);
    onSelectService?.(id);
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
      <main className="mx-auto max-w-[1180px] px-6 pt-8 pb-20">
        <section id="services" aria-label="SentinelFlow Services">
          <PageHeader
            accent
            eyebrow="01 · Services"
            title="Service health"
            description="One service at a time. Values appear once the backend is connected."
            actions={
              <>
                <StatusBadge tone={healthTone} label={healthLabel} />
                <ActionButton accent type="button" onClick={refresh} disabled={refreshing}>
                  {refreshing ? "Refreshing…" : "Refresh"}
                </ActionButton>
              </>
            }
          />

          {/* Five rounded selector pills */}
          <div
            role="tablist"
            aria-label="Service selector"
            className="mt-7 flex flex-wrap gap-2"
          >
            {CONSTELLATION_SERVICES.map((svc) => {
              const isSelected = svc.id === activeService.id;
              return (
                <button
                  key={svc.id}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  data-service-pill={svc.id}
                  onClick={() => handleSelectService(svc.id)}
                  className={`cursor-pointer rounded-full border px-4 py-2 font-['IBM_Plex_Mono',monospace] text-xs transition-all focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF] ${
                    isSelected
                      ? "border-[#DCEDFF] bg-[#DCEDFF] font-medium text-black shadow-[0_0_16px_rgba(140,192,255,0.22)]"
                      : "border-white/25 bg-[#0a0a0ce6] text-white hover:border-[#DCEDFF]/55"
                  }`}
                >
                  {svc.displayName}
                </button>
              );
            })}
          </div>

          <motion.div
            key={activeService.id}
            initial={reduced ? false : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
          >
            <ServiceDashboardSection
              service={activeService}
              telemetry={telemetry[activeService.id]}
              isSelected
              onRefresh={refresh}
              refreshing={refreshing}
            />
          </motion.div>
        </section>
      </main>
    </div>
  );
}
