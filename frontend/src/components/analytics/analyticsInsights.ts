export interface SeriesInsight {
  status: "insight" | "insufficient" | "unavailable";
  text: string;
}

function average(values: number[]): number {
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

/** Compare the earlier half of a time-ordered series with the later half. */
export function trendInsight(
  values: number[],
  subject: string,
  unit: string,
): SeriesInsight {
  const finite = values.filter((value) => Number.isFinite(value));
  if (finite.length < 2) {
    return {
      status: "insufficient",
      text: `Not enough ${subject} samples to describe a change.`,
    };
  }
  const mid = Math.floor(finite.length / 2);
  const early = average(finite.slice(0, mid));
  const late = average(finite.slice(mid));
  const delta = late - early;
  const scale = Math.max(Math.abs(early), 1e-9);
  const flat = Math.abs(delta) / scale < 0.1 && Math.abs(delta) < (unit === "ms" ? 5 : 0.05);
  if (flat) {
    return {
      status: "insight",
      text: `${subject} stayed within a narrow band during the selected interval.`,
    };
  }
  const direction = delta > 0 ? "increased" : "decreased";
  return {
    status: "insight",
    text: `${subject} ${direction} during the selected interval.`,
  };
}

export interface ServicePeak {
  serviceName: string;
  value: number;
}

export function peakInsight(
  peaks: ServicePeak[],
  metricLabel: string,
  format: (value: number) => string,
): SeriesInsight {
  const ranked = peaks.filter((row) => Number.isFinite(row.value));
  if (ranked.length === 0) {
    return {
      status: "insufficient",
      text: `No ${metricLabel} samples are available for this selection.`,
    };
  }
  const top = Math.max(...ranked.map((row) => row.value));
  const names = ranked.filter((row) => row.value === top).map((row) => row.serviceName);
  if (ranked.length === 1) {
    return {
      status: "insight",
      text: `${names[0]} is the only service with ${metricLabel} samples here (${format(top)}).`,
    };
  }
  return {
    status: "insight",
    text: `${names.join(" and ")} recorded the highest ${metricLabel} (${format(top)}) among services with samples in this selection.`,
  };
}
