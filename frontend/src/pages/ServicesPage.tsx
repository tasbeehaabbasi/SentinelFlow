import { useEffect, useRef, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { ServiceConstellation } from "../components/constellation/ServiceConstellation";
import { ServiceDashboardSection } from "../components/observability/ServiceDashboardSection";
import {
  ActionButton,
  PageHeader,
  StatusBadge,
} from "../components/ui/InnerPagePrimitives";
import { HISTORY_RANGES, useServicesObservability, type HistoryRange } from "../hooks/useServicesObservability";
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
  const [constellationOpen, setConstellationOpen] = useState(false);
  const constellationDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = constellationDialog.current;
    if (!dialog) return;
    if (constellationOpen && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    } else if (!constellationOpen && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [constellationOpen]);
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
    } else if (typeof window !== "undefined") {
      const param = new URLSearchParams(window.location.search).get("service");
      setSelectedServiceId(isServiceId(param) ? param : "identity");
    }
  }, [selectedService]);

  const { health, healthError, profiles, telemetry, constellationData, refreshing, refresh, historyRange, changeHistoryRange } =
    useServicesObservability(selectedServiceId);

  const selectedProfile =
    CONSTELLATION_SERVICES.find((s) => s.id === selectedServiceId) ??
    CONSTELLATION_SERVICES[0];
  const persistedProfile = profiles.find((profile) =>
    profile.id === selectedProfile.backendServiceId && profile.key === selectedProfile.id);
  const activeService = persistedProfile ? {
    ...selectedProfile, priority: persistedProfile.priority, baselineRps: persistedProfile.configuredRpsLimit,
  } : selectedProfile;

  const handleSelectService = (id: ConstellationServiceId) => {
    setSelectedServiceId(id);
    onSelectService?.(id);
  };

  const openServiceFromConstellation = (id: ConstellationServiceId) => {
    setConstellationOpen(false);
    handleSelectService(id);
  };

  const healthTone = health
    ? health.status === "healthy"
      ? "healthy"
      : "warning"
    : healthError
      ? "danger"
      : "neutral";

  const healthLabel = health
    ? `Gateway ${health.status}${typeof health.serviceCount === "number" && Number.isInteger(health.serviceCount) && health.serviceCount >= 0 ? ` · ${health.serviceCount} services` : ""}`
    : healthError
      ? `Backend unreachable (${healthError})`
      : "Connecting to /api/v1/health…";

  return (
    <div className="service-page-shell min-h-screen bg-transparent font-['IBM_Plex_Sans',system-ui,sans-serif] text-zinc-100">
      <main className="service-page mx-auto max-w-[1180px] px-6 pt-8 pb-20">
        <section id="services" aria-label="SentinelFlow Services">
          <PageHeader
            accent
            eyebrow="01 · Services"
            title="Service health"
            description="One service at a time. Values appear once the backend is connected."
            actions={
              <>
                <StatusBadge tone={healthTone} label={healthLabel} />
                <ActionButton type="button" aria-haspopup="dialog" onClick={() => setConstellationOpen(true)}>
                  Service constellation
                </ActionButton>
                <ActionButton accent type="button" onClick={refresh} disabled={refreshing}>
                  {refreshing ? "Refreshing…" : "Refresh"}
                </ActionButton>
              </>
            }
          />

          <div className="service-toolbar mt-7 flex flex-wrap items-center justify-between gap-2">
          {/* Five rounded selector pills */}
          <div
            role="tablist"
            aria-label="Service selector"
            className="flex flex-wrap gap-2"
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
          <label className="flex items-center gap-2 font-['IBM_Plex_Mono',monospace] text-xs text-zinc-400">
            <span>Chart range</span>
            <select
              aria-label="Telemetry time range"
              value={historyRange}
              onChange={(event) => {
                const range = HISTORY_RANGES.find((option) => option.seconds === Number(event.target.value));
                if (range) changeHistoryRange(range.seconds as HistoryRange);
              }}
              className="rounded-full border border-white/25 bg-[#0a0a0c] px-3 py-2 text-white focus-visible:outline focus-visible:outline-[#DCEDFF]"
            >
              {HISTORY_RANGES.map((range) => <option key={range.seconds} value={range.seconds}>{range.label}</option>)}
            </select>
          </label>
          </div>

          <motion.div
            className="service-dashboard-motion"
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
              profileVerified={!!persistedProfile}
            />
          </motion.div>
          <dialog
            ref={constellationDialog}
            aria-labelledby="service-constellation-title"
            className="service-constellation-dialog"
            onClose={() => setConstellationOpen(false)}
            onCancel={() => setConstellationOpen(false)}
          >
            <div className="mb-4 flex items-center justify-between gap-3">
              <h2 id="service-constellation-title" className="text-xl font-medium text-white">Service constellation</h2>
              <ActionButton type="button" onClick={() => setConstellationOpen(false)}>Close</ActionButton>
            </div>
            {constellationOpen && (
              <ServiceConstellation serviceData={constellationData} onSelectService={openServiceFromConstellation} />
            )}
          </dialog>
        </section>
      </main>
    </div>
  );
}
