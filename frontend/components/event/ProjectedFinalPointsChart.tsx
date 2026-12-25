'use client';

/**
 * #10239 — each team's projected final points, drawn apart from the points it
 * has actually scored.
 *
 * A secondary module. The win probability stays the page's headline; this
 * renders NOTHING (no title, no empty frame) when the game cannot be drawn
 * honestly: an unsupported sport, an unnamed source, or no valid pair. Every
 * rule about what counts as a reading lives in `lib/projectedFinalPointsSeries`.
 * This file only draws what that module returns.
 *
 * #10539 (Alex, on 14781135): one chart, read at a glance. The full timeline
 * and its latest (or last) valid projection are the whole view. The old
 * "step through" slider is gone and nothing replaces it; the readout above
 * the plot carries both quantities and the recorded time as text. The plot is
 * taller, the source sits in "How to read this" instead of an unexplained
 * name in the heading, and the game's evidenced period boundaries are marked
 * where they were observed.
 */

import { Fragment, useMemo } from "react";
import { format } from "date-fns";
import { withReaderZone } from "@/lib/readerClock";
import { teamShortNames } from "@/lib/teamShortName";
import {
  buildProjectedFinalPointsSeries,
  projectedFinalPointsLeague,
  type ActualStep,
  type ForecastPoint,
  type ProjectedFinalPointsInput,
  type ProjectedFinalPointsSeries,
  type ProjectedFinalPointsUnsupported,
} from "@/lib/projectedFinalPointsSeries";
import {
  anchorPeriodLabels,
  collapseDuplicateTransitions,
  isEstimatedBoundary,
  PERIOD_LABEL_ROW_HEIGHT_PX,
  periodBoundaryChipLabel,
  placePeriodLabels,
  type PeriodBoundary,
} from "@/lib/periodMarkers";

export interface ProjectedFinalPointsChartProps {
  input: ProjectedFinalPointsInput;
  homeTeam: string;
  awayTeam: string;
  homeColor?: string | null;
  awayColor?: string | null;
  awaySecondaryColor?: string | null;
  /**
   * The game's final score as the page's hero prints it, or null when the page has none it would
   * show. It is the only thing that lets the last recorded score be called final. It is printed in
   * the readout, never drawn as a step or given a time.
   */
  finalScore?: { home: number; away: number } | null;
  /**
   * #10573 — the pair the page's hero prints as `Projected final`, or null when it prints none.
   * Before the final it is the headline here too: one game gets one projected final, the pair the
   * hero and the margin and points maps already share (#8922, #9034). The lines stay this one
   * sportsbook's, so the headline can sit a point or two off the end of a line, never beside a
   * second printed scoreline. After the final there is no projection to share (#5078).
   */
  projectedFinal?: { home: number; away: number } | null;
  /**
   * The page's evidenced period boundaries (`derivePeriodBoundaries`). Only
   * observed ones inside the drawn span are marked; see `drawnPeriodMarkers`.
   */
  periodBoundaries?: PeriodBoundary[];
}

const W = 1000;
const H = 300;
const LEFT = 64;
const RIGHT = 990;
const TOP = 16;
// #10539: the gutter below the plot holds only the gap marks (BOTTOM+4..+12). The plot stretches
// to its box, so a wider gutter grew into an empty strip above the time labels once the box got taller.
const BOTTOM = 284;

export function formatProjectionTime(t: number): string {
  return withReaderZone(format(new Date(t), "h:mm a"), new Date(t));
}

// #10547 / #9483 — the team-line pair now lives in `lib/teamLineStrokes.ts`, so the
// event page's win-probability lines and game-story cards decide colours the same way.
import { projectedTeamStrokes } from "@/lib/teamLineStrokes";
export { LINE_RESCUE_COLORS, MIN_LINE_PAIR_DISTANCE, projectedTeamStrokes } from "@/lib/teamLineStrokes";

function points(value: number): string {
  return value.toFixed(1);
}

