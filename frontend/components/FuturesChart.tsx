"use client";

import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { FuturesHistoryPoint, FuturesOutcomeHistory } from "@/lib/types";
import { archiveChartNote, archiveTooltipNote } from "@/lib/archiveHistory";
import { PartialHistoryCaption } from "@/components/PartialHistoryCaption";
import { axisTimeFormat, formatAxisTime, formatLastAxisTime } from "@/lib/chartAxisTimeLabel";
import { withReaderZone } from "@/lib/readerClock";
import { chartYTicks } from "@/lib/chartCeiling";
import { canZoomSeries, computeZoomBound, resolveYAxisMax } from "@/lib/chartZoom";
import { anchorScrollLeft, edgeOverflowFor, seriesMovementMarks } from "@/lib/chartScroll";
import { priceCadenceNote } from "@/lib/priceCadenceCopy";
import { NEVER_A_HOLE_MS, seriesFreshness } from "@/lib/seriesFreshness";
import { chartSeriesPath } from "@/lib/chartSeriesPath";
import {
  settlementResultWord,
  splitSettlementPoints,
  type SettlementResult,
} from "@/lib/chartSettlementPoints";
import { SettledMark } from "@/components/SettledOutcomeMark";
import { placeChartTooltip, tooltipMaxWidth } from "@/lib/chartTooltipPlacement";
import { combinedLinePoints } from "@/lib/combinedLinePolicy";
import {
  inFixedSeriesOrder,
  visibleChartOutcomes,
  withoutBoardNamePrefix,
} from "@/lib/futuresDetailDisplay";
import {
  SERIES_COLORS,
  SERIES_COLORS_GOLD,
  SERIES_COLORS_GREEN,
  ELIMINATED_SERIES_COLOR as ELIMINATED_COLOR,
  COMBINED_SERIES_COLOR as COMBINED_COLOR,
  assignSeriesColors,
  fixedOrderSeriesColors,
} from "@/lib/seriesColors";
import {
  AtlasChartMarkKey,
  AtlasResultWordMark,
  AtlasSelectedReadingReadout,
  AtlasSeriesReadingMarks,
  type AtlasSelectedReading,
} from "@/components/atlas/AtlasChartMarks";
import {
  ATLAS_STATE_COPY,
  formatAtlasTimestampLocal,
} from "@/components/atlas/atlasStateCopy";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

// Series palettes live in the shared registry (L2-157, census class E). This
// kernel is the flagship series surface, so its palette is the canonical one.
const DEFAULT_COLORS = SERIES_COLORS;
const GOLD_COLORS = SERIES_COLORS_GOLD;
const GREEN_COLORS = SERIES_COLORS_GREEN;

// The plot frame, in viewBox units. Module-level so the scroll anchor (#9867)
// positions movement on exactly the x axis the lines are drawn on.
const FULL_CHART_WIDTH = 800;
const MINI_CHART_WIDTH = 400;
const FULL_PADDING = { top: 20, right: 20, bottom: 40, left: 50 };
const MINI_PADDING = { top: 4, right: 4, bottom: 4, left: 4 };

export interface AtlasEndLabelEntry {
  outcomeId: number;
  text: string;
  y: number;
  pointX: number;
  color: string;
  opacity: number;
}

export interface PlacedAtlasEndLabel extends AtlasEndLabelEntry {
  labelY: number;
}

/**
 * Spread direct endpoint labels vertically without altering probability
 * coordinates (`dunhillLabels` pattern from `dunhillReading.ts`, #883 Step F5).
 */
export function spreadAtlasEndLabels(
  entries: readonly AtlasEndLabelEntry[],
  top: number,
  bottom: number,
  gap = 16,
): PlacedAtlasEndLabel[] {
  const sorted = [...entries].sort((a, b) => a.y - b.y);
  const result = sorted.map((r, i) => ({
    ...r,
    labelY: Math.max(top + i * gap, r.y),
  }));
  for (let i = 1; i < result.length; i += 1) {
    result[i].labelY = Math.max(result[i].labelY, result[i - 1].labelY + gap);
  }
  const overshoot = Math.max(
    0,
    (result[result.length - 1]?.labelY ?? bottom) - bottom,
  );
  return result.map((r) => ({
    ...r,
    labelY: Math.max(top, r.labelY - overshoot),
  }));
}

/** #10955 (327): the chart legend's "Lost" at the secondary-text contrast. */
export const LOST_LEGEND_WORD_CLASS = "[&>span]:text-text-secondary";

/**
 * #10955 (327) — the hover callout, kept inside the visible chart card.
 *
 * Rendered only while the reader hovers, so its layout effect never runs on
 * the server. It measures itself against the part of the plot that is on
 * screen (`lib/chartTooltipPlacement.ts`) and writes the result straight onto
 * the node before paint, the way `OddsChart`'s `ViewportFittedTooltipCard`
 * does, so the reader never sees it flash at the wrong edge. Where there is no
 * layout to measure, the old side rule in `style` stands. Every render, no
 * dependency array: the callout's width changes with the rows it holds.
 */
function ContainedChartTooltip({
  anchorFraction,
  scrollRef,
  svgRef,
  children,
}: {
  /** The crosshair's x as a fraction of the plot's width. */
  anchorFraction: number;
  scrollRef: React.RefObject<HTMLDivElement>;
  svgRef: React.RefObject<SVGSVGElement>;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const tip = ref.current;
    const scroller = scrollRef.current;
    const svg = svgRef.current;
    if (!tip || !scroller || !svg) return;
    const viewWidth = scroller.clientWidth;
    if (!(viewWidth > 0)) return;
    const svgWidth = svg.getBoundingClientRect().width;
    if (!(svgWidth > 0)) return;
    tip.style.maxWidth = `${tooltipMaxWidth(viewWidth)}px`;
    const tooltipWidth = tip.offsetWidth;
    if (!(tooltipWidth > 0)) return;
    const left = placeChartTooltip({
      anchorX: anchorFraction * svgWidth,
      tooltipWidth,
      viewLeft: scroller.scrollLeft,
      viewWidth,
    });
    tip.style.left = `${left}px`;
    tip.style.transform = "none";
    tip.setAttribute("data-placed", "contained");
  });
  return (
    <div
      ref={ref}
      data-testid="futures-chart-tooltip"
      className="absolute pointer-events-none z-50 w-max"
      style={{
        left: `${anchorFraction * 100}%`,
        top: 0,
        transform: anchorFraction > 0.6 ? "translateX(-105%)" : "translateX(5%)",
      }}
    >
      {children}
    </div>
  );
}

