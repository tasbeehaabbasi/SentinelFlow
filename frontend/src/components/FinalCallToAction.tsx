import { ArrowRight } from "lucide-react";
import { motion } from "framer-motion";

interface FinalCallToActionProps {
  onExplore: () => void;
}

const TRANSITION_EASE = [0.22, 1, 0.36, 1] as const;

export function FinalCallToAction({ onExplore }: FinalCallToActionProps) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 18 }}
      animate={{
        opacity: 1,
        y: 0,
        transition: { duration: 0.3, ease: TRANSITION_EASE },
      }}
      exit={{
        opacity: 0,
        y: -14,
        transition: { duration: 0.18, ease: TRANSITION_EASE },
      }}
      className="pointer-events-auto absolute inset-0 z-20 flex flex-col justify-between px-6 pt-20 pb-10 sm:px-10 sm:pt-12 sm:pb-10 md:px-14"
    >
      {/* Upper editorial headline leaving the reassembled sphere unobstructed */}
      <div className="mx-auto max-w-3xl text-center">
        <p className="mb-3 text-[11px] font-medium tracking-[0.24em] text-[#00D6FF] uppercase">
          SentinelFlow Gateway
        </p>
        <h2 className="text-3xl leading-[1.05] font-semibold tracking-[-0.035em] text-white sm:text-5xl lg:text-[3.5rem]">
          Control complexity. Enable intelligence.
        </h2>
      </div>

      {/* Lower supporting statement and primary CTA */}
      <div className="mx-auto flex max-w-2xl flex-col items-center text-center">
        <p className="text-sm leading-relaxed text-white/65 sm:text-base">
          SentinelFlow brings intelligent traffic management, predictive infrastructure,
          and real-time visibility together.
        </p>
        <button
          type="button"
          onClick={onExplore}
          className="group mt-6 inline-flex items-center gap-2.5 rounded-full border border-[#00D6FF]/40 bg-[#0050FF] px-7 py-3.5 text-sm font-medium tracking-[-0.01em] text-white transition-all duration-200 hover:border-[#00D6FF] hover:bg-[#0050FF]/90 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#00D6FF]"
        >
          <span>Explore SentinelFlow</span>
          <ArrowRight className="h-4 w-4 transition-transform duration-200 group-hover:translate-x-0.5" />
        </button>
      </div>
    </motion.div>
  );
}