function stepPath(
  seg: ForecastPoint[],
  key: "home" | "away",
  x: (t: number) => number,
  y: (v: number) => number,
): string {
  let d = `M${x(seg[0].at).toFixed(1)},${y(seg[0][key]).toFixed(1)}`;
  for (let i = 1; i < seg.length; i++) {
    d += ` H${x(seg[i].at).toFixed(1)} V${y(seg[i][key]).toFixed(1)}`;
  }
  return d + ` H${x(seg[seg.length - 1].holdEnd).toFixed(1)}`;
}

function actualPath(
  steps: ActualStep[],
  key: "home" | "away",
  end: number,
  x: (t: number) => number,
  y: (v: number) => number,
): string {
  let d = `M${x(steps[0].at).toFixed(1)},${y(steps[0][key]).toFixed(1)}`;
  for (let i = 1; i < steps.length; i++) {
    d += ` H${x(steps[i].at).toFixed(1)} V${y(steps[i][key]).toFixed(1)}`;
  }
  return d + ` H${x(end).toFixed(1)}`;
}

function readingLabel(series: ProjectedFinalPointsSeries): string {
  if (series.phase === "after") return "Last projection before the final";
  return "Projected final";
}

/** How much a marker's time says about the period's start, in a reader's words. */
/**
 * A period chip as a screen reader should say it: "Q2" and "1H" are otherwise
 * read as letters. Any other chip is spoken as drawn.
 */
