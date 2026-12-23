/**
 * Minimal, dependency-free SVG time-series chart for SentinelFlow observability.
 * Strictly renders real backend samples, leaves null gaps empty (never zero-fills),
 * and shows explicit empty/loading/error states.
 */
import type { MetricSample } from "../../services/observabilityApi";

export type ChartKind = "area" | "line" | "bar";

interface ObservabilityChartProps {
  title: string;
  subtitle?: string;
  unit: string;
  samples: MetricSample[];
  accessor: (sample: MetricSample) => number | null;
  kind?: ChartKind;
  color?: string;
  referenceValue?: number;
  referenceLabel?: string;
  fixedMax?: number;
  loading?: boolean;
  error?: string | null;
  emptyMessage?: string;
  valueFormatter?: (value: number) => string;
  className?: string;
}

function formatShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toISOString().slice(11, 19);
}

export function ObservabilityChart({
  title,
  subtitle,
  unit,
  samples,
  accessor,
  kind = "area",
  color = "#00D6FF",
  referenceValue,
  referenceLabel,
  fixedMax,
  loading = false,
  error = null,
  emptyMessage = "No persisted samples recorded yet.",
  valueFormatter = (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1)),
  className = "",
}: ObservabilityChartProps) {
  const points = samples.map((sample, idx) => ({
    idx,
    ts: sample.observedAt,
    value: accessor(sample),
    isStale: sample.isStale,
  }));

  const validValues = points
    .map((p) => p.value)
    .filter((v): v is number => v !== null && Number.isFinite(v));

  const latestValue = validValues.length > 0 ? validValues[validValues.length - 1] : null;
  const maxObserved = validValues.length > 0 ? Math.max(...validValues) : 0;
  const yMax =
    fixedMax ??
    Math.max(
      1,
      referenceValue ? referenceValue * 1.1 : 0,
      maxObserved * 1.18,
    );

  const vbW = 640;
  const vbH = 190;
  const padL = 44;
  const padR = 14;
  const padT = 16;
  const padB = 26;
  const plotW = vbW - padL - padR;
  const plotH = vbH - padT - padB;

  const xFor = (idx: number) => {
    if (points.length <= 1) return padL + plotW * 0.5;
    return padL + (idx / (points.length - 1)) * plotW;
  };
  const yFor = (val: number) => {
    const clamped = Math.max(0, Math.min(yMax, val));
    return padT + plotH - (clamped / yMax) * plotH;
  };

  // Build contiguous polyline segments so null values create honest gaps.
  const segments: Array<Array<{ x: number; y: number }>> = [];
  let current: Array<{ x: number; y: number }> = [];
  for (const pt of points) {
    if (pt.value === null || !Number.isFinite(pt.value)) {
      if (current.length > 0) {
        segments.push(current);
        current = [];
      }
      continue;
    }
    current.push({ x: xFor(pt.idx), y: yFor(pt.value) });
  }
  if (current.length > 0) segments.push(current);

  const firstTs = points.length > 0 ? formatShortTime(points[0].ts) : "";
  const lastTs = points.length > 0 ? formatShortTime(points[points.length - 1].ts) : "";
  const refY =
    referenceValue !== undefined && referenceValue <= yMax
      ? yFor(referenceValue)
      : null;

  const gradId = `sf-grad-${title.replace(/[^a-zA-Z0-9]/g, "")}`;

  return (
    <div
      className={`flex min-h-0 flex-col rounded-xl border border-white/10 bg-[#0A171E]/85 p-3.5 ${className}`}
    >
      <div className="mb-2 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-[13px] font-semibold tracking-[-0.01em] text-white">
            {title}
          </h3>
          {subtitle && (
            <p className="mt-0.5 truncate text-[11px] text-white/45">{subtitle}</p>
          )}
        </div>
        <div className="shrink-0 text-right">
          <span className="text-sm font-semibold tabular-nums" style={{ color }}>
            {latestValue !== null ? `${valueFormatter(latestValue)}${unit ? ` ${unit}` : ""}` : "—"}
          </span>
        </div>
      </div>

      <div className="relative flex min-h-0 flex-1 items-center justify-center rounded-lg border border-white/[0.06] bg-[#071318]/75">
        {loading ? (
          <p className="text-xs text-white/45">Loading backend telemetry…</p>
        ) : error ? (
          <div className="px-4 text-center">
            <p className="text-xs font-medium text-amber-300">Telemetry unavailable</p>
            <p className="mt-1 text-[11px] text-white/45">{error}</p>
          </div>
        ) : validValues.length === 0 ? (
          <div className="px-4 text-center">
            <p className="text-xs font-medium text-white/55">No data</p>
            <p className="mt-0.5 text-[11px] text-white/35">{emptyMessage}</p>
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${vbW} ${vbH}`}
            className="h-full w-full"
            preserveAspectRatio="none"
            role="img"
            aria-label={`${title} chart`}
          >
            <defs>
              <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={color} stopOpacity="0.28" />
                <stop offset="100%" stopColor={color} stopOpacity="0.01" />
              </linearGradient>
            </defs>

            {/* Horizontal gridlines */}
            {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
              const gy = padT + plotH * (1 - frac);
              const gv = yMax * frac;
              return (
                <g key={frac}>
                  <line
                    x1={padL}
                    x2={vbW - padR}
                    y1={gy}
                    y2={gy}
                    stroke="rgba(255,255,255,0.07)"
                    strokeWidth="1"
                  />
                  <text
                    x={padL - 6}
                    y={gy + 3.5}
                    textAnchor="end"
                    fontSize="10"
                    fill="rgba(255,255,255,0.42)"
                  >
                    {valueFormatter(gv)}
                  </text>
                </g>
              );
            })}

            {/* Optional baseline/threshold guide line */}
            {refY !== null && (
              <g>
                <line
                  x1={padL}
                  x2={vbW - padR}
                  y1={refY}
                  y2={refY}
                  stroke="rgba(0, 214, 255, 0.45)"
                  strokeWidth="1.2"
                  strokeDasharray="4 4"
                />
                {referenceLabel && (
                  <text
                    x={vbW - padR - 2}
                    y={Math.max(padT + 9, refY - 4)}
                    textAnchor="end"
                    fontSize="9.5"
                    fill="rgba(0, 214, 255, 0.85)"
                  >
                    {referenceLabel}
                  </text>
                )}
              </g>
            )}

            {/* Series geometry */}
            {kind === "bar" ? (
              points.map((pt) => {
                if (pt.value === null || !Number.isFinite(pt.value)) return null;
                const barW = Math.max(2, plotW / Math.max(12, points.length) - 2);
                const bx = xFor(pt.idx) - barW * 0.5;
                const by = yFor(pt.value);
                const bh = Math.max(1, padT + plotH - by);
                return (
                  <rect
                    key={pt.idx}
                    x={bx}
                    y={by}
                    width={barW}
                    height={bh}
                    rx="1.5"
                    fill={pt.isStale ? "rgba(251,191,36,0.65)" : color}
                    fillOpacity="0.82"
                  />
                );
              })
            ) : (
              segments.map((seg, sIdx) => {
                if (seg.length === 1) {
                  return (
                    <circle
                      key={sIdx}
                      cx={seg[0].x}
                      cy={seg[0].y}
                      r="3"
                      fill={color}
                    />
                  );
                }
                const linePath = seg
                  .map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
                  .join(" ");
                const areaPath = `${linePath} L${seg[seg.length - 1].x.toFixed(1)},${(padT + plotH).toFixed(1)} L${seg[0].x.toFixed(1)},${(padT + plotH).toFixed(1)} Z`;
                return (
                  <g key={sIdx}>
                    {kind === "area" && <path d={areaPath} fill={`url(#${gradId})`} />}
                    <path
                      d={linePath}
                      fill="none"
                      stroke={color}
                      strokeWidth="2"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                    />
                  </g>
                );
              })
            )}

            {/* Time axis edge labels */}
            {firstTs && (
              <text x={padL} y={vbH - 7} fontSize="10" fill="rgba(255,255,255,0.4)">
                {firstTs} UTC
              </text>
            )}
            {lastTs && lastTs !== firstTs && (
              <text
                x={vbW - padR}
                y={vbH - 7}
                textAnchor="end"
                fontSize="10"
                fill="rgba(255,255,255,0.4)"
              >
                {lastTs} UTC
              </text>
            )}
          </svg>
        )}
      </div>
    </div>
  );
}
