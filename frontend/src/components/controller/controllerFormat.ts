const ACTION_LABELS: Record<string, string> = {
  reduce: "Reduce",
  hold: "Hold",
  increase: "Increase",
  recover: "Recover",
};

export function formatAction(action: string | null | undefined): string {
  if (!action) return "—";
  return ACTION_LABELS[action.toLowerCase()] ?? action.replaceAll("_", " ");
}

export function formatRate(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const rendered = Number.isInteger(value) ? String(value) : value.toFixed(1);
  return `${rendered} RPS`;
}

export function formatMetric(value: number | null | undefined, digits: number, suffix = ""): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const rendered = Number.isInteger(value) && digits === 0 ? String(value) : value.toFixed(digits);
  return suffix ? `${rendered} ${suffix}` : rendered;
}

export function formatUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return `${date.toISOString().slice(0, 10)} ${date.toISOString().slice(11, 19)} UTC`;
}

export function formatSeconds(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(0)}s`;
}
