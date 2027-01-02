import { ArrowUpRight } from "lucide-react";
import { ActionButton } from "../components/ui/InnerPagePrimitives";

export interface OverviewPageProps {
  onNavigate?: (href: string) => void;
  active?: boolean;
  ready?: boolean;
}

export function OverviewPage({ onNavigate, ready = true }: OverviewPageProps = {}) {
  const revealClass = ready
    ? "opacity-100 translate-y-0"
    : "opacity-0 translate-y-3 pointer-events-none";

  return (
    <div
      id="ov"
      aria-label="SentinelFlow Overview"
      className="pointer-events-none relative z-20 flex h-[100dvh] w-full flex-col overflow-hidden px-6 font-['Manrope',system-ui,sans-serif] text-[#F1F2F3] sm:px-12 lg:px-16"
    >
      {/* Top header with intentional breathing room */}
      <nav
        aria-label="Homepage navigation"
        className={`pointer-events-auto flex items-center justify-between pt-10 pb-2 transition-all duration-700 ease-out ${revealClass}`}
      >
        {/* Seamless SentinelFlow wordmark (no dot) with custom orbital flow O */}
        <div
          aria-label="SentinelFlow"
          className="inline-flex items-baseline font-['Bricolage_Grotesque',sans-serif] text-[19px] tracking-[-0.03em] select-none"
        >
          <span className="font-medium text-[#F1F2F3]">SentinelFl</span>
          <svg
            aria-hidden="true"
            viewBox="0 0 18 18"
            className="mx-[0.5px] h-[0.76em] w-[0.76em] translate-y-[0.04em] text-[#DCEDFF]"
            fill="none"
          >
            <circle cx="9" cy="9" r="6.8" stroke="currentColor" strokeWidth="1.5" strokeDasharray="34 9" strokeLinecap="round" />
            <circle cx="14.2" cy="5.2" r="1.4" fill="currentColor" />
          </svg>
          <span className="font-light text-[#DCEDFF]">w</span>
        </div>

        <button
          type="button"
          onClick={() => onNavigate?.("/about")}
          className="cursor-pointer border-0 bg-transparent p-0 font-['IBM_Plex_Mono',monospace] text-xs tracking-[0.12em] text-[#B2B5BA] transition-colors hover:text-[#F1F2F3] focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF]"
        >
          About
        </button>
      </nav>

      {/* Single-screen hero — left editorial typography, right free-standing 3D network */}
      <header className="grid flex-1 grid-cols-1 items-center gap-6 lg:grid-cols-12">
        <div
          className={`pointer-events-auto lg:col-span-5 transition-all duration-700 delay-150 ease-out ${revealClass}`}
        >
          <h1 className="font-['Bricolage_Grotesque',sans-serif] text-[38px] leading-[1.06] font-medium tracking-[-0.03em] text-[#F1F2F3] sm:text-[54px]">
            Intelligent
            <br />
            infrastructure,
            <br />
            built to adapt.
          </h1>
          <p className="mt-5 max-w-[38ch] text-[15px] leading-[1.6] text-[#B2B5BA]">
            Monitor services, anticipate degradation and manage API traffic
            through an adaptive gateway.
          </p>
          <div className="mt-8">
            <ActionButton
              accent
              type="button"
              onClick={() => onNavigate?.("/services")}
            >
              <span>Enter platform</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </ActionButton>
          </div>
        </div>
        {/* Right region intentionally free-standing for the existing 3D network */}
        <div className="hidden lg:col-span-7 lg:block" aria-hidden="true" />
      </header>
    </div>
  );
}
