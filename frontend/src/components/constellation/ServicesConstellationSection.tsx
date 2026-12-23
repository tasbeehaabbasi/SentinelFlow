import type {
  ConstellationServiceData,
  ConstellationServiceId,
} from "../../types/constellation";
import { ServiceConstellation } from "./ServiceConstellation";

interface ServicesConstellationSectionProps {
  serviceData?: Partial<Record<ConstellationServiceId, ConstellationServiceData>>;
  onSelectService?: (destinationId: ConstellationServiceId) => void;
}

export function ServicesConstellationSection({
  serviceData,
  onSelectService,
}: ServicesConstellationSectionProps) {
  return (
    <section
      id="services"
      aria-label="SentinelFlow Service Constellation"
      className="border-b border-white/10 bg-[#071318] px-6 py-14 sm:px-10 md:px-14 lg:py-16"
    >
      <div className="mx-auto max-w-6xl">
        <div className="mb-8 flex flex-col justify-between gap-4 md:mb-10 md:flex-row md:items-end">
          <div>
            <p className="text-[11px] font-medium tracking-[0.24em] text-[#00D6FF] uppercase">
              Service Constellation
            </p>
            <h1 className="mt-2.5 text-3xl font-semibold tracking-[-0.03em] text-white sm:text-4xl">
              Five services. One gateway hub.
            </h1>
          </div>
          <p className="max-w-md text-sm leading-relaxed text-white/65">
            Select Identity, Core API, Query, Worker, or Heavy Compute to jump
            directly to its single-screen observability dashboard.
          </p>
        </div>

        <ServiceConstellation
          serviceData={serviceData}
          onSelectService={onSelectService}
        />
      </div>
    </section>
  );
}
