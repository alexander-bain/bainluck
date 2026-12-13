"use client";

// The two charts at the end: points card by card, and each player's chance of
// winning card by card. Asked for in playtesting ("like fantasy football").
//
// Drawn as plain SVG. Every line is named at its right-hand end, so the chart
// reads without relying on color, and a line for a house player is dashed.

export interface ChartSeries {
  name: string;
  values: number[];
  /** A Tailwind text color class; the line and its label take `currentColor`. */
  color: string;
  dashed: boolean;
}

interface LineChartProps {
  title: string;
  note?: string;
  series: ChartSeries[];
  yMax: number;
  /** Turns a y value into its axis label. */
  yLabel: (value: number) => string;
  /** How many cards are in a step. A thin line is drawn where each step ends. */
  roundAt: number;
  /** Optional x-axis tick indices (defaults to start, step boundaries, and last card). */
  xTicks?: number[];
  /** Optional formatter for each x-axis tick index. */
  xLabel?: (index: number) => string;
}

const W = 340;
const H = 200;
const LABEL_GAP = 12;
const LEFT = 34;
const INLINE_RIGHT = 248;
const EXPANDED_RIGHT = 322;
const TOP = 14;
const BOTTOM = 166;
const INLINE_LABEL_MAX_CHARS = 11;

export function LineChart({ title, note, series, yMax, yLabel, roundAt, xTicks, xLabel }: LineChartProps) {
  const hasLongName = series.some((s) => s.name.length > INLINE_LABEL_MAX_CHARS);
  const right = hasLongName ? EXPANDED_RIGHT : INLINE_RIGHT;
  const steps = Math.max(1, ...series.map((s) => s.values.length - 1));
  const x = (i: number) => LEFT + ((right - LEFT) * i) / steps;
  const y = (v: number) => BOTTOM - ((BOTTOM - TOP) * Math.max(0, Math.min(yMax, v))) / yMax;

  // Labels at the right-hand end when all names fit inline, nudged apart so no two overlap.
  const ends = series
    .map((s, index) => ({ index, at: y(s.values[s.values.length - 1] ?? 0) }))
    .sort((a, b) => a.at - b.at);
  for (let i = 1; i < ends.length; i += 1) {
    if (ends[i].at - ends[i - 1].at < LABEL_GAP) ends[i].at = ends[i - 1].at + LABEL_GAP;
  }
  for (let i = ends.length - 1; i >= 0; i -= 1) {
    const limit = i === ends.length - 1 ? BOTTOM + 4 : ends[i + 1].at - LABEL_GAP;
    if (ends[i].at > limit) ends[i].at = limit;
  }
  const labelAt = new Map(ends.map((e) => [e.index, e.at]));

  const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => f * yMax);
  // Where each step ends, short of the last card.
  const stepEnds: number[] = [];
  for (let v = roundAt; roundAt > 0 && v < steps; v += roundAt) stepEnds.push(v);

  return (
    <figure className="rounded-3xl border-2 border-surface-border bg-surface-card p-3">
      <figcaption className="px-1 text-sm font-black text-text-primary">{title}</figcaption>
      {note && <p className="px-1 text-sm text-text-secondary">{note}</p>}
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-1 h-auto w-full" role="img" aria-label={title}>
        {grid.map((v) => (
          <g key={v} className="text-text-muted">
            <line x1={LEFT} x2={right} y1={y(v)} y2={y(v)} stroke="currentColor" strokeWidth={0.5} strokeDasharray="2 3" />
            <text x={LEFT - 5} y={y(v) + 3} textAnchor="end" fontSize={9} fill="currentColor">
              {yLabel(v)}
            </text>
          </g>
        ))}
        <g className="text-text-secondary">
          {(xTicks ?? [0, ...stepEnds, steps])
            .filter((v, i, all) => v >= 0 && v <= steps && all.indexOf(v) === i)
            .map((card) => (
              <text key={card} x={x(card)} y={H - 8} textAnchor="middle" fontSize={9} fill="currentColor">
                {xLabel ? xLabel(card) : card === 0 ? "start" : `card ${card}`}
              </text>
            ))}
          {stepEnds.map((v) => (
            <line key={v} x1={x(v)} x2={x(v)} y1={TOP} y2={BOTTOM} stroke="currentColor" strokeWidth={0.5} />
          ))}
        </g>
        {series.map((s, index) => (
          <g key={s.name} className={s.color}>
            <polyline
              fill="none"
              stroke="currentColor"
              strokeWidth={2.5}
              strokeLinejoin="round"
              strokeLinecap="round"
              strokeDasharray={s.dashed ? "5 4" : undefined}
              points={s.values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")}
            />
            <circle cx={x(s.values.length - 1)} cy={y(s.values[s.values.length - 1] ?? 0)} r={3} fill="currentColor" />
            {!hasLongName && (
              <text x={right + 8} y={(labelAt.get(index) ?? 0) + 3} fontSize={10} fontWeight={700} fill="currentColor">
                {s.name} {yLabel(s.values[s.values.length - 1] ?? 0)}
              </text>
            )}
          </g>
        ))}
      </svg>
      {hasLongName && (
        <ul
          className="mt-2 flex flex-wrap gap-x-3 gap-y-1 px-1 text-xs font-bold"
          data-testid="chart-legend"
        >
          {series.map((s) => (
            <li key={s.name} className={`flex min-w-0 items-center gap-1.5 ${s.color}`}>
              <span
                aria-hidden="true"
                className={`inline-block w-3 shrink-0 border-t-2 border-current ${s.dashed ? "border-dashed" : ""}`}
              />
              <span className="[overflow-wrap:anywhere] text-text-primary">
                {s.name} {yLabel(s.values[s.values.length - 1] ?? 0)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </figure>
  );
}
