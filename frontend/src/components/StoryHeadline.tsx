import { motion } from "framer-motion";

interface StoryHeadlineProps {
  eyebrow: string;
  title: string;
  description: string;
  align: "center" | "left";
}

const TRANSITION_EASE = [0.22, 1, 0.36, 1] as const;

export function StoryHeadline({
  eyebrow,
  title,
  description,
  align,
}: StoryHeadlineProps) {
  const isCentered = align === "center";

  return (
    <motion.div
      initial={{ opacity: 0, y: 18 }}
      animate={{
        opacity: 1,
        y: 0,
        transition: { duration: 0.28, ease: TRANSITION_EASE },
      }}
      exit={{
        opacity: 0,
        y: -14,
        transition: { duration: 0.18, ease: TRANSITION_EASE },
      }}
      className={`pointer-events-none absolute z-20 px-6 sm:px-10 md:px-14 ${
        isCentered
          ? "inset-0 flex flex-col items-center justify-center pt-[8vh] text-center"
          : "inset-x-0 bottom-8 flex flex-col items-start text-left sm:bottom-10 lg:bottom-10"
      }`}
    >
      <div className={isCentered ? "max-w-3xl" : "max-w-xl"}>
        <p className="mb-3 text-[11px] font-medium tracking-[0.24em] text-[#00D6FF] uppercase">
          {eyebrow}
        </p>
        <h1 className="text-3xl leading-[1.05] font-semibold tracking-[-0.035em] text-white sm:text-5xl lg:text-[3.5rem]">
          {title}
        </h1>
        <p
          className={`mt-3.5 text-sm leading-relaxed text-white/65 sm:text-base ${
            isCentered ? "mx-auto max-w-xl" : "max-w-md"
          }`}
        >
          {description}
        </p>
      </div>
    </motion.div>
  );
}
