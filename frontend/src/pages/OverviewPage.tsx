import { CONSTELLATION_SERVICES } from "../types/constellation";

const PRIORITY_LABEL: Record<string, string> = {
  critical: "High",
  normal: "Normal",
  background: "Low",
};

const CONTROL_LOOP = [
  {
    name: "Observe",
    detail: "Collects CPU, latency, request rate, errors and queue depth.",
  },
  {
    name: "Predict",
    detail: "A trained classifier estimates the risk of near-term degradation.",
  },
  {
    name: "Decide",
    detail: "A separate controller proposes a bounded rate-limit change.",
  },
  {
    name: "Enforce",
    detail: "The gateway validates the proposal and applies it.",
  },
  {
    name: "Evaluate",
    detail: "Experiments compare what happened, using recorded evidence.",
  },
] as const;

export interface OverviewPageProps {
  onNavigate?: (href: string) => void;
}

export function OverviewPage({ onNavigate }: OverviewPageProps = {}) {
  return (
    <section
      id="ov"
      aria-label="SentinelFlow Overview"
      className="relative z-10 mx-auto max-w-[820px] px-6 pt-[15vh] pb-[25vh] font-['IBM_Plex_Sans',system-ui,sans-serif] text-[15px] leading-[1.6] font-light text-zinc-100"
    >
      <h1 className="m-0 mb-3 text-[30px] leading-tight font-medium tracking-[-0.02em] text-white">
        An adaptive gateway that watches, predicts and responds
      </h1>
      <p className="text-zinc-300">
        SentinelFlow is an academic prototype of an API gateway in front of five
        simulated services. It studies how rate limits and priority queueing can
        protect them from traffic bursts and sustained overload.
      </p>

      <h2 className="mt-12 mb-4 text-lg font-medium text-white">
        The control loop
      </h2>
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
        {CONTROL_LOOP.map((step) => (
          <div
            key={step.name}
            className="border border-white/15 bg-[#0a0a0ad9] p-[18px]"
          >
            <b className="mb-1.5 block font-['IBM_Plex_Mono',monospace] text-2xl font-medium text-white">
              {step.name}
            </b>
            <span className="text-sm text-zinc-300">{step.detail}</span>
          </div>
        ))}
      </div>

      <h2 className="mt-12 mb-4 text-lg font-medium text-white">
        Five services, three priorities
      </h2>
      <table className="w-full border-collapse text-left">
        <thead>
          <tr className="border-b border-white/15 text-xs font-medium text-zinc-400">
            <th className="py-2.5">Service</th>
            <th className="py-2.5">Priority</th>
            <th className="py-2.5">Starting limit</th>
          </tr>
        </thead>
        <tbody>
          {CONSTELLATION_SERVICES.map((svc) => (
            <tr key={svc.id} className="border-b border-white/15">
              <td className="py-2.5 text-white">
                {onNavigate ? (
                  <button
                    type="button"
                    onClick={() => onNavigate("/services")}
                    className="cursor-pointer border-0 bg-transparent p-0 text-left text-white hover:underline focus-visible:outline focus-visible:outline-1 focus-visible:outline-white"
                  >
                    {svc.name}
                  </button>
                ) : (
                  svc.name
                )}
              </td>
              <td className="py-2.5 text-zinc-300">
                {PRIORITY_LABEL[svc.priority] ?? svc.priority}
              </td>
              <td className="py-2.5 font-['IBM_Plex_Mono',monospace] text-zinc-200 tabular-nums">
                {svc.baselineRps} RPS
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-4 text-sm text-zinc-400">
        These limits are configurable prototype baselines, not measured capacity.
      </p>
    </section>
  );
}