export function spokenPeriodLabel(label: string): string {
  const ordinal = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] ?? "th"}`;
  const end = label.startsWith("/");
  const chip = end ? label.slice(1) : label;
  let spoken = chip;
  const q = chip.match(/^Q(\d+)$/);
  const h = chip.match(/^(\d+)H$/);
  const ot = chip.match(/^OT(\d+)$/);
  if (chip === "HT") spoken = "Halftime";
  else if (chip === "OT") spoken = "Overtime";
  else if (ot && Number(ot[1]) > 0) spoken = `${ordinal(Number(ot[1]))} overtime`;
  else if (q && Number(q[1]) > 0) spoken = `${ordinal(Number(q[1]))} quarter`;
  else if (h && Number(h[1]) > 0) spoken = `${ordinal(Number(h[1]))} half`;
  return end ? `End of ${spoken === chip ? chip : spoken.charAt(0).toLowerCase() + spoken.slice(1)}` : spoken;
}

function markerTiming(b: PeriodBoundary): string {
  if (b.precision === "boundary_observed") return "began";
  if (b.precision === "first_score") return "first score";
  // Every client-derived boundary, and a provenance-less one, is a first observed state.
  return "first seen in progress";
}

/**
 * The period boundaries this chart marks, laid out by the page's shared label
 * rules (#888: one implementation, every chart). Only a boundary an instrument
 * OBSERVED, inside the drawn span, at its own timestamp: an `estimated` one is
 * arithmetic on the schedule and is left off rather than drawn as timing. No
 * marker before the game (a scheduled page draws forecasts only), none after
 * `end` (so nothing later than now on a live game), and the span is never
 * stretched to reach one. A missing boundary is a missing marker.
 */
export function drawnPeriodMarkers(
  series: ProjectedFinalPointsSeries | ProjectedFinalPointsUnsupported,
  boundaries: PeriodBoundary[] | null | undefined,
) {
  if (!series.supported || series.phase === "before" || !boundaries?.length) return [];
  const span = Math.max(1, series.end - series.start);
  const inSpan = boundaries
    .filter((b) => !isEstimatedBoundary(b))
    .map((b) => ({ b, t: Date.parse(b.timestamp) }))
    .filter(({ t }) => Number.isFinite(t) && t >= series.start && t <= series.end)
    .sort((a, z) => a.t - z.t)
    .map(({ b }) => b);
  // The time axis here is linear, so the time-span form of the shared spacing rule is the painted one.
  return anchorPeriodLabels(placePeriodLabels(collapseDuplicateTransitions(inSpan), span), span, series.end);
}

export default function ProjectedFinalPointsChart({
  input,
  homeTeam,
  awayTeam,
  homeColor,
  awayColor,
  awaySecondaryColor,
  finalScore = null,
  projectedFinal = null,
  periodBoundaries,
}: ProjectedFinalPointsChartProps) {
  const full = useMemo(() => buildProjectedFinalPointsSeries(input), [input]);
  const markers = useMemo(() => drawnPeriodMarkers(full, periodBoundaries), [full, periodBoundaries]);
  if (!full.supported) return null;
  // The league's own period word: men's college basketball plays halves, never quarters.
  const firstPeriodWord = projectedFinalPointsLeague(input.sportKey)?.firstPeriod === "1H" ? "half" : "quarter";

  const { home: homeStroke, away: awayStroke } = projectedTeamStrokes(homeColor, awayColor, awaySecondaryColor);
  const shortNames = teamShortNames({ name: homeTeam }, { name: awayTeam }, input.sportKey);
  const span = Math.max(1, full.end - full.start);
  const ySpan = Math.max(1, full.yMax - full.yMin);
  const x = (t: number) => LEFT + ((Math.min(Math.max(t, full.start), full.end) - full.start) / span) * (RIGHT - LEFT);
  const y = (v: number) => BOTTOM - ((v - full.yMin) / ySpan) * (BOTTOM - TOP);

  const reading = full.latest;
  const actual = full.latestActual;
  const after = full.phase === "after";
  const showActual = full.phase !== "before";
  // #10573: the page's one projected final, printed exactly as the hero prints it (whole numbers).
  const pagePair = after ? null : projectedFinal;
  // Before the score floor there is no actual line, so the legend does not name one.
  const actualDrawn = showActual && full.actualSteps.length > 0;
  // The last recorded score is the final only when it equals the page's own final. A completion
  // timestamp does not make an earlier observation final: a game whose last recorded row is 26–7
  // (before the extra point) still ended 27–7.
  const recordedIsFinal =
    !!finalScore && !!actual && actual.home === finalScore.home && actual.away === finalScore.away;
  const showFinalApart = after && !!finalScore && !recordedIsFinal;
  const markerRows = markers.reduce((n, m) => Math.max(n, m.labelRow + 1), 0);
  const forecastReadingCount = full.segments.reduce((n, seg) => n + seg.length, 0);
  const showChartFrame = forecastReadingCount >= 2;
  const multiDaySpan =
    format(new Date(full.start), "yyyy-MM-dd") !== format(new Date(full.end), "yyyy-MM-dd");
  const formatAxisTime = (t: number) =>
    format(new Date(t), multiDaySpan ? "MMM d, h:mm a" : "h:mm a");

  return (
    <section
      className="rounded-xl border border-surface-border bg-surface-card p-4"
      aria-labelledby="projected-final-points-title"
      data-projected-final-points={full.phase}
    >
      <h3 id="projected-final-points-title" className="text-base font-semibold text-text-primary">
        Projected final score
      </h3>

      <div className="mt-3 grid grid-cols-2 gap-3" aria-live="polite" data-testid="projected-reading">
        {([
          ["home", shortNames.home, homeStroke],
          ["away", shortNames.away, awayStroke],
        ] as const).map(([key, name, stroke]) => (
          <div key={key} data-side={key}>
            <div className="flex items-center gap-1.5 text-sm font-medium" style={{ color: stroke }}>
              {/* The key: this team's line, beside its name. */}
              <span
                aria-hidden="true"
                data-team-key={key}
                className="h-[3px] w-3 shrink-0 rounded-full"
                style={{ backgroundColor: stroke }}
              />
              <span className="min-w-0 truncate">{name}</span>
            </div>
            <div className="text-2xl font-semibold tabular-nums text-text-primary">
              {pagePair ? pagePair[key] : points(reading[key])}
            </div>
            {/* Only a recorded score is printed. Without one there is no "— final" placeholder:
                a dash beside "final" reads as a result nobody recorded. */}
            {showActual && actual && (
              <div className="text-sm tabular-nums text-text-primary" data-actual={key}>
                {actual[key]} {!after ? "scored" : recordedIsFinal ? "final" : "last recorded"}
              </div>
            )}
            {showFinalApart && finalScore && (
              <div className="text-sm tabular-nums text-text-primary" data-final={key}>
                {finalScore[key]} final
              </div>
            )}
          </div>
        ))}
      </div>

      <p className="mt-2 text-xs text-text-secondary" data-testid="projected-stamp">
        {/* The recorded time and the gap note describe this sportsbook's line, not the page's pair. */}
        {pagePair ? readingLabel(full) : `${readingLabel(full)} · recorded ${formatProjectionTime(reading.at)}`}
        {!pagePair && full.latestIntervalUnavailable && (
          <>
            <br />
            No usable projection since then
          </>
        )}
      </p>

      {showChartFrame && (
        <>
          {/* The marker labels get their own rows above the plot: the plot stretches to its box, and
              text inside it would stretch with it. Positions are the plot's own x, as percentages. */}
          {markerRows > 0 && (
            <div
              className="relative mt-3"
              style={{ height: markerRows * PERIOD_LABEL_ROW_HEIGHT_PX }}
              aria-hidden="true"
              data-testid="projected-period-labels"
            >
              {markers.map((m) => (
                <span
                  key={`label-${m.timestamp}`}
                  data-period-label={m.label}
                  className={`absolute whitespace-nowrap text-[10px] font-semibold leading-[13px] text-text-secondary ${
                    m.labelPosition === "insideTopRight" ? "-translate-x-full pr-0.5" : "pl-0.5"
                  }`}
                  style={{ left: `${(x(Date.parse(m.timestamp)) / W) * 100}%`, top: m.labelRow * PERIOD_LABEL_ROW_HEIGHT_PX }}
                >
                  {periodBoundaryChipLabel(m)}
                </span>
              ))}
            </div>
          )}
          <div className={`relative h-64 sm:h-80 ${markerRows > 0 ? "mt-0.5" : "mt-3"}`} data-testid="projected-plot">
          {full.yTicks.map((v) => (
            <span
              key={`tick-${v}`}
              aria-hidden="true"
              className="absolute left-0 -translate-y-1/2 text-xs tabular-nums text-text-secondary"
              style={{ top: `${(y(v) / H) * 100}%` }}
            >
              {v}
            </span>
          ))}
          <svg
            className="absolute inset-0 h-full w-full"
            viewBox={`0 0 ${W} ${H}`}
            preserveAspectRatio="none"
            role="img"
            aria-label={`Projected final score for ${homeTeam} and ${awayTeam}, with the actual score as a quieter dashed step line. Gaps are missing or unusable readings and are not joined.`}
          >
            {full.yTicks.map((v) => (
              <line
                key={v}
                x1={LEFT}
                x2={RIGHT}
                y1={y(v)}
                y2={y(v)}
                stroke="var(--surface-border)"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {markers.map((m) => (
              <line
                key={`period-${m.timestamp}`}
                data-period-marker={m.label}
                x1={x(Date.parse(m.timestamp))}
                x2={x(Date.parse(m.timestamp))}
                y1={TOP}
                y2={BOTTOM}
                stroke="var(--text-muted)"
                strokeWidth={1}
                strokeDasharray="4 4"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {actualDrawn &&
              ([
                ["home", homeStroke],
                ["away", awayStroke],
              ] as const).map(([key, stroke]) => (
                <path
                  key={`actual-${key}`}
                  data-series={`actual-${key}`}
                  d={actualPath(full.actualSteps, key, full.end, x, y)}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={2.5}
                  strokeDasharray="6 5"
                  strokeOpacity={0.75}
                  vectorEffect="non-scaling-stroke"
                />
              ))}
            {([
                ["home", homeStroke],
                ["away", awayStroke],
              ] as const).map(([key, stroke]) =>
                full.segments.map((seg, i) =>
                  seg.length === 1 && seg[0].holdEnd === seg[0].at ? (
                    // A round-capped stroke, not a circle: the plot stretches to its
                    // box, and a circle would stretch with it into an ellipse.
                    <path
                      key={`${key}-${i}`}
                      data-series={`forecast-${key}`}
                      data-single-point="true"
                      d={`M${x(seg[0].at).toFixed(1)},${y(seg[0][key]).toFixed(1)} h0.01`}
                      stroke={stroke}
                      strokeWidth={8}
                      strokeLinecap="round"
                      vectorEffect="non-scaling-stroke"
                    />
                  ) : (
                    <Fragment key={`${key}-${i}`}>
                      <path
                        data-series={`forecast-${key}`}
                        d={stepPath(seg, key, x, y)}
                        fill="none"
                        stroke={stroke}
                        strokeWidth={3}
                        vectorEffect="non-scaling-stroke"
                      />
                      {seg.map((pt, j) => (
                        <path
                          key={`${key}-${i}-pt-${j}`}
                          data-forecast-mark={key}
                          d={`M${x(pt.at).toFixed(1)},${y(pt[key]).toFixed(1)} h0.01`}
                          stroke={stroke}
                          strokeWidth={6}
                          strokeLinecap="round"
                          vectorEffect="non-scaling-stroke"
                        />
                      ))}
                    </Fragment>
                  ),
                ),
              )}
            {full.withheld.map((w) => (
              <line
                key={`gap-${w.at}`}
                data-withheld={w.reason}
                x1={x(w.at)}
                x2={x(w.at)}
                y1={BOTTOM + 4}
                y2={BOTTOM + 12}
                stroke="var(--text-secondary)"
                strokeWidth={2}
                vectorEffect="non-scaling-stroke"
              />
            ))}
          </svg>
          </div>
          <div className="flex justify-between pl-6 text-xs text-text-secondary" aria-hidden="true">
            <span>{formatAxisTime(full.start)}</span>
            <span>{withReaderZone(formatAxisTime(full.end), new Date(full.end))}</span>
          </div>

          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-secondary">
            <span>━ Projected final</span>
            {actualDrawn && <span>┅ Actual score</span>}
            <span>Gaps are not joined</span>
          </div>

          {markers.length > 0 && (
            <p className="sr-only" data-testid="projected-period-markers-text">
              Game state marked on the chart:{" "}
              {markers.map((m) => `${spokenPeriodLabel(m.label)} ${markerTiming(m)} ${formatProjectionTime(Date.parse(m.timestamp))}`).join(", ")}.
            </p>
          )}
        </>
      )}

      <details className="mt-3 text-xs text-text-secondary">
        <summary className="cursor-pointer">How to read this</summary>
        {pagePair && (
          <p className="mt-1" data-testid="projected-page-pair">
            The numbers above are this page&apos;s projected final, the same as at the top of the page.
            {showChartFrame ? " The lines show how one sportsbook's projection moved." : ""}
          </p>
        )}
        <p className="mt-1" data-testid="projected-source">
          Projection source: {full.sourceName}. Estimated from that one sportsbook&apos;s expected winning margin and total
          points for the full game, recorded together, which imply a final score for each team. It is not the Bain Luck probability above and not an
          average of sources.
        </p>
        {showChartFrame && (
          <p className="mt-1">
            The solid lines are the projections; the dashed steps are the score so far. A break in a line means that reading
            was missing or could not be right, such as a projection below points already scored. The last projection is never
            joined to the final score.
            {markers.length > 0 &&
              ` The thin vertical rules mark each ${firstPeriodWord}, halftime or overtime where it was first seen in progress, which can be a little after it began.`}
          </p>
        )}
      </details>
    </section>
  );
}