interface FuturesChartProps {
  historyData: FuturesOutcomeHistory[];
  selectedOutcomes?: Set<number>;
  onToggleOutcome?: (id: number) => void;
  mini?: boolean;
  height?: number;
  showLegend?: boolean;
  showAxes?: boolean;
  goldTheme?: boolean;
  greenTheme?: boolean;
  className?: string;
  /** Use step interpolation (hold value until next point) for sparse data */
  stepInterpolation?: boolean;
  /** Pin the y-axis to a fixed 0–100% domain: the futures/field chart never
   *  rescales to the data max — movement stays honestly proportional and charts stay
   *  comparable. L2-149 made this the NON-OPTIONAL default for the consolidated field
   *  kernel: it is opt-OUT (`fixedYAxis={false}`), not opt-in. Auto-scaling is only
   *  for the rare surface that deliberately wants it.
   *
   *  PROVENANCE (corrected #4259): this rule is **P4 of `docs/chart-design-spec.md`** —
   *  "Fixed 0–100 axis, no drama-zoom … auto-zooming the Y-axis to amplify small moves
   *  is a volatility-drama trick — an enticement pattern (no-gambling-enticements, D1)".
   *  It was cited here and in `lib/chartZoom.ts` as the "#883 blend-line principle",
   *  but #883 is the futures *page redesign* issue and says nothing about axis domains.
   *  The misattribution sent #4259 looking for a rule that was not where it was named;
   *  cite the spec, because that is the text that decides whether a zoom is allowed. */
  fixedYAxis?: boolean;
  /** #4259: this surface draws a FIELD — many outcomes, where nobody can be near
   *  100% by construction (a 60-golfer tournament's favourite is 8–15%). The axis
   *  top then steps down the #2451 ladder (10/25/50/75/100%) instead of sitting at a
   *  flat 100%, so the contenders use the plot instead of stacking on the floor.
   *
   *  This is Alex's own ruling on this exact defect — *"Fix the scale, do not smooth
   *  the line"* — which shipped for the tournament ContenderChart in #2451 and was
   *  never applied here, so #4259 is #2451 reproduced on the golf hub. Zero is always
   *  the floor, the ladder is coarse (so the axis holds still for weeks rather than
   *  amplifying every wiggle, which is what P4 forbids), and the y labels state the
   *  top — see `lib/chartCeiling.ts` for the whole argument.
   *
   *  Opt-in per call site, so a two-sided market keeps its 0–100% axis. Even when
   *  passed it is self-limiting: any field with a line above 87% lands back on the
   *  1.0 rung, and `mini` sparklines are excluded (no labels to declare a moved top). */
  fieldCeiling?: boolean;
  /** L2-135: vertical state markers giving the time axis a real sense of time —
   *  golf round boundaries (R1/R2/R3/R4), the settled-page state-marker language
   *  applied to the evolution chart. Each marker is a dashed line + top label,
   *  clipped to the chart's visible [minTime, maxTime] window. Opt-in: undefined
   *  = no markers (every non-golf surface is unaffected). Times are epoch ms. */
  timeMarkers?: { time: number; label: string }[];
  /** L2-149: per-outcome color override keyed by outcome_id. When supplied it wins
   *  over the index palette, so a caller can keep a chart's line colors in sync
   *  with an external leaderboard (EvolutionView) or with team/source colors.
   *  Outcomes absent from the map fall back to the index palette (or the
   *  eliminated grey). */
  outcomeColors?: Map<number, string>;
  /** L2-149: the currently highlighted outcome (driven by an external leaderboard
   *  hover, or by chart hover via `onHoverOutcome`). Its line is emphasized and
   *  every other line dims — the focus interaction migrated from EvolutionChart.
   *  `null`/undefined = no highlight (all lines at normal weight). */
  highlightedOutcomeId?: number | null;
  /** L2-149: fired with the top outcome under the cursor (or null on leave) so an
   *  external leaderboard can highlight in sync. Non-mini only. */
  onHoverOutcome?: (outcomeId: number | null) => void;
  /** L2-149: draw the summed probability of the displayed outcomes as a single
   *  dashed line (the "Combined" toggle migrated from EvolutionChart). Only shown
   *  when more than one outcome is displayed.
   *
   *  #8158 — ⚠️ THE CALLER OWNS THE DECISION. Adding a board's outcomes up only
   *  produces a probability when they are alternatives to one question (gotcha #23),
   *  and this component cannot tell: its `historyData` may be one market's field or
   *  a cross-source union that double-counts contenders. Before passing `true`, a
   *  caller on the single-market path must check `fieldIsOneQuestion`
   *  (`lib/combinedLinePolicy.ts`) and hide its own control when that is false. */
  showCombinedProbability?: boolean;
  /** L2-164: opt-in tap-to-zoom chip for long-horizon low-probability series
   *  (season journeys). The fixed 0–100% axis stays the DEFAULT so movement is
   *  never silently exaggerated; the chip lets the user deliberately zoom to a
   *  rounded bound computed from the series max ("Zoom 0–20%"), clearly labeled,
   *  and tap again to snap back to full scale. Only offered when the series max is
   *  low enough that the fixed axis leaves real dead space; non-mini only, so
   *  sparklines never get the affordance. Every other caller is unaffected
   *  (default off). */
  allowZoom?: boolean;
  /** #1803: the question this chart plots is CLOSED. Only affects the sparse-history
   *  empty state, which otherwise promises the reader that "prices update every 1–2
   *  hours" on a market whose prices can never move again. Opt-in and defaulted to
   *  false, so every existing caller renders exactly as before; a caller that knows
   *  it is settled (SettledPathChart, a resolved futures page) passes it. */
  settled?: boolean;
  /** With `settled`: nobody is confirmed to have won, so the empty chart says
   *  "Closed" and not "Final", and the key explains "Won" and "Lost" only when one
   *  of them is drawn. */
  winnerUnconfirmed?: boolean;
  /** #7813: the name of the board whose `<h1>` is on screen above this chart, so a
   *  series label that merely repeats it can drop the repeat (#6765's rule, applied
   *  to the legend and the hover tooltip).
   *
   *  ⚠️ THIS IS A PAGE RULE, NOT A NAME RULE, and that is why it is a prop rather
   *  than something the chart looks up. On `/futures/[id]` the board's name IS the
   *  `<h1>`, so `Korea Open: Alevtina Ibragimova vs Yeon-Woo Ku Set 1 Winner` in a
   *  legend entry wraps to two lines to say `Set 1 Winner`. On an event page the
   *  board's name is NOT on screen — `WinnerEvolutionChart`, `RaceToTitleChart`,
   *  `SettledPathChart` and `TwoSidedTimeline` draw a market the page never names —
   *  and there the prefix is the only thing telling the reader which match the line
   *  belongs to. The golf hub is the same case. So exactly one of this component's
   *  eight call sites passes this, the other seven pass nothing, and with it absent
   *  `seriesLabel` below is the identity function: their markup is byte-identical.
   *  `__tests__/components/aChartLegendStopsRepeatingTheBoard7813.test.tsx` holds
   *  both halves — the frozen no-prop legend controls and the call-site census. */
  marketName?: string | null;
  /** #10074: the caller already prints the cadence sentence above this chart (the
   *  futures page's range controls do, on a sparse board), so the empty state must
   *  not print it again. Absent everywhere else: those callers render as before. */
  cadenceNoteShown?: boolean;
  /** #10266: the board's outcomes in a fixed order (the futures page passes
   *  its market's outcome order). When given, each line's colour belongs to its
   *  outcome (`fixedOrderSeriesColors`) and the legend reads in this order, so
   *  neither moves when the range changes what the history response holds.
   *  Absent everywhere else, where those callers render as before. */
  seriesOrder?: readonly { id: number; name: string }[];
  /** #683: the full read left some older history out (`servedPartialHistory`
   *  in `lib/historyRange.ts`). One caption under the plot; the drawn points
   *  are unchanged. Absent everywhere a caller did not ask for the full range. */
  historyWithheld?: boolean;
  /** #883 Step F3 — ?atlas=1 opt-in for shared mark grammar (hollow opening,
   *  solid recorded readings, result as a word, tap any real reading for exact PT time,
   *  step line shape per decision 11-A). */
  atlas?: boolean;
  /** Whether the plotted history window includes the market's true opening reading
   *  (true on full/All range when history is not withheld; false on 24h/7d/30d windows). */
  atlasIncludesOpening?: boolean;
  /** Optional callback fired when a user taps a real reading on the chart under ?atlas=1. */
  onSelectReading?: (reading: AtlasSelectedReading | null) => void;
  /** #883 Step F5 (Decide 47: E) — optional per-outcome end-label value override
   *  (e.g. server-normalized current "%" or settled "✓ Won" / "✗ Lost") printed
   *  beside the series name at the right edge of the journey under ?atlas=1. */
  outcomeEndLabels?: Map<number, string>;
}

export function FuturesChart({
  historyData,
  selectedOutcomes,
  onToggleOutcome,
  mini = false,
  height,
  showLegend,
  showAxes,
  goldTheme = false,
  greenTheme = false,
  className,
  stepInterpolation,
  fixedYAxis = true,
  fieldCeiling = false,
  timeMarkers,
  outcomeColors,
  highlightedOutcomeId,
  onHoverOutcome,
  showCombinedProbability = false,
  allowZoom = false,
  settled = false,
  winnerUnconfirmed = false,
  marketName,
  cadenceNoteShown = false,
  seriesOrder,
  historyWithheld = false,
  atlas = false,
  atlasIncludesOpening = true,
  onSelectReading,
  outcomeEndLabels,
}: FuturesChartProps) {
  const effectiveShowLegend = showLegend ?? (!mini && !atlas);
  const effectiveShowAxes = showAxes ?? !mini;
  // Default to step lines under ?atlas=1 (NOW #11852 Decision 11-A) while preserving false for non-Atlas callers.
  const effectiveStepInterpolation = stepInterpolation ?? atlas;
  // Only mark index 0 as "Opening" when the plotted history covers the full range and is not partial/withheld.
  const effectiveAtlasIncludesOpening = atlasIncludesOpening && !historyWithheld;
  const palette = greenTheme ? GREEN_COLORS : goldTheme ? GOLD_COLORS : DEFAULT_COLORS;

  // #7813: the label a series prints in the legend and in the hover tooltip.
  //
  // The ternary is deliberate rather than leaning on `withoutBoardNamePrefix`'s
  // own no-board refusal, because that helper TRIMS the name it returns, and a
  // trim is a change: routed through it unconditionally, the seven call sites
  // that name no board would render a whitespace-padded series name differently
  // than they do today. Guarded this way the helper is never reached without a
  // board and those surfaces return the argument itself.
  //
  // The board is trimmed FIRST so the guard and the helper agree on what "no
  // board" means — `undefined`, `null`, `""` and `"   "` are one case, a page
  // with no question on screen, and not a board whose name is three spaces.
  const board = marketName?.trim();
  const seriesLabel = (name: string): string =>
    typeof name !== "string" ? "" : board ? withoutBoardNamePrefix(name, board) : name;

  // Filter to selected outcomes, or show top 5 if none selected.
  // #8016 — the rule moved to `visibleChartOutcomes` so the caption beneath this
  // chart can ask what is drawn instead of guessing from the full leg list. This
  // memo is byte-equivalent to the inline version it replaces; the chart stays
  // the authority on what is on screen.
  // #10266 — then put the drawn set in the caller's fixed order (when it gives
  // one) so the palette below is dealt the same way on every range.
  const seriesOrderIds = useMemo(() => seriesOrder?.map((o) => o.id), [seriesOrder]);
  const displayedOutcomes = useMemo(
    () => inFixedSeriesOrder(visibleChartOutcomes(historyData, selectedOutcomes), seriesOrderIds),
    [historyData, selectedOutcomes, seriesOrderIds],
  );

  // #10955 / #11158: a `bookmaker: "settlement"` point is the GRADE, not a
  // reading — its stamp is a schedule, a notice, a nudge, the clock or nothing.
  // Split it off HERE, before the domain, the point counts, freshness, the
  // combined line, the hover candidates and every path, so none of them can see
  // it; the grade rides `settlementResults` to the result marks instead. With no
  // settlement point anywhere, `plottedOutcomes` IS `displayedOutcomes`.
  const { real: plottedOutcomes, results: settlementResults } = useMemo(
    () => splitSettlementPoints(displayedOutcomes),
    [displayedOutcomes],
  );

  // #8095: the default palette gives a party line its party's colour rather than
  // whatever its sort position dealt it. The gold/green leader themes are a
  // deliberate emphasis on the frontrunner and keep their index order.
  const indexColors = useMemo(
    () =>
      palette === DEFAULT_COLORS
        ? assignSeriesColors(
            displayedOutcomes.map((o) => (typeof o?.name === "string" ? o.name : "")),
            palette,
          )
        : null,
    [displayedOutcomes, palette],
  );

  // #10266: with a fixed order, a line's colour is its outcome's, not its slot's.
  const fixedColors = useMemo(
    () =>
      palette === DEFAULT_COLORS && seriesOrder && seriesOrder.length > 0
        ? fixedOrderSeriesColors(
            displayedOutcomes.map((o) => ({ outcome_id: o.outcome_id, skip: !!o.eliminated })),
            seriesOrder,
            palette,
          )
        : null,
    [displayedOutcomes, seriesOrder, palette],
  );

  // Resolve a line color: explicit per-outcome override > eliminated grey >
  // fixed-order colour (#10266) > index palette. Centralized so lines, hover
  // dots and the legend never drift.
  const colorFor = (outcome: FuturesOutcomeHistory, idx: number): string => {
    const override = outcomeColors?.get(outcome.outcome_id);
    if (override) return override;
    if (outcome.eliminated) return ELIMINATED_COLOR;
    const fixed = fixedColors?.get(outcome.outcome_id);
    if (fixed) return fixed;
    return indexColors?.[idx] ?? palette[idx % palette.length];
  };

  // Hover tooltip state (non-mini only) — must be before any early returns
  const [hoverInfo, setHoverInfo] = useState<{
    svgX: number;
    time: number;
    values: { outcomeId: number; name: string; prob: number; color: string; point: FuturesHistoryPoint }[];
  } | null>(null);

  // L2-164: zoom state for the opt-in low-prob zoom chip — also before any
  // early returns so the hooks order is stable.
  const [zoomed, setZoomed] = useState(false);

  // #883 Step F3: selected real reading when a user taps a mark under ?atlas=1.
  const [selectedReading, setSelectedReading] = useState<AtlasSelectedReading | null>(null);
  const handleSelectReading = useCallback(
    (reading: AtlasSelectedReading | null) => {
      setSelectedReading(reading);
      onSelectReading?.(reading);
    },
    [onSelectReading],
  );

  // #3035: on a phone the plot overflows its card, and a scroll container rests
  // on its LEFT edge — the OLDEST data — so a live race opened on last week. Rest
  // it on `now` instead and fade whichever edge still hides plot; a chart you can
  // scroll but cannot tell is scrollable is half the bug. Why not just compress:
  // `lib/chartScroll.ts`, which owns both decisions as pure arithmetic.
  // These hooks sit above the displayedOutcomes early return to keep hook order
  // stable.
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [edgeOverflow, setEdgeOverflow] = useState({ left: false, right: false });

  // #10955 (327): the hover callout measures itself against the plot's visible
  // window — see `ContainedChartTooltip` above.
  const svgRef = useRef<SVGSVGElement | null>(null);

  const syncEdgeOverflow = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    setEdgeOverflow(edgeOverflowFor(el));
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (mini || !el) return;
    // Re-anchors whenever the series changes — the 1D/1W/1M/All switch filters
    // client-side and hands down a new historyData, so a range change lands on
    // "now" too rather than inheriting the previous range's scroll offset.
    // #6548: a decided question rests on the LEFT — its race is behind that
    // edge, not ahead of the right one. `settled` is in the deps because the
    // page can hydrate before resolution is known, and a chart that anchored
    // while it still believed itself live must re-anchor when it learns.
    // #9867: and "behind" is wherever its lines moved — see `anchorScrollLeft`.
    const movement = settled
      ? seriesMovementMarks(plottedOutcomes, {
          width: FULL_CHART_WIDTH,
          left: FULL_PADDING.left,
          right: FULL_PADDING.right,
        })
      : undefined;
    el.scrollLeft = anchorScrollLeft(el, { settled, movement });
    syncEdgeOverflow();
    // A rotate or resize changes clientWidth, and with it whether either edge
    // still has plot behind it.
    window.addEventListener("resize", syncEdgeOverflow);
    return () => window.removeEventListener("resize", syncEdgeOverflow);
  }, [mini, plottedOutcomes, settled, syncEdgeOverflow]);

  // #683: a full read that served nothing to draw and says it held some back
  // falls through to the too-little-to-draw state below, which says so. A
  // selection that matches none of the served lines keeps its prompt: that
  // empty chart is the reader's choice, not the server's.
  if (displayedOutcomes.length === 0 && !(historyWithheld && historyData.length === 0)) {
    if (mini) return null;
    return (
      <div className="h-48 flex items-center justify-center text-sm text-text-secondary">
        Select outcomes below to see their probability trends
      </div>
    );
  }

  // Find time range and probability range
  let minTime = Infinity;
  let maxTime = -Infinity;
  let maxProb = 0;

  for (const outcome of plottedOutcomes) {
    for (const point of outcome.history) {
      const time = new Date(point.timestamp).getTime();
      if (time < minTime) minTime = time;
      if (time > maxTime) maxTime = time;
      if (point.probability !== null && point.probability > maxProb) {
        maxProb = point.probability;
      }
    }
  }

  // Check total data points across all displayed outcomes
  const totalPoints = plottedOutcomes.reduce(
    (sum, o) => sum + o.history.filter((p) => p.probability !== null).length,
    0
  );

  if (minTime === Infinity || maxTime === -Infinity || maxTime === minTime || totalPoints < 2) {
    if (mini) return null;
    return (
      <div className="h-32 flex flex-col items-center justify-center gap-2 text-sm text-text-secondary">
        <svg className="w-5 h-5 text-text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z" />
        </svg>
        <span>Limited probability history available</span>
        {!cadenceNoteShown && (
          <span className="text-xs text-text-muted">
            {priceCadenceNote(settled, { long: true, unconfirmed: winnerUnconfirmed })}
          </span>
        )}
        {/* #683 — too few prices left to draw is exactly when the withheld
            ones matter most; the caption under the plot never got here. */}
        {historyWithheld && <PartialHistoryCaption />}
      </div>
    );
  }

  // #2961: what does this chart hold? Computed over the UNION of the displayed
  // outcomes' stamps, because that is the series the reader actually sees: a
  // hole in the union is an interval where no plotted line had a reading, which
  // is the only kind of hole the drawn chart is lying about. A plain
  // computation, not a hook — it sits below the early returns above, same as
  // `combinedPoints` and for the same reason.
  // #6542: `settled` is handed over so a decided board stops reporting how long
  // ago its last number arrived — of course it is old; the question is answered.
  // The hole warning is unaffected (see the `stale` branch in `seriesFreshness`).
  // #11929 (Alex, Nov 4 12:09 PM): no caption names a hole; see NEVER_A_HOLE_MS.
  const freshness = seriesFreshness(
    plottedOutcomes.flatMap((o) =>
      o.history.filter((p) => p.probability !== null).map((p) => p.timestamp),
    ),
    undefined,
    { settled, gapFloorMs: NEVER_A_HOLE_MS },
  );
  // #683 — a plain call beside `freshness`, over the same drawn outcomes.
  const archiveNote = archiveChartNote(plottedOutcomes);
  const hoverArchiveNote = hoverInfo
    ? archiveTooltipNote(hoverInfo.values.map((v) => v.point))
    : null;

  // L2-164: the raw series max (before any axis pinning) drives the zoom chip.
  const dataMax = maxProb;
  const zoomBound = computeZoomBound(dataMax);
  const canZoom = canZoomSeries(dataMax, allowZoom, mini);
  const isZoomed = canZoom && zoomed;
  maxProb = resolveYAxisMax({ dataMax, fixedYAxis, zoomed, allowZoom, mini, fieldCeiling });

  const chartWidth = mini ? MINI_CHART_WIDTH : FULL_CHART_WIDTH;
  const effectiveHeight = height ?? (mini ? 80 : 200);
  const padding = mini ? MINI_PADDING : FULL_PADDING;
  const innerWidth = chartWidth - padding.left - padding.right;
  const innerHeight = effectiveHeight - padding.top - padding.bottom;

  const xScale = (time: number) =>
    padding.left + ((time - minTime) / (maxTime - minTime)) * innerWidth;

  const yScale = (prob: number) =>
    padding.top + (1 - prob / maxProb) * innerHeight;

  // #7839: the y rules and their labels, chosen together so every printed
  // number sits on the line it names. Both the in-SVG grid and the pinned
  // gutter iterate THIS — two lists would be two ladders again.
  const yTicks = chartYTicks(maxProb);

  // L2-149: combined probability line — the forward-filled sum of the displayed
  // outcomes across the union of their timestamps. Only meaningful for more than
  // one outcome. Migrated from EvolutionChart's "Combined" toggle.
  //
  // #8158 — the arithmetic moved to `lib/combinedLinePolicy.ts`, and the clamp with
  // it: `Math.min(1, sum)` on a field of independent props (ten Kalshi Las Vegas
  // team-specials totalling 3.72) pinned every point to a flat, confident 100%.
  //
  // ⚠️ THIS COMPONENT DOES NOT DECIDE WHETHER THE LINE MAY BE DRAWN, and the
  // temptation to add a floor here was measured and rejected. The test is whether
  // the SERVED FIELD is alternatives to one question, and `historyData` is not
  // reliably that: on the multi-market path it is a cross-source union in which the
  // same contender appears once per source ("Buffalo Bills" 0.118 AND "Buffalo"
  // 0.115), so a floor here would strip the line off every league championship
  // chart for a duplication defect that is not this line's. The caller knows how
  // many markets it merged; this component cannot. See `fieldIsOneQuestion`.
  //
  // NOTE: a plain call (not a hook) — it lives below the early returns, so a
  // useMemo here would break the rules of hooks. The walk is O(points) and cheap.
  const combinedPoints = showCombinedProbability
    ? combinedLinePoints(plottedOutcomes)
    : null;

  // #10955 / #11158: where each graded leg's result is marked. A leg with real
  // history carries it at its OWN last real x/y — an annotation of that point,
  // never a new sample at the settlement stamp or at 0/100 on the axis. A leg
  // with no real point at all (the #6331 synthesized winner) has no y to give
  // it, so its mark sits at the real domain's right edge in the band ABOVE the
  // plot, off the probability scale, and cannot widen the domain. Two such legs
  // step left rather than stack on one pixel. A plain computation, not a hook —
  // below the early returns, like `combinedPoints`.
  const edgeX = xScale(maxTime);
  let edgeSlot = 0;
  const resultMarkSpecs: {
    outcome: FuturesOutcomeHistory;
    idx: number;
    result: SettlementResult;
    anchor: "last-observation" | "real-edge";
    x: number;
    y: number;
  }[] = [];
  displayedOutcomes.forEach((outcome, idx) => {
    const result = settlementResults.get(outcome.outcome_id);
    if (!result) return;
    const realPoints = plottedOutcomes[idx].history.filter((p) => p.probability !== null);
    const last = realPoints[realPoints.length - 1];
    if (last) {
      resultMarkSpecs.push({
        outcome,
        idx,
        result,
        anchor: "last-observation",
        x: xScale(new Date(last.timestamp).getTime()),
        y: yScale(last.probability!),
      });
    } else {
      resultMarkSpecs.push({
        outcome,
        idx,
        result,
        anchor: "real-edge",
        x: edgeX - edgeSlot++ * (mini ? 7 : 14),
        y: padding.top / 2,
      });
    }
  });

  const resultMarkByOutcomeId = new Map(
    resultMarkSpecs.map((spec) => [spec.outcome.outcome_id, spec]),
  );
  const atlasEndLabelEntries: AtlasEndLabelEntry[] = [];
  if (atlas && !mini) {
    displayedOutcomes.forEach((outcome, idx) => {
      const realPoints = plottedOutcomes[idx].history.filter(
        (p) => p.probability !== null,
      );
      const lastPoint = realPoints[realPoints.length - 1];
      const resultSpec = resultMarkByOutcomeId.get(outcome.outcome_id);
      if (!lastPoint && !resultSpec) return;

      const pointX = lastPoint
        ? xScale(new Date(lastPoint.timestamp).getTime())
        : resultSpec!.x;
      const pointY = lastPoint
        ? yScale(lastPoint.probability!)
        : resultSpec!.y;

      const overrideValue = outcomeEndLabels?.get(outcome.outcome_id);
      const settlementResult = settlementResults.get(outcome.outcome_id);
      const valueText =
        overrideValue !== undefined
          ? overrideValue
          : settlementResult === "won"
            ? ATLAS_STATE_COPY.wonWithCheck
            : settlementResult === "lost"
              ? ATLAS_STATE_COPY.lostWithCross
              : lastPoint && lastPoint.probability !== null
                ? formatProbabilityPercent(lastPoint.probability)
                : "";

      const rawName = seriesLabel(plottedOutcomes[idx].name);
      const displayName =
        rawName.length > 22
          ? `${rawName.slice(0, 21).trimEnd()}…`
          : rawName;
      const text = valueText ? `${displayName} ${valueText}` : displayName;

      const isDimmed =
        highlightedOutcomeId != null &&
        highlightedOutcomeId !== outcome.outcome_id;
      const opacity = isDimmed ? 0.35 : outcome.eliminated ? 0.45 : 1;

      const anchorY = resultSpec
        ? Math.max(padding.top + 8, pointY - 12)
        : pointY;

      atlasEndLabelEntries.push({
        outcomeId: outcome.outcome_id,
        text,
        y: anchorY,
        pointX,
        color: colorFor(outcome, idx),
        opacity,
      });
    });
  }
  const placedAtlasEndLabels =
    atlas && !mini && atlasEndLabelEntries.length > 0
      ? spreadAtlasEndLabels(
          atlasEndLabelEntries,
          padding.top + 8,
          padding.top + innerHeight - 4,
          16,
        )
      : [];

  // The legend's result word: the product's one settled vocabulary, beside the
  // name it belongs to. This is where the result is READ — the mark in the plot
  // only points at it — so overlapping end-marks never hide whose result is
  // whose. Nothing for a leg without a grade, or a grade we will not name.
  // #10955 (327): `SettledMark` draws "Lost" in `text-text-muted`, too faint on
  // the chart card's white to read as the result. Lifted to `text-text-secondary`
  // HERE only — the shared mark and its other callers keep their colour (#4040
  // owns that) — by a child selector, which outranks the mark's own class.
  // "Won" already inherits the legend's primary text, so it is left alone.
  const legendResult = (outcome: FuturesOutcomeHistory) => {
    const result = settlementResults.get(outcome.outcome_id);
    if (!result || settlementResultWord(result) === null) return null;
    return (
      <span
        data-testid="futures-chart-legend-result"
        data-result={result}
        className={result === "lost" ? LOST_LEGEND_WORD_CLASS : undefined}
      >
        <SettledMark won={result === "won"} />
      </span>
    );
  };

  // Hover handler for interactive tooltip
  function handleChartHover(e: React.MouseEvent<SVGSVGElement>) {
    const svg = e.currentTarget;
    const rect = svg.getBoundingClientRect();
    const svgX = ((e.clientX - rect.left) / rect.width) * chartWidth;
    if (svgX < padding.left || svgX > chartWidth - padding.right) {
      setHoverInfo(null);
      onHoverOutcome?.(null);
      return;
    }
    const time =
      minTime + ((svgX - padding.left) / innerWidth) * (maxTime - minTime);
    const values = displayedOutcomes
      .map((outcome, idx) => {
        let best: number | null = null;
        let bestPoint: FuturesHistoryPoint | null = null;
        let bestDist = Infinity;
        for (const pt of plottedOutcomes[idx].history) {
          if (pt.probability === null) continue;
          const d = Math.abs(new Date(pt.timestamp).getTime() - time);
          if (d < bestDist) {
            bestDist = d;
            best = pt.probability;
            bestPoint = pt;
          }
        }
        return best !== null && bestPoint !== null
          ? {
              outcomeId: outcome.outcome_id,
              // #7813: the tooltip is the legend's second printing of the same
              // labels, in a `max-w-[120px]` span, so a repeated board name
              // truncates all of a board's series to one indistinguishable string.
              name: seriesLabel(outcome.name),
              prob: best,
              color: colorFor(outcome, idx),
              // #683: which point the row reads, so the tooltip can say when it
              // is a recovered archive interval rather than a live capture.
              point: bestPoint,
            }
          : null;
      })
      .filter((v): v is NonNullable<typeof v> => v !== null)
      .sort((a, b) => b.prob - a.prob);
    setHoverInfo({ svgX, time, values });
    // Keep an external leaderboard highlighted on the top line under the cursor.
    onHoverOutcome?.(values.length > 0 ? values[0].outcomeId : null);
  }

  function handleChartLeave() {
    setHoverInfo(null);
    onHoverOutcome?.(null);
  }

  function formatTooltipTime(ts: number): string {
    const d = new Date(ts);
    const range = maxTime - minTime;
    if (range < 24 * 60 * 60 * 1000) {
      return withReaderZone(d.toLocaleTimeString("en-US", {
        hour: "numeric",
        minute: "2-digit",
      }), d);
    }
    return withReaderZone(
      d.toLocaleDateString("en-US", { month: "short", day: "numeric" }) +
      " " +
      d.toLocaleTimeString("en-US", { hour: "numeric" }),
      d
    );
  }

  return (
    <div className={`${mini ? "" : "space-y-4"} ${className ?? ""}`}>
      {atlas && !mini && (
        <div className="space-y-2">
          <AtlasChartMarkKey
            settled={(settled && !winnerUnconfirmed) || resultMarkSpecs.length > 0}
            showOpening={effectiveAtlasIncludesOpening}
          />
          <AtlasSelectedReadingReadout
            reading={
              selectedReading && !effectiveAtlasIncludesOpening && selectedReading.isOpening
                ? { ...selectedReading, isOpening: false }
                : selectedReading
            }
            onClear={() => handleSelectReading(null)}
          />
        </div>
      )}
      {/* #3035: the fades must live OUTSIDE the scrolling element. Absolutely
          positioned children of an overflow container travel with its content,
          so a fade placed inside would slide off the edge it is meant to mark. */}
      <div className={mini ? "" : "relative"}>
        <div
          ref={scrollRef}
          onScroll={mini ? undefined : syncEdgeOverflow}
          className={mini ? "" : "overflow-x-auto relative"}
        >
          {/* L2-164: tap-to-zoom chip. Fixed 0–100% is the default; the chip lets
              the user opt into a rounded low-prob zoom and snap back. Absolutely
              positioned so it never shifts the chart layout. */}
          {canZoom && (
            <button
              type="button"
              onClick={() => setZoomed((z) => !z)}
              aria-pressed={isZoomed}
              className="absolute top-0 right-0 z-20 rounded-full border border-surface-border bg-surface-card/90 px-2 py-0.5 text-[10px] font-semibold text-text-secondary backdrop-blur-sm transition-colors hover:text-text-primary"
            >
              {isZoomed ? "Full 0–100%" : `Zoom 0–${Math.round(zoomBound * 100)}%`}
            </button>
          )}
          <svg
            ref={svgRef}
            viewBox={`0 0 ${chartWidth} ${effectiveHeight}`}
            className={mini || atlas ? "w-full" : "w-full min-w-[600px]"}
            style={{
              // Honor the caller's requested height (L2-149): the old hard 250px
              // non-mini cap silently shrank taller surfaces (event-concept charts
              // ask for 260–280; EvolutionView asks for 300, or 600 fullscreen).
              maxHeight: `${effectiveHeight}px`,
              cursor: mini ? undefined : "crosshair",
            }}
            onMouseMove={mini ? undefined : handleChartHover}
            onMouseLeave={mini ? undefined : handleChartLeave}
          >
            {/* Y-axis grid lines. #7839: the rules and their labels come from
                ONE ladder, so a rule can never be drawn where its own number is
                not — see `chartYTicks`. */}
            {effectiveShowAxes &&
              yTicks.map(({ pct, label }) => (
                <g key={pct}>
                  <line
                    x1={padding.left}
                    y1={yScale(maxProb * pct)}
                    x2={chartWidth - padding.right}
                    y2={yScale(maxProb * pct)}
                    stroke="#e5e7eb"
                    strokeDasharray="4"
                  />
                  {/* #3599: MINI ONLY. On a full chart these labels are drawn
                      by the pinned gutter below instead. They used to live here
                      for every size, and here is INSIDE the scrolled SVG — so
                      #3035, which rests the initial scroll on the right so the
                      chart opens on today, carried them out of the visible
                      window and left five unlabelled gridlines. A mini chart has
                      no scroll container, so it keeps them in place. */}
                  {mini && (
                    <text
                      x={padding.left - 8}
                      y={yScale(maxProb * pct)}
                      textAnchor="end"
                      dominantBaseline="middle"
                      className="text-xs fill-charcoal"
                    >
                      {label}
                    </text>
                  )}
                </g>
              ))}

            {/* X-axis time labels */}
            {effectiveShowAxes &&
              (() => {
                const timeRange = maxTime - minTime;
                const tickCount = Math.min(
                  5,
                  Math.max(2, Math.floor(innerWidth / 150))
                );
                const ticks: number[] = [];
                for (let i = 0; i <= tickCount; i++) {
                  ticks.push(minTime + (timeRange * i) / tickCount);
                }

                /* #8135: the label shape comes from the domain's AGE as well as
                   its span. The branch that lived here picked clock-only labels
                   off `timeRange` alone, so a board whose only six readings were
                   one afternoon four weeks ago drew `1:48 PM · 4:03 PM · 6:19 PM`
                   over a caption reading "Last number 29 days ago". The rule and
                   its reasoning are in `lib/chartAxisTimeLabel.ts`; the two dated
                   branches are unchanged. No zone is passed — the reader gets
                   their own, as this axis always has. */
                const axisFormat = axisTimeFormat(minTime, maxTime);
                const formatTime = (ts: number) => formatAxisTime(ts, axisFormat);

                /* #4262: THE END LABELS ANCHOR TO THE PLOT EDGE, NOT TO THEIR
                   TICK. A centred label needs half its width of room on each
                   side, and the tick at each end of the domain does not have
                   it: the last one sits at `padding.left + innerWidth` (780)
                   with `padding.right` = 20 units of margin, while `Sep 8 9 AM`
                   measures 51 units. Measured on production at 390px, its box
                   ran to 805.53 in a viewBox 800 wide and the card clips at
                   `overflow: hidden`, so the reader saw `Sep 8 9 AI`.
                   Anchoring the last label by its END pins its right edge to
                   780 by construction — no font metric can push it out — and
                   the first by its START keeps it out of the y-axis gutter
                   (`padding.left`), where the opaque `0%` chip lives. */
                const lastTick = ticks.length - 1;
                return ticks.map((t, i) => (
                  <g key={`x-${i}`}>
                    <line
                      x1={xScale(t)}
                      y1={padding.top + innerHeight}
                      x2={xScale(t)}
                      y2={padding.top + innerHeight + 4}
                      stroke="#94a3b8"
                    />
                    <text
                      x={xScale(t)}
                      y={padding.top + innerHeight + 16}
                      textAnchor={i === 0 ? "start" : i === lastTick ? "end" : "middle"}
                      className="text-xs fill-charcoal"
                      style={{ fontSize: "9px" }}
                    >
                      {i === lastTick ? formatLastAxisTime(t, axisFormat) : formatTime(t)}
                    </text>
                  </g>
                ));
              })()}

            {/* L2-135: round/state boundary markers — dashed verticals + top labels
                (R1/R2/R3/R4) giving the axis a real sense of time. Clipped to the
                visible window; skipped in mini mode. */}
            {!mini &&
              effectiveShowAxes &&
              timeMarkers?.map((m, i) =>
                m.time < minTime || m.time > maxTime ? null : (
                  <g key={`marker-${i}`}>
                    <line
                      x1={xScale(m.time)}
                      y1={padding.top}
                      x2={xScale(m.time)}
                      y2={padding.top + innerHeight}
                      stroke="#cbd5e1"
                      strokeDasharray="4 3"
                      strokeWidth={1}
                    />
                    <text
                      x={xScale(m.time) + 3}
                      y={padding.top + 10}
                      textAnchor="start"
                      className="fill-charcoal"
                      style={{ fontSize: "9px", fontWeight: 600 }}
                    >
                      {m.label}
                    </text>
                  </g>
                ),
              )}

            {/* Lines */}
            {displayedOutcomes.map((outcome, idx) => {
              const readingPoints = plottedOutcomes[idx].history
                .filter((p) => p.probability !== null)
                .map((p) => {
                  const t = new Date(p.timestamp).getTime();
                  return {
                    t,
                    x: xScale(t),
                    y: yScale(p.probability!),
                    prob: p.probability!,
                    timestamp: p.timestamp,
                  };
                });
              const points = readingPoints.map(({ t, x, y }) => ({ t, x, y }));

              // #6331: ONE observation is still an observation. This read `< 2`,
              // so a series with a single real point drew nothing at all — while
              // its legend swatch sat beside the plot promising a line. On a
              // settled field that series is the CHAMPION: #6110 mints the leg the
              // venue graded and we never priced, so `Other` on
              // `/futures/58675941` carries exactly one point (100% at
              // 2026-09-14T04:51:16Z, frozen there by #6360) and the panel drew a
              // red legend dot over an empty plot.
              // `chartSeriesPath` has emitted a run for this since #3659 — its
              // docstring specifies a zero-length subpath painted as a round dot
              // under `stroke-linecap="round"`, and the helper's own test has
              // covered it ("one point is a dot"). The guard here meant no call
              // site could ever reach that arm. Only the truly empty series
              // returns null now.
              if (points.length === 0) return null;

              // #11929 (Alex, Nov 4 12:09 PM) supersedes #3659's hole contract:
              // "a solid line through unobserved time" — a hole is drawn like
              // any other segment of the line (linear, or step under
              // `stepInterpolation`), so with NEVER_A_HOLE_MS every series is
              // one run and `bridges` is always empty. A lone single point is
              // still a run of one, marked by `dots` (#6331).
              const { runs, bridges, dots } = chartSeriesPath(points, {
                step: !!effectiveStepInterpolation,
                gapFloorMs: NEVER_A_HOLE_MS,
              });

              // L2-149: highlight/eliminated line weighting. When one outcome is
              // highlighted (leaderboard or chart hover), it thickens and the rest
              // dim; eliminated contenders draw thin + dashed + faded for context.
              const elim = !!outcome.eliminated;
              const isFocus = highlightedOutcomeId === outcome.outcome_id;
              const isDimmed =
                highlightedOutcomeId != null && highlightedOutcomeId !== outcome.outcome_id;
              const strokeWidth = mini
                ? 1.5
                : isFocus
                  ? 2.75
                  : isDimmed
                    ? 1
                    : elim
                      ? 1.25
                      : 2;
              const strokeOpacity = isDimmed ? 0.2 : elim ? 0.4 : 1;

              // A Fragment, not a <g>: with no hole this emits exactly the one
              // <path> with exactly the attributes it emitted before, so the
              // six surfaces that plot healthy series see no markup change at
              // all. Bridges render first so the solid runs paint over them.
              return (
                <Fragment key={outcome.outcome_id}>
                  {bridges.map((d, b) => (
                    <path
                      key={`gap-${b}`}
                      d={d}
                      fill="none"
                      stroke={colorFor(outcome, idx)}
                      strokeWidth={strokeWidth}
                      // A third of the line's own weight, whatever that is —
                      // derived so highlight and eliminated dimming still carry
                      // through, and a bridge is never louder than its line.
                      strokeOpacity={strokeOpacity * 0.3}
                      // Dotted, and deliberately not the "4 3" that already
                      // means "eliminated" on this chart. Nothing here may be
                      // confused with a line that IS data.
                      strokeDasharray="1 5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  ))}
                  {runs.map((d, r) => (
                    <path
                      key={`run-${r}`}
                      d={d}
                      fill="none"
                      stroke={colorFor(outcome, idx)}
                      strokeWidth={strokeWidth}
                      strokeOpacity={strokeOpacity}
                      strokeDasharray={elim ? "4 3" : undefined}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  ))}
                  {/* #6331: an observation that stands alone gets a mark a reader
                      can actually see. The run above already paints it at the
                      LINE's weight, and that is the whole defect — 1.5 CSS px in
                      the corner of a 600px plot, under a full-size legend swatch.
                      A line is legible because it is long.
                      Deliberately the chart's EXISTING dot vocabulary (the hover
                      dot at `r={4}` below), one size down so a permanent mark is
                      never louder than the cursor's. Opacity is the line's own,
                      so highlight-dimming and the eliminated fade carry through
                      unchanged; `dots` is empty for every healthy series, so no
                      chart that draws an unbroken line gains a single element. */}
                  {dots.map((p, d) => (
                    <circle
                      key={`dot-${d}`}
                      cx={p.x}
                      cy={p.y}
                      r={mini ? 2 : 3}
                      fill={colorFor(outcome, idx)}
                      fillOpacity={strokeOpacity}
                    />
                  ))}
                  {atlas && !mini && (
                    <AtlasSeriesReadingMarks
                      outcomeId={outcome.outcome_id}
                      outcomeName={seriesLabel(plottedOutcomes[idx].name)}
                      points={readingPoints}
                      color={colorFor(outcome, idx)}
                      opacity={strokeOpacity}
                      includesOpening={effectiveAtlasIncludesOpening}
                      selectedReading={selectedReading}
                      onSelectReading={handleSelectReading}
                    />
                  )}
                </Fragment>
              );
            })}

            {/* L2-149: combined (summed) probability line — dashed, dark, drawn on
                top so the aggregate reads clearly against the contender lines. */}
            {!mini && combinedPoints && (
              <path
                d={combinedPoints
                  .map((p, i) => `${i === 0 ? "M" : "L"} ${xScale(p.t)} ${yScale(p.sum)}`)
                  .join(" ")}
                fill="none"
                stroke={COMBINED_COLOR}
                strokeWidth={2.2}
                strokeOpacity={highlightedOutcomeId != null ? 0.45 : 0.9}
                strokeDasharray="7 4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {/* #10955 / #11158: result marks. Distinct from the recorded-dot
                vocabulary (r=3, no ring) and the hover dot (r=4): larger, ringed
                in white and carrying the result's glyph — a check for a win, a
                cross for a loss — so shape says it without colour. No percent
                and no time: the true last reading stays on the line and in the
                tooltip, and the mark is never a hover candidate. */}
            {resultMarkSpecs.map((m) => {
              const word = settlementResultWord(m.result);
              const label = `${seriesLabel(m.outcome.name)}: ${word ?? "result recorded"}. ${
                m.anchor === "real-edge"
                  ? "No probability history was recorded for it."
                  : "The result marker is attached to the last recorded probability. It is not another probability update."
              }`;
              const isDimmed =
                highlightedOutcomeId != null && highlightedOutcomeId !== m.outcome.outcome_id;
              const opacity = isDimmed ? 0.2 : m.outcome.eliminated ? 0.4 : 1;
              const { x, y } = m;
              const glyph =
                m.result === "won"
                  ? `M ${x - 2.6} ${y + 0.2} L ${x - 0.8} ${y + 2} L ${x + 2.8} ${y - 1.8}`
                  : m.result === "lost"
                    ? `M ${x - 2} ${y - 2} L ${x + 2} ${y + 2} M ${x + 2} ${y - 2} L ${x - 2} ${y + 2}`
                    : null;
              return (
                <g
                  key={`result-${m.outcome.outcome_id}`}
                  data-testid="futures-chart-result-mark"
                  data-outcome-id={m.outcome.outcome_id}
                  data-result={m.result}
                  data-anchor={m.anchor}
                  role="img"
                  aria-label={label}
                >
                  <title>{label}</title>
                  <circle
                    cx={x}
                    cy={y}
                    r={mini ? 2.5 : 6}
                    fill={colorFor(m.outcome, m.idx)}
                    fillOpacity={opacity}
                    stroke="#FFFFFF"
                    strokeWidth={mini ? 1 : 1.5}
                  />
                  {!mini && glyph && (
                    <path
                      d={glyph}
                      fill="none"
                      stroke="#FFFFFF"
                      strokeOpacity={opacity}
                      strokeWidth={1.6}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  )}
                  {atlas &&
                    !mini &&
                    !placedAtlasEndLabels.some(
                      (item) => item.outcomeId === m.outcome.outcome_id,
                    ) && (
                      <AtlasResultWordMark
                        outcomeId={m.outcome.outcome_id}
                        result={m.result}
                        x={x}
                        y={y}
                        plotLeft={padding.left}
                        plotRight={chartWidth - padding.right}
                        opacity={opacity}
                      />
                    )}
                </g>
              );
            })}

            {/* #883 Step F5 (Decide 47: E) — each drawn series carries its outcome
                name + current % (or result word) in its series color at the right
                edge of the journey, so the chart says what it draws without a
                separate toggle legend. */}
            {atlas && !mini && placedAtlasEndLabels.length > 0 && (
              <g data-testid="atlas-chart-end-labels">
                {placedAtlasEndLabels.map((item) => {
                  const plotRight = chartWidth - padding.right;
                  const labelX = Math.max(
                    padding.left + 12,
                    Math.min(plotRight - 10, item.pointX - 10),
                  );
                  const leaderEndX = Math.max(labelX + 4, item.pointX - 4);
                  const leaderPath = `M ${item.pointX} ${item.y} L ${leaderEndX} ${item.labelY} L ${labelX + 3} ${item.labelY}`;
                  return (
                    <g
                      key={`end-label-${item.outcomeId}`}
                      data-testid="atlas-chart-end-label"
                      data-outcome-id={item.outcomeId}
                      data-color={item.color}
                      opacity={item.opacity}
                    >
                      <path
                        d={leaderPath}
                        fill="none"
                        stroke={item.color}
                        strokeWidth={1}
                        strokeOpacity={0.55}
                      />
                      <text
                        x={labelX}
                        y={item.labelY + 3.5}
                        textAnchor="end"
                        fill={item.color}
                        stroke="#FFFFFF"
                        strokeWidth={3.5}
                        strokeLinejoin="round"
                        style={{ paintOrder: "stroke" }}
                        className="text-[10px] font-semibold tabular-nums"
                      >
                        {resultMarkSpecs.some(
                          (m) => m.outcome.outcome_id === item.outcomeId,
                        ) ? (
                          <tspan data-testid="atlas-chart-result-word">
                            {item.text}
                          </tspan>
                        ) : (
                          item.text
                        )}
                      </text>
                    </g>
                  );
                })}
              </g>
            )}

            {/* Hover crosshair and dots */}
            {hoverInfo && !mini && (
              <>
                <line
                  x1={hoverInfo.svgX}
                  y1={padding.top}
                  x2={hoverInfo.svgX}
                  y2={padding.top + innerHeight}
                  stroke={greenTheme ? "#006747" : goldTheme ? "#D4AF37" : "#94a3b8"}
                  strokeWidth={1}
                  strokeDasharray="4 2"
                  opacity={0.6}
                />
                {hoverInfo.values.map((v, i) => (
                  <circle
                    key={i}
                    cx={hoverInfo.svgX}
                    cy={yScale(v.prob)}
                    r={4}
                    fill={v.color}
                    stroke={greenTheme ? "#e6f7ef" : goldTheme ? "#fef9e7" : "#FFFFFF"}
                    strokeWidth={2}
                  />
                ))}
              </>
            )}
          </svg>

          {/* Hover tooltip */}
          {hoverInfo && !mini && (
            <ContainedChartTooltip
              anchorFraction={hoverInfo.svgX / chartWidth}
              scrollRef={scrollRef}
              svgRef={svgRef}
            >
              <div className="bg-surface-deep/95 backdrop-blur-sm rounded-lg px-3 py-2 border border-surface-border shadow-lg min-w-[140px] max-w-full">
                <div className="text-[10px] text-text-muted mb-1 font-mono">
                  {atlas
                    ? formatAtlasTimestampLocal(new Date(hoverInfo.time).toISOString(), {
                        includeSeconds: true,
                      }) ?? formatTooltipTime(hoverInfo.time)
                    : formatTooltipTime(hoverInfo.time)}
                </div>
                {hoverArchiveNote && (
                  <div
                    className="text-[10px] text-text-muted mb-1"
                    data-testid="futures-chart-archive-tooltip"
                  >
                    {hoverArchiveNote}
                  </div>
                )}
                {hoverInfo.values.map((v, i) => (
                  <div key={i} className="flex items-center gap-2 py-0.5">
                    <span
                      className="w-2 h-2 rounded-full flex-shrink-0"
                      style={{ backgroundColor: v.color }}
                    />
                    {/* Wraps, never truncates: two names sharing a prefix
                        must stay tellable apart (#10955, 327). */}
                    <span className="text-[11px] text-text-secondary min-w-0 max-w-[180px] break-words">
                      {v.name}
                    </span>
                    <span className="text-[11px] font-mono font-bold text-text-primary ml-auto pl-2 flex-shrink-0 whitespace-nowrap">
                      {Math.round(v.prob * 100)}%
                    </span>
                  </div>
                ))}
              </div>
            </ContainedChartTooltip>
          )}
        </div>
        {/* #3035: the scroll affordance. Rendered only for the edge that still
            has plot behind it, so on a desktop width where nothing overflows
            neither appears. Decorative and non-interactive — the fade marks the
            hidden plot, it must never eat a hover or a tap meant for the chart.
            z-10 keeps it under the zoom chip (z-20) and the tooltip (z-50). */}
        {!mini && edgeOverflow.left && (
          <div
            aria-hidden="true"
            data-testid="futures-chart-fade-left"
            className="pointer-events-none absolute inset-y-0 left-0 z-10 w-8 bg-gradient-to-r from-surface-card to-transparent"
          />
        )}
        {!mini && edgeOverflow.right && (
          <div
            aria-hidden="true"
            data-testid="futures-chart-fade-right"
            className="pointer-events-none absolute inset-y-0 right-0 z-10 w-8 bg-gradient-to-l from-surface-card to-transparent"
          />
        )}
        {/* #3599 — THE AXIS STAYS PUT WHILE THE PLOT SCROLLS UNDER IT.

            Sibling of the scroller for the same reason the fades are (#3035):
            an absolutely positioned child of an overflow container travels
            with its content, so an axis placed inside would scroll away —
            which is exactly the bug this fixes.

            Positioned by PERCENTAGE of the wrapper's height rather than in
            viewBox units, and that is what makes it breakpoint-proof. The SVG
            is `w-full min-w-[600px]` against a viewBox 800 wide, so its render
            scale changes with the viewport and any fixed px offset would drift.
            The wrapper hugs the SVG, so `yScale(v) / effectiveHeight` is the
            same fraction of the wrapper at every width.

            Each label carries its own `bg-surface-card` rather than sitting on
            one opaque strip, so the left fade still reads as a fade between
            them instead of being covered by a solid block. */}
        {!mini && effectiveShowAxes && (
          <div
            aria-hidden="true"
            data-testid="futures-chart-y-axis"
            className="pointer-events-none absolute bottom-0 left-0 top-0 z-20"
          >
            {yTicks.map(({ pct, label }) => {
              /* #12750 / Ruling 202-A: every y-axis label — including `0%` — sits
                 centred on the gridline it names (`-translate-y-1/2 leading-none`).
                 `FULL_PADDING.left` is 55 viewBox units (41.25 px at 390 px width)
                 while `0%` is 21 px wide (`left-0 pr-1`), so centring `0%` on its
                 rule never overlaps the left-aligned first x-axis label at x=55. */
              return (
                <span
                  key={pct}
                  data-testid="chart-y-label"
                  data-anchor="centre"
                  className="absolute left-0 -translate-y-1/2 bg-surface-card pr-1 text-xs leading-none text-text-muted"
                  style={{ top: `${(yScale(maxProb * pct) / effectiveHeight) * 100}%` }}
                >
                  {label}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* #2961 — THE CHART DECLARES WHAT IT HOLDS.

          A flat run is the strongest claim a trend chart can make, and this one
          was making it by absence. Measured on production 2026-09-06:
          `/api/futures/16630403/history` served 359 points on a 1.00h median
          cadence whose newest point was 5.6h old, with a 345.6h hole in the
          middle — drawn, with no note, as a line indistinguishable from a
          question nobody has changed their mind about.

          The threshold is read off the series' own gap distribution rather than
          set here, because there is no hour count that is right for both this
          chart and the 8-hourly politics rows sharing the rule
          (`lib/seriesFreshness.ts` carries the measurements).

          Placed under the plot and above the legend so it reads as a caption on
          the axis it qualifies. Suppressed on `mini`, which has no axes to
          qualify and no room for a sentence. */}
      {!mini && freshness.note && (
        <p
          className="text-xs text-text-muted"
          data-testid="futures-chart-freshness"
          data-series-state={freshness.state}
        >
          {freshness.note}
        </p>
      )}
      {/* #683 — points recovered from Kalshi's archive are intervals from the
          venue's own record, not our captures, and the line would otherwise
          draw them as if they were. One caption, from the drawn points only
          (`lib/archiveHistory.ts`); absent when none is drawn. */}
      {!mini && archiveNote && (
        <p
          className="text-xs text-text-muted"
          data-testid="futures-chart-archive"
          data-archive-from={archiveNote.from}
          data-archive-through={archiveNote.through}
          data-archive-points={archiveNote.points}
        >
          {archiveNote.text}
        </p>
      )}
      {/* #683 — the server left out archive intervals it could not place
          against our own captures in time. Without a word the gap reads as a
          quiet market; with more than one plain sentence it is method prose
          (notice 34). Counts stay in the payload for probes. */}
      {!mini && historyWithheld && <PartialHistoryCaption />}

      {/* Legend — interactive (toggle) when a handler is supplied, otherwise a
          static key so single-question charts (e.g. the settled Path to
          resolution) still say which colored line is which contender. The
          flex-wrap layout is the collision-safe alternative to end-of-line
          labels, which pile up when contenders converge (#L2-137). */}
      {effectiveShowLegend && onToggleOutcome && (
        <div
          data-testid="futures-chart-legend"
          className="flex flex-wrap gap-3 min-w-0 max-w-full"
        >
          {displayedOutcomes.map((outcome, idx) => (
            <button
              key={outcome.outcome_id}
              onClick={() => onToggleOutcome(outcome.outcome_id)}
              className="flex items-center gap-2 text-sm text-left min-w-0 max-w-full hover:opacity-80 transition-opacity"
            >
              <span
                className="w-3 h-3 rounded-full shrink-0"
                style={{ backgroundColor: colorFor(outcome, idx) }}
              />
              <span className="text-text-primary min-w-0 break-words [overflow-wrap:anywhere]">
                {seriesLabel(outcome.name)}
              </span>
              {legendResult(outcome)}
            </button>
          ))}
        </div>
      )}
      {effectiveShowLegend && !onToggleOutcome && (
        <div className="flex flex-wrap gap-x-3 gap-y-1.5" aria-label="Chart legend">
          {displayedOutcomes.map((outcome, idx) => (
            <span
              key={outcome.outcome_id}
              className="flex items-center gap-2 text-sm"
            >
              <span
                className="w-3 h-3 rounded-full flex-shrink-0"
                style={{ backgroundColor: colorFor(outcome, idx) }}
              />
              <span className="text-text-primary truncate max-w-[160px]">{seriesLabel(outcome.name)}</span>
              {legendResult(outcome)}
            </span>
          ))}
        </div>
      )}

      {effectiveShowLegend &&
        selectedOutcomes &&
        selectedOutcomes.size === 0 && (
          <p className="text-xs text-text-secondary text-center">
            Showing top 5 outcomes. Check boxes below to compare specific
            outcomes.
          </p>
        )}
    </div>
  );
}
