"use client";

import { Fragment, useState, useMemo, useEffect, useId, useLayoutEffect, useRef } from "react";
import {
  ComposedChart,
  Line,
  Scatter,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
  ResponsiveContainer,
  Customized,
} from "recharts";
import Link from "next/link";
import { format, parseISO } from "date-fns";
import {
  makeEnsurePoint,
  fillMinuteGaps,
  toMinuteKey,
  zoneOnLastTick,
  CATEGORY_LABEL_FORMAT,
} from "@/lib/chartTimeline";
// #1003 guard: the single 0–1 ⇄ 0–100 axis conversion (see eventKeyStats).
import {
  homeProbToChartAxis,
  chartAxisToHomeProb,
  chartAxisPercents,
  computeWinProbYAxis,
  FULL_WIN_PROB_Y_AXIS,
  teamAxisEdges,
  teamAxisTick,
} from "@/lib/eventKeyStats";
import {
  extractThreeWaySample,
  normalizeSoccerThreeWayPercents,
  SOCCER_DRAW_LINE_HEX,
} from "@/lib/chartScaleRule201";
import { chartTooltipCells, chartTooltipPair } from "@/lib/drawPricedWinner";
import {
  CHART_TOOLTIP_COMPACT_MEDIA_QUERY,
  chartTooltipViewportShift,
  VIEWPORT_BOTTOM_OBSTRUCTION_ATTR,
} from "@/lib/chartTooltipViewportFit";
import { separateLinesLabel, sourceHex, sourceLabel } from "@/lib/sourceColors";
import { teamShortNames } from "@/lib/teamShortName";
import { useAxisPoleFit } from "@/hooks/useAxisPoleFit";
import { axisPoleStyle, axisLabelStyle } from "@/lib/axisPoleFit";
import {
  effectiveAwaySecondaryColor,
  lookupTeamColors,
  resolveMatchupTeamColors,
  teamTextColor,
} from "@/lib/teamColors";
import { createChartTimestampMs } from "@/lib/chartTimestampMs";
import { useAnalyticsContext } from "@/components/Analytics";
import type {
  OddsHistoryPoint,
  BookmakerHistoryPoint,
  ESPNHistoryPoint,
  WinProbHistoryPoint,
  WinProbSourceMeta,
  ScoringPlay,
  ScoreHistoryPoint,
  ActiveChartPoint,
  EventHistoryResponse,
  EventPublicationsResponse,
} from "@/lib/types";
import {
  eligibleCheckpoints,
  insideRecordedWindow,
  latestCheckpoint,
  recordedWindow,
  rowIndexAt,
  scrubAtPointer,
  spanTouchesRecordedWindow,
  timeToChartX,
  type CheckpointVertex,
  type PublicationReadout,
} from "@/lib/publicationJourney";
import type { PeriodBoundary } from "@/lib/periodMarkers";
import { observedPlayStartMs } from "@/lib/observedPlayStart";
import {
  attachScoringPlays,
  carriedStateDisclosure,
  carryGameStateForward,
  foldScoreObservations,
  stampObservedGameState,
} from "@/lib/chartGameState";
import {
  collapseDuplicateTransitions,
  placePeriodLabels,
  anchorPeriodLabels,
  choosePeriodStripBand,
  periodLabelPlacement,
  isEstimatedBoundary,
  periodBoundaryChipLabel,
  PERIOD_LABEL_ROW_HEIGHT_PX,
  type PeriodStripBand,
} from "@/lib/periodMarkers";
import { formatLiveClockLabel } from "@/lib/gameTimeLabel";
import { chartEndpointAttributes, type ChartEndpointIdentity } from "@/lib/displayIdentity";
import { tenthsSideLabel } from "@/lib/tenthsOptIn";
import { servedBeforeFinish } from "@/lib/eventState";
import { withReaderZone } from "@/lib/readerClock";
import {
  bucketSupport,
  classifySeriesSupport,
  contractObservation,
  evidenceResolutionS,
  formatAge,
  type SeriesSupport,
  type SupportObservation,
  type UnsupportedInterval,
} from "@/lib/chartObservationSupport";
import {
  AtlasChartMarkKey,
  AtlasResultWordMark,
  AtlasSelectedReadingReadout,
  AtlasSeriesReadingMarks,
  type AtlasChartReadingPoint,
  type AtlasSelectedReading,
} from "@/components/atlas/AtlasChartMarks";

/** Fallback source configs when win_prob_sources metadata isn't available */
// Colors come from the one source-color registry (@/lib/sourceColors) — the
// deliberate dark, high-contrast "betting" slate (L2-131) is now the canonical
// odds_api hex there. Only the display name / dash / type stay local.
const FALLBACK_SOURCE_CONFIG: Record<string, { display_name: string; color: string; dash_pattern: string | null; type: "model" | "market" }> = {
  // #2442: the NAME now comes from the source registry (`sourceLabel`), the
  // same place the colour comes from, so this map no longer carries a second
  // spelling of it. `sourceLabel("betting")` is "Sportsbooks".
  betting: { display_name: sourceLabel("betting"), color: sourceHex("betting"), dash_pattern: null, type: "market" },
  espn: { display_name: "ESPN", color: sourceHex("espn"), dash_pattern: "6 3", type: "model" },
  stat_model: { display_name: "Bain Luck Model", color: sourceHex("stat_model"), dash_pattern: "4 4", type: "model" },
  kalshi: { display_name: "Kalshi", color: sourceHex("kalshi"), dash_pattern: "8 4", type: "market" },
  polymarket: { display_name: "Polymarket", color: sourceHex("polymarket"), dash_pattern: "8 4", type: "market" },
  fangraphs: { display_name: "MLB Model", color: sourceHex("fangraphs"), dash_pattern: "4 4", type: "model" },
};

/** Bain Luck aggregated (blend) line config */
const BAIN_LUCK_CONFIG = {
  color: sourceHex("blend"), // emerald-600 — the one blend line
  displayName: "Bain Luck",
  dataKey: "bainLuckDelta",
};

// ── The current-probability callout's BACKING PLATE (#4338) ──────────────────
//
// #3561 made the callout legible over ONE line by haloing the glyphs — a white
// stroke painted under the fill. #4338 is what that halo cannot do. The label
// sits at the right-hand end of the plot, which is *now*, and is by construction
// the densest ink on the chart: measured on production 2026-09-09 at 390px
// (`/events/15307447`, Andreeva–Gauff), FOUR series paths cross the label's own
// box — the blend, and three source lines. A 1.5px halo traces each glyph's
// outline; it cannot keep four lines out of the counters of a `3` and a `5`, and
// the `%` — the glyph with the most enclosed area — loses outright. At 1× the
// number scanned as `363%`.
//
// So the same white the halo already paints is filled ACROSS the glyph box
// instead of only around each glyph. That is deliberately not a new visual
// element: it reads as a slightly wider halo, not as a chip, because the plot's
// background is this exact white. It is also the only fix available — #3561
// already established that the label must stay on the dot's row at every slope,
// so it cannot be moved out of the ink, only made to sit legibly on top of it.
//
// The plate is SIZED, not guessed. `<text>` has no layout box in SVG, so the
// width comes from the string: measured on the same load, bold 11px monospace
// advances 6.604px per glyph — 0.6004em, exactly the monospace ratio — and the
// glyph box is 13px tall, centred on `y` by `dominantBaseline="central"`.
const CALLOUT_FONT_PX = 11;
// Both rounded UP off those measurements, so the plate is never narrower or
// shorter than the glyphs it has to cover. `chartTextStaysInsideThePlot`
// asserts the cover using the MEASURED numbers, not these — two artifacts
// sharing one constant agree about a wrong input perfectly (that file's header).
const CALLOUT_MONO_ADVANCE_EM = 0.62;
const CALLOUT_GLYPH_BOX_EM = 1.2;
// Horizontal padding also has to clear the text's own 3px halo (1.5px a side).
const CALLOUT_PLATE_PAD_X = 3;
const CALLOUT_PLATE_PAD_Y = 2;
/** Gap between the label's right edge and the dot it labels — #3525's `cx - 12`. */
const CALLOUT_GAP_PX = 12;
/**
 * #5581 — the band at the top of the plot that the period chips paint into,
 * MEASURED on the rendered page rather than derived from the font size.
 *
 * The chips are `ReferenceLine` labels at `insideTopLeft` (see
 * `filteredPeriodBoundaries` below). On `/events/15308045` at 390px, read with
 * `getBBox()` off the live SVG on 2026-09-12: the plot's top edge is `y=15` and
 * every chip's box is `y=16.81..29.81`, so the strip occupies **14.81px**
 * measured DOWN from that edge. 15 is that rounded UP.
 *
 * Rounding up is the safe direction and the direction matters: the number is
 * used to push the callout CLEAR of the chips, so an over-estimate costs a pixel
 * of drop while an under-estimate re-opens the collision. The same reasoning
 * `CALLOUT_MONO_ADVANCE_EM` is rounded up for — and the reason this is 15 and
 * not the 14 a line-box estimate suggests.
 *
 * #7134 — IT IS ONE ROW, AND THE STRIP IS NOT ALWAYS ONE ROW. `/events/15308045`
 * drew every chip on row 0, so this measured the whole strip there. #6882 then
 * taught the chips to stagger onto a second row, and the callout was never told:
 * on `/events/15314181` it cleared row 0 exactly and landed on `T9` on row 1.
 * So this is the depth of ONE row and `calloutLabelCenterY` adds the rest.
 */
const PERIOD_CHIP_BAND_PX = 15;
/**
 * #10502 — the same strip's row 0 when #7940 has moved it to the BOTTOM, measured
 * UP from the plot's bottom edge.
 *
 * `insideBottomLeft` puts the chip's BASELINE at the label offset (5px) above
 * the edge — read off the rendered SVG at 390px: plot bottom `y=265`, row-0 chip
 * `y=260`. The glyph box above a baseline is 11px, from #5581's top-strip
 * measurement (`y=20` + the `0.71em` shift = baseline `27.81`, box top `16.81`).
 * 5 + 11 = 16, one more than the top band because the top band is measured to
 * the box's bottom (baseline + 2) and a bottom chip's descent sits inside the
 * label offset.
 */
const PERIOD_CHIP_BOTTOM_BAND_PX = 16;
/**
 * Half the callout label's painted box — the plate, which is the widest thing
 * drawn (the glyphs sit inside it) and so the thing that must clear an edge.
 * Derived from the plate's own geometry below, not restated: `#4338` paints it
 * at `cy - glyphHeight / 2 - CALLOUT_PLATE_PAD_Y` with height
 * `glyphHeight + CALLOUT_PLATE_PAD_Y * 2`.
 */
const CALLOUT_PLATE_HALF_PX =
  (CALLOUT_FONT_PX * CALLOUT_GLYPH_BOX_EM) / 2 + CALLOUT_PLATE_PAD_Y;
/** Half the primary line's 3px stroke — the ink `avoid` is widened by (#11356). */
const CALLOUT_LINE_HALF_STROKE_PX = 1.5;
/**
 * #11356 — the furthest a frame-moved label may step past the primary line:
 * two plate heights, or a tenth of the plot on a taller one. Further than that
 * and the number reads as labelling some other level of the chart, so the plate
 * keeps overprinting instead (#4338). The tenth exists for the full-size view:
 * its plot is ~2.5× the card's, so the same last climb under the plate is ~2.5×
 * as many pixels — on `/events/14780562` a 46px step that a fixed 34px refused.
 */
const CALLOUT_LINE_AVOID_MAX_PX = CALLOUT_PLATE_HALF_PX * 4;
const CALLOUT_LINE_AVOID_MAX_PLOT_FRACTION = 0.1;

/**
 * Where the trailing value label is painted, vertically (#5581).
 *
 * ═══ WHY THE LABEL CANNOT SIMPLY SIT ON `cy` ═══
 *
 * It sat on `cy` — it is labelling the dot, and #3561 ruled out lifting it off
 * the dot's row for a *steeply-arriving* series. That reasoning is still right
 * and is not what this is. At the FRAME the label is not merely awkward, it is
 * cut in half and unreadable, and a label nobody can read marks nothing.
 *
 * The y domain is capped at 100 (`computeWinProbYAxis` snaps with
 * `Math.min(100, …)`, because a probability has nowhere above 100 to go), so a
 * game that finishes at 100% puts the last data point EXACTLY on the plot's top
 * edge. The YAxis carries `allowDataOverflow`, which makes recharts clip every
 * Scatter layer to the plot rect. A box centred on the top edge therefore loses
 * its upper half — by construction, on every blowout, not as a property of one
 * specimen. Measured on `/events/15308045`: plot top `y=15`, callout `cy=15`,
 * label box `y=8.5..21.5` — 6.5px of it cut. 0% does the same at the bottom.
 *
 * ═══ WHY IT IS NOT JUST A CLAMP INTO THE FRAME ═══
 *
 * native/024 recorded the trap when it fixed this chart's twin on iOS (#3237):
 * *the clamp alone was WRONG* — pulling "Final" in off the trailing edge drove
 * it into "9th" and the walk-off chart drew "9Final". A clamp that stops at the
 * frame does not fix a collision, it relocates one. The neighbour here is the
 * period-chip strip, which paints into the first `PERIOD_CHIP_BAND_PX` of the
 * plot at the same x the callout occupies (`T8` and `T9` are the chips the
 * `100%` overprinted in the filed frames). So the top floor clears the strip,
 * not merely the edge.
 *
 * The strip is only consulted when the chart is drawing one. The `Start` marker
 * is deliberately NOT counted: it is anchored `insideTopLeft` at the plot's LEFT
 * edge while the callout is always at the right edge by construction, so it can
 * never be the neighbour, and counting it would spend ~15px of drop on every
 * chipless chart for nothing.
 *
 * ═══ #7134 — AND THE STRIP IS AS DEEP AS THE CHART DREW IT ═══
 *
 * #5581 asked "are there chips?" and answered with one row, because the page it
 * was measured on had one row. #6882 gave the chips a second row for pairs too
 * close to read side by side, and the callout kept clearing one: measured on
 * `/events/15314181` at 390px on 2026-09-19, the callout's box and `T9`'s
 * overlapped by 4×11px, eleven of the callout's thirteen rows of pixels, and the
 * callout's centre sat on `plotTop + PLATE_HALF + PERIOD_CHIP_BAND_PX` to the
 * pixel — cleared row 0 exactly, landed on row 1.
 *
 * So the question is no longer "are there chips" but "how many rows of them",
 * and the band is `PERIOD_CHIP_BAND_PX + (rows - 1) * PERIOD_LABEL_ROW_HEIGHT_PX`
 * — the two constants that already describe the strip, not a third number.
 *
 * The count is the whole chart's deepest row, not the deepest row NEAR the
 * callout. A chart whose only staggered pair sits mid-plot spends 13px of drop
 * it did not need. That is deliberate and it is the direction #5581 already
 * chose for this band: an over-estimate costs a pixel of drop, an under-estimate
 * re-opens the collision. Narrowing it to the chips that horizontally overlap
 * the callout means re-deriving each boundary's x from the renderer's scale
 * inside the shape, which is exactly the drift this function avoids by taking
 * the plot rect from `yAxis` — and it would buy a few pixels on a chart that is
 * already legible.
 *
 * ═══ WHAT THIS DOES NOT MOVE ═══
 *
 * The dot. It marks the data point, and on these pages the data point really is
 * at the ceiling — a half dot on the frame is the value being honest about where
 * it landed. Moving a marker off its own datum is the other half of what
 * native/024 warned against, and #3561's "the label has to stay on the dot's
 * row" says which of the two is the anchor.
 *
 * `cy` is returned unchanged whenever the label already fits, which is every
 * chart whose series does not finish against the frame.
 */
export function calloutLabelCenterY(args: {
  cy: number;
  /** Plot rect, read off the renderer's own `yAxis` — never re-derived from the margin. */
  plotTop: number;
  plotHeight: number;
  /**
   * How many ROWS of period chips the chart is drawing — 0 for none, 1 for the
   * unstaggered strip #5581 measured, 2 once #6882's stagger fires. See the
   * `Start` marker note above for what is not counted.
   *
   * A count rather than a boolean because the strip's depth is the thing the
   * label has to clear, and #7134 is what asking the boolean cost.
   */
  periodChipRows: number;
  /**
   * #10502 — WHICH frame the strip is drawn against (#7940). Omitted means the
   * top, which is every chart before #7940 and every call that predates this.
   *
   * #7940's call site passed 0 rows for a bottom strip on the reasoning that the
   * strip only moves down when the series is pinned UP, so the label and the
   * strip sit at opposite ends. The band is chosen from the whole labelled span,
   * though, and the label sits where the series ENDS: a team that led all game
   * and lost puts the strip at the bottom and the final 0% on it.
   * `/events/15323826` (Dodgers 2–3 Braves) printed `0%` over `B9`.
   */
  periodStripBand?: PeriodStripBand;
  /**
   * #11356 — the primary line's ink (pixel top/bottom, stroke included) across
   * the label plate's own x span, or omitted when there is none to read.
   *
   * Only consulted once the frame has already moved the label off `cy`: there
   * the row is #5581's choice, not #3561's, and on a game that finishes along
   * the frame the row just inside it is exactly where the line's last stretch
   * runs. With one line between the poles (#11356) the period strip of an NFL
   * final drops to the bottom, the label clears only the edge, and its plate
   * painted out the Packers' whole last climb to 100% on `/events/14780562` —
   * the line read as stopping short of the result. The label steps just past the
   * line (≤ `CALLOUT_LINE_AVOID_MAX_PX` or a tenth of the plot, inside the same
   * limits), else stays.
   */
  avoid?: { top: number; bottom: number } | null;
}): number {
  const { cy, plotTop, plotHeight, periodChipRows, periodStripBand = "top", avoid } = args;
  if (!Number.isFinite(plotTop) || !Number.isFinite(plotHeight) || plotHeight <= 0) return cy;

  // A NaN or negative count is a caller bug, and the honest answer to one is the
  // no-strip case rather than a NaN floor that would silently return the datum
  // and read exactly like "the label already fitted".
  const rows = Number.isFinite(periodChipRows) ? Math.max(0, Math.floor(periodChipRows)) : 0;
  const rowZero = periodStripBand === "bottom" ? PERIOD_CHIP_BOTTOM_BAND_PX : PERIOD_CHIP_BAND_PX;
  const band = rows > 0 ? rowZero + (rows - 1) * PERIOD_LABEL_ROW_HEIGHT_PX : 0;

  const ceiling = plotTop + plotHeight - CALLOUT_PLATE_HALF_PX;
  const insideFrame = plotTop + CALLOUT_PLATE_HALF_PX;

  // A plot too short to hold the label at all has no honest answer; leave the
  // label where the data put it rather than invent a position. native/024's
  // "visibly wrong beats arbitrarily wrong", same call.
  if (insideFrame > ceiling) return cy;

  // The strip takes `band` off whichever end it is drawn at. Too short to also
  // clear it: staying inside the frame is the half that must not be given up,
  // because outside it the label is not drawn at all.
  let highest: number;
  let lowest: number;
  if (periodStripBand === "bottom") {
    const clearOfChips = ceiling - band;
    highest = insideFrame;
    lowest = clearOfChips < insideFrame ? ceiling : clearOfChips;
  } else {
    const clearOfChips = insideFrame + band;
    highest = clearOfChips > ceiling ? insideFrame : clearOfChips;
    lowest = ceiling;
  }
  const placed = Math.min(Math.max(cy, highest), lowest);

  if (!avoid || placed === cy) return placed;
  const coversLine = placed + CALLOUT_PLATE_HALF_PX > avoid.top && placed - CALLOUT_PLATE_HALF_PX < avoid.bottom;
  if (!coversLine) return placed;
  // Moved DOWN off the top frame: step below the line. Moved UP off the bottom
  // frame (a 0% finish): step above it. Never back toward the frame it left.
  const stepped = placed > cy
    ? avoid.bottom + CALLOUT_PLATE_HALF_PX
    : avoid.top - CALLOUT_PLATE_HALF_PX;
  if (stepped < highest || stepped > lowest) return placed;
  const maxStep = Math.max(CALLOUT_LINE_AVOID_MAX_PX, plotHeight * CALLOUT_LINE_AVOID_MAX_PLOT_FRACTION);
  if (Math.abs(stepped - placed) > maxStep) return placed;
  return stepped;
}

interface OddsChartProps {
  history: OddsHistoryPoint[];
  homeTeam: string;
  awayTeam: string;
  commenceTime?: string;
  /**
   * #8215 — `EventHistoryResponse.commence_time_is_kickoff`, passed straight through. `false` means
   * `commenceTime` is the venue's expected RESOLUTION hour, not a kick-off, so it may not be used
   * as the "Since Start" cut. Undefined (older payload, or a caller that has none) keeps today's
   * behaviour. Never re-derive it from the series — see the type's own note.
   */
  commenceTimeIsKickoff?: boolean;
  /**
   * #7878 — `EventHistoryResponse.evidence_contract`, passed straight through. When it names a
   * contract this client reads, the win-probability series are judged by the served `evidence`
   * keys at the served resolution instead of by the cadence heuristic. Undefined keeps today's
   * behaviour.
   */
  evidenceContract?: EventHistoryResponse["evidence_contract"];
  isLive?: boolean;
  bookmakerHistory?: Record<string, BookmakerHistoryPoint[]>;
  /** ESPN win probability history (legacy, used as fallback) */
  espnHistory?: ESPNHistoryPoint[];
  /** Multi-source win probability history */
  winProbHistory?: Record<string, WinProbHistoryPoint[]>;
  /** Source metadata (display names, colors, types) */
  winProbSources?: Record<string, WinProbSourceMeta>;
  /** Scoring plays from StatPal play-by-play for chart annotations */
  scoringPlays?: ScoringPlay[];
  /**
   * #8565 — `EventHistoryResponse.score_history`, passed straight through. A
   * score observation for the readout like an ESPN row; the server stamps
   * scoring plays from it (#8501).
   */
  scoreHistory?: ScoreHistoryPoint[];
  /** Backend-computed aggregate line (weighted median with staleness decay) */
  aggregateLine?: Array<{ timestamp: string; home_probability: number }>;
  /** #10090 — the page's identity for `aggregateLine`'s last point (`lib/displayIdentity.ts`). */
  aggregateEndpointIdentity?: ChartEndpointIdentity | null;
  /**
   * #8066: whether the BACKEND served a blend for this event, as opposed to
   * `aggregateLine` merely holding points the page accumulated from the live
   * stream since it was opened (`mergeLiveChartHistory`, #920).
   *
   * They are not the same claim and only the page can tell them apart. The
   * backend emits `aggregate_line` only when it blended two or more sources;
   * the live stream publishes `p` for every live event, single-source ones
   * included. So on a Kalshi-only match two pushed frames were enough to put
   * a 2-point series on the plot under the blend's name and, through
   * `primarySeriesKey`, demote the real 319-point source line to 1px at 0.28
   * opacity — #3151/#3111's "a correct path nobody can see", arriving five
   * seconds after page load.
   *
   * Absent ⇒ true: a caller that says nothing gets the behaviour it had.
   */
  backendBlendServed?: boolean;
  /** Event ID for analytics tracking */
  eventId?: number;
  /** Event status - determines default filter: closed/completed defaults to "Since Start", open defaults to "All" */
  eventStatus?: string;
  /** The page ended without a result. Its shared domain ends at an observed point. */
  endedWithoutResult?: boolean;
  /** When true, chart fills its parent container height instead of using fixed h-80 */
  fillContainer?: boolean;
  /** Period boundaries for vertical divider annotations (Q1/Q2/Q3/Q4 etc.) */
  periodBoundaries?: PeriodBoundary[];
  /** Home team primary color (hex) for team label styling */
  homeTeamColor?: string;
  /** Away team primary color (hex) for team label styling */
  awayTeamColor?: string;
  /** Away team secondary color (hex) for Ruling 197 same-hue collision fallback */
  awayTeamSecondaryColor?: string;
  /** Home team logo URL (small) */
  homeTeamLogo?: string;
  /** Away team logo URL (small) */
  awayTeamLogo?: string;
  /** Home team abbreviation (e.g. "BOS") from ESPN */
  homeTeamAbbrev?: string;
  /** Away team abbreviation (e.g. "OKC") from ESPN */
  awayTeamAbbrev?: string;
  /** Callback when user hovers/scrubs chart — null when mouse leaves */
  onActivePointChange?: (point: ActiveChartPoint | null) => void;
  /** Callback reporting the chart's actual rendered time domain (first & last timestamps).
   *  Used by ScoreDifferentialChart to match its x-axis exactly. */
  onRenderedDomain?: (startISO: string, endISO: string) => void;
  /** Shared chart domain from parent — when set, overrides internal domain computation
   *  so OddsChart and ScoreDiffChart have identical x-axes. */
  chartStartTime?: string;
  chartEndTime?: string;
  sharedTicks?: string[];
  /** #3419: the format `sharedTicks` were built with. Categories and period
   *  markers must use the SAME string or a tick lands on the wrong column. */
  chartLabelFormat?: string;
  /** External time range from parent — when set, syncs both charts' All/Since Start toggle */
  externalTimeRange?: "all" | "live";
  onTimeRangeChange?: (range: "all" | "live") => void;
  /** Authoritative game end time from the backend (set when any source confirms game over) */
  completedAt?: string;
  /**
   * #10751 — the SERVED history body's own status, beside `completedAt` (also
   * the body's). `eventStatus` is the page's detail and can already say Final
   * over a body built while the game was still in play; that body is not cut
   * to a game end it does not record. Absent ⇒ today's behaviour.
   */
  servedStatus?: string;
  /**
   * #6238 — this sport's winner market prices a draw, so the tooltip may not
   * print an away percentage: every one it could print is `100 − home`, which
   * on a three-way market is "the home team does not win" (away win OR draw).
   *
   * Decided ONCE by the page (`awaySlotWithheld`, from `sportPricesADraw`) and
   * handed down, rather than re-derived here from a sport key. Two derivations
   * of one rule is how the hero and the card below this chart came to print
   * different answers in the first place. Absent means two-sided.
   */
  awayWithheld?: boolean;
  /**
   * RETIRED by #11356 — accepted and ignored. #9483 drew the away team's line
   * as a second, complementary copy of the blend on NFL pages; Alex's approved
   * direction is ONE line between the two team poles on every chart, so there
   * is no second line to ask for. Kept on the props only so the page that
   * still passes it compiles unchanged; it draws nothing.
   */
  pairedAwayLine?: boolean;
  /**
   * #11356 — whether Sources starts open. Absent (the default) starts on the
   * blend's own line, which is the chart a reader lands on; the reader's own
   * toggle takes over from there. A caller opening a second view of the same
   * chart (the full-size reader) can carry the reader's choice across.
   */
  defaultSourcesExpanded?: boolean;
  /**
   * #5634 — the event's sport key, read to name the teams on the axis: a
   * football club keeps its whole name ("UNION BERLIN", never "BERLIN"). Absent
   * keeps the shipped last-word rule. #10414: also handed to the tooltip's
   * clock line, so a sport with no clock (baseball) prints none.
   */
  sportKey?: string | null;
  /**
   * #4974 slice 1 — `GET /api/events/{id}/publications`, passed straight
   * through. On a finished game with a blend and two or more recorded
   * checkpoints (`eligibleCheckpoints`), the blend inside the recorded window is
   * drawn as one dot per checkpoint with nothing joining them, and a scrub
   * there reads only a checkpoint. Absent, refused, truncated or a live game:
   * today's chart.
   */
  publications?: EventPublicationsResponse | null;
  /**
   * #10090 — the end label prints one decimal, from the same derived pair the
   * hero prints (`lib/tenthsOptIn.ts`). The page's one tenths decision; a
   * closed/completed chart ignores it and keeps its whole-number ending.
   * Absent means today's label.
   */
  tenths?: boolean;
  /**
   * #11974 Step E2 — renders the shared Atlas mark grammar (`AtlasChartMarkKey`,
   * `AtlasSeriesReadingMarks`, `AtlasResultWordMark`, `AtlasSelectedReadingReadout`)
   * behind `?atlas=1`. Absent or false keeps the default chart markup unchanged.
   */
  atlasMode?: boolean;
  /**
   * #11974 Step E2 — on a finished game, which side won ("home" or "away"), so
   * the chart ends with a result word (`✓ Won` or `✗ Lost`) beside the last
   * recorded reading instead of a synthetic 100% spike.
   */
  settledWinnerSide?: "home" | "away" | null;
}

type TimeRange = "all" | "live";

const TIME_RANGE_OPTIONS: { value: TimeRange; label: string }[] = [
  { value: "all", label: "All" },
  { value: "live", label: "Since Start" },
];

interface ChartDataPoint {
  timestamp: string;
  time: string;
  // NOTE: the `*Delta` field names are legacy. As of L2-131 these hold the raw
  // HOME win probability on a single 0–100 axis (not a delta from 50), so the
  // chart reads as one clean 0–100 scale instead of the old mirrored ±50 axis.
  /** Home win probability, 0–100 */
  homeDelta: number | null;
  /** ESPN home win probability, 0–100 (legacy) */
  espnDelta: number | null;
  /** Bain Luck aggregated win probability, 0–100 (multi-source mode) */
  bainLuckDelta: number | null;
  /** Ruling 211-A: three-way soccer probabilities on 0–100 (Home, Draw, Away) */
  soccerHomeDelta?: number | null;
  soccerDrawDelta?: number | null;
  soccerAwayDelta?: number | null;
  /**
   * #10090 — the exact `aggregateLine` timestamp whose value `bainLuckDelta`
   * holds on this row, written with it and carried with it, so the callout can
   * name the point it draws (`aggregateEndpointIdentity`). Never plotted.
   */
  bainLuckAt?: string;
  /** Game state carried through for interactive play-by-play card */
  _homeScore?: number | null;
  _awayScore?: number | null;
  _period?: string | null;
  _clock?: string | null;
  /** True when `_clock` was carried forward from an earlier snapshot (#925). */
  _clockApprox?: boolean;
  /**
   * #925 — WHEN each field was observed, tracked separately per field because
   * a row that saw one of them says nothing about the age of the others (see
   * `lib/chartGameState.ts`). Written by the enrich step below on the rows that
   * observed each, then carried by `carryGameStateForward`.
   */
  _periodObservedAt?: string | null;
  _clockObservedAt?: string | null;
  _scoreObservedAt?: string | null;
  _periodApprox?: boolean;
  _scoreApprox?: boolean;
  _scoringPlay?: ScoringPlay | null;
  [key: string]: string | number | boolean | null | undefined | ScoringPlay;
}

/**
 * #10093 — the range one minute of a series actually covered, where it covered
 * one.
 *
 * The axis is categorical with one category per minute (`makeEnsurePoint`), so
 * every observation inside a minute writes the same point and the last one
 * wins. That is the right number for the line to pass through — it is what the
 * hero is showing — but it erases the excursion: a live .42 → .55 → .43 inside
 * one minute drew a flat .43 while the headline above had just shown 55%.
 *
 * Adding sub-minute categories is not the fix: it would give that one minute
 * three columns of width (time stops reading linearly) and break the category
 * set the score chart below shares (#3419). At the true time scale a minute is
 * ~2px on a phone, so a vertical stroke from the minute's low to its high IS
 * what the exact-time ink would look like. This returns that low and high, on
 * the 0–100 axis, for every minute holding two or more different observations.
 * A minute with one reading, or several of the same value, gets nothing; only
 * real observations count — no interpolation, nothing carried in from the
 * minute before.
 */
export function intraMinuteRanges(
  points: ReadonlyArray<{ timestamp: string; home_probability: number | null }>,
): Map<string, { lo: number; hi: number }> {
  const byMinute = new Map<string, { lo: number; hi: number }>();
  for (const point of points) {
    const p = point.home_probability;
    if (typeof p !== "number" || !Number.isFinite(p) || !Number.isFinite(Date.parse(point.timestamp))) continue;
    const v = homeProbToChartAxis(p);
    const key = toMinuteKey(point.timestamp);
    const range = byMinute.get(key);
    if (range) {
      range.lo = Math.min(range.lo, v);
      range.hi = Math.max(range.hi, v);
    } else {
      byMinute.set(key, { lo: v, hi: v });
    }
  }
  for (const [key, range] of byMinute) {
    if (!(range.hi > range.lo)) byMinute.delete(key);
  }
  return byMinute;
}

/**
 * #12298 — the within-minute stroke is the CURRENT minute's, and only its.
 *
 * #10093 asked for the excursion "within the current minute": the headline just
 * printed 55% and a flat line said 43%. Drawn for EVERY minute the window has
 * watched, the strokes piled up behind the live edge — on Yale–Brown (Nov 7) a
 * window kept open grew one every minute or two, each a thin-book midpoint that
 * quoted for a few seconds (Holy Cross–Georgetown, recorded: Kalshi and
 * Polymarket 6¢ → 18¢ → 6¢ inside 40 s, the blend 24.5 → 32.9 → 24.7 in one
 * minute). History holds one value a minute, so a reload drew none of them: the
 * open window showed swings the chart itself never keeps. A closed minute is
 * its last published value — the line already passes through it, and history
 * draws the same shape — so only the minute holding the newest observation
 * keeps its range.
 */
export function currentMinuteRange(
  points: ReadonlyArray<{ timestamp: string; home_probability: number | null }>,
): Map<string, { lo: number; hi: number }> {
  let newest = -Infinity;
  let key: string | null = null;
  for (const point of points) {
    const at = Date.parse(point.timestamp);
    if (typeof point.home_probability !== "number" || !Number.isFinite(point.home_probability) ||
        !Number.isFinite(at) || at <= newest) continue;
    newest = at;
    key = toMinuteKey(point.timestamp);
  }
  const range = key === null ? undefined : intraMinuteRanges(points).get(key);
  return key !== null && range ? new Map([[key, range]]) : new Map();
}

/** What recharts hands a `<Customized>` child: its own render state, the bits read here. */
interface ChartRenderState {
  formattedGraphicalItems?: Array<{
    item?: { type?: unknown; props?: { dataKey?: unknown } };
    props?: { points?: Array<{ x?: number | null; y?: number | null } | undefined> };
  }>;
  xAxisMap?: Record<string, { allowDataOverflow?: boolean }>;
  yAxisMap?: Record<string, { scale?: (v: number) => number; y?: number; height?: number; allowDataOverflow?: boolean }>;
  offset?: { left?: number; top?: number; width?: number; height?: number };
}

/** One mark on one row of `chartData`, at `y` on the 0–100 axis. */
export interface ChartRowMark {
  index: number;
  y: number;
  payload: Record<string, unknown>;
  /**
   * #4974 — an exact instant inside row `index`'s minute. When set (and the
   * marks are given `rowStartMs`) the mark is drawn at that instant's x
   * (`timeToChartX`), not at the minute's.
   */
  atMs?: number;
}

/**
 * Where row `index` of `chartData` sits on the x axis: a drawn `<Line>`'s own
 * vertex for that row. Every line is computed over every row (a null value
 * still gets its x), and recharts places every series on the same category
 * coordinate, so this is the x a `<Scatter>` on that row would have got.
 * `null` when no line has been laid out yet.
 *
 * PURE: no I/O, no React.
 */
export function chartRowX(state: ChartRenderState, index: number): number | null {
  for (const formatted of state.formattedGraphicalItems ?? []) {
    if (formatted.item?.type !== Line) continue;
    const x = formatted.props?.points?.[index]?.x;
    if (typeof x === "number" && Number.isFinite(x)) return x;
  }
  return null;
}

/**
 * #11356 — the pixel top and bottom of the ink a drawn `<Line>` lays between
 * `x0` and `x1`, read off the renderer's own vertices (the lines whose
 * `dataKey` is one of `dataKeys`, compared by identity so a function key
 * matches too). A segment crossing either edge counts at the edge, by
 * straight-line interpolation — the lines are `type="linear"`. Consecutive
 * drawn vertices are treated as joined, which is what `connectNulls` draws.
 * `null` when no matching line has ink in the span.
 *
 * PURE: no I/O, no React.
 */
export function lineYExtentBetween(
  state: ChartRenderState,
  dataKeys: ReadonlyArray<unknown>,
  x0: number,
  x1: number,
): { top: number; bottom: number } | null {
  let top = Infinity;
  let bottom = -Infinity;
  const take = (y: number) => {
    if (y < top) top = y;
    if (y > bottom) bottom = y;
  };
  for (const formatted of state.formattedGraphicalItems ?? []) {
    if (formatted.item?.type !== Line || !dataKeys.includes(formatted.item.props?.dataKey)) continue;
    let prev: { x: number; y: number } | null = null;
    for (const pt of formatted.props?.points ?? []) {
      const x = pt?.x;
      const y = pt?.y;
      if (typeof x !== "number" || typeof y !== "number" || !Number.isFinite(x) || !Number.isFinite(y)) continue;
      if (x >= x0 && x <= x1) take(y);
      if (prev && prev.x !== x) {
        const lo = Math.min(prev.x, x);
        const hi = Math.max(prev.x, x);
        for (const edge of [x0, x1]) {
          if (edge > lo && edge < hi) take(prev.y + ((y - prev.y) * (edge - prev.x)) / (x - prev.x));
        }
      }
      prev = { x, y };
    }
  }
  return top <= bottom ? { top, bottom } : null;
}

/** `chartRowX` for every row, in one list (#4974 — `timeToChartX` reads neighbours). */
export function chartRowXs(state: ChartRenderState, rowCount: number): Array<number | null> {
  const xs: Array<number | null> = [];
  for (let i = 0; i < rowCount; i++) xs.push(chartRowX(state, i));
  return xs;
}

/**
 * #10092 — a handful of marks on named rows, at the cost of a handful of marks.
 *
 * The end callout and the #10093 minute ranges were `<Scatter>` series over the
 * whole of `chartData`, drawing an empty `<g/>` for every row but one. A
 * `<Scatter>` builds a point, a props object and two elements for EVERY row
 * whatever its `shape` returns, and a 48 h chart is one row per minute: the
 * #10092 replay page (`/events/15320645`, 390px, production build) held 2,865
 * symbol groups for one dot. Every accepted push re-renders the chart, and the
 * hero commits with it, so that walk was most of the 233.7 ms p95 from frame to
 * digits (Live's replay, 2026-10-02). With the callout drawn here, the same
 * replay measured p95 84.4 ms (n = 33).
 *
 * Rendered through `<Customized>` (recharts clones its render state onto this
 * element), so it paints in the same commit, in the same child order, as the
 * series it replaces. `shape` gets the props a `<Scatter>` shape got —
 * `cx`, `cy`, `payload` and the resolved `yAxis` (#5581 reads its plot rect) —
 * and the layer is clipped exactly as recharts clipped a scatter (per axis, on
 * an axis with `allowDataOverflow`). The `recharts-scatter` class stays on the
 * layer so probes that read `.recharts-scatter text` (the #10092 harness) still
 * find the callout.
 */
export function ChartRowMarks({
  rows,
  shape,
  rowStartMs,
  layerClassName,
  drawOverlay,
  overlayBehind = false,
  ...state
}: ChartRenderState & {
  rows: ChartRowMark[];
  /** Each row's minute, required for marks carrying `atMs` (#4974). */
  rowStartMs?: ReadonlyArray<number>;
  /**
   * Extra class on the layer, beside `recharts-scatter`. Not `className`:
   * `Customized` spreads the chart's own props onto this element.
   */
  layerClassName?: string;
  drawOverlay?: (state: ChartRenderState) => React.ReactNode;
  /** Paint the overlay first when its reading marks would cover the end label. */
  overlayBehind?: boolean;
  shape: (props: {
    cx: number;
    cy: number;
    payload: Record<string, unknown>;
    yAxis: { scale?: (v: number) => number; y?: number; height?: number };
    /** #11356 — `lineYExtentBetween` over this render's own lines. */
    lineYExtent: (dataKeys: ReadonlyArray<unknown>, x0: number, x1: number) => { top: number; bottom: number } | null;
  }) => React.ReactNode;
}) {
  const clipId = `odds-chart-marks-${useId().replace(/:/g, "")}`;
  const yAxis = Object.values(state.yAxisMap ?? {})[0];
  const xAxis = Object.values(state.xAxisMap ?? {})[0];
  const scale = yAxis?.scale;
  if (!yAxis || typeof scale !== "function") return null;
  const lineYExtent = (dataKeys: ReadonlyArray<unknown>, x0: number, x1: number) =>
    lineYExtentBetween(state, dataKeys, x0, x1);
  const marks: React.ReactNode[] = [];
  let rowXs: Array<number | null> | null = null;
  for (const row of rows) {
    let cx: number | null;
    if (row.atMs !== undefined && rowStartMs) {
      rowXs ??= chartRowXs(state, rowStartMs.length);
      cx = timeToChartX(row.atMs, rowStartMs, rowXs);
    } else {
      cx = chartRowX(state, row.index);
    }
    const cy = scale(row.y);
    if (cx === null || !Number.isFinite(cy)) continue;
    marks.push(
      <Fragment key={row.atMs !== undefined ? `${row.index}:${row.atMs}:${marks.length}` : row.index}>
        {shape({ cx, cy, payload: row.payload, yAxis, lineYExtent })}
      </Fragment>,
    );
  }
  if (marks.length === 0) return null;
  // The rect recharts' own scatter clip uses: the plot on an axis that allows
  // overflow, twice the plot on one that does not. The y axis does and the x
  // does not, so the end dot's right half still draws past the plot's edge.
  const { left = 0, top = 0, width = 0, height = 0 } = state.offset ?? {};
  const clipX = !!xAxis?.allowDataOverflow;
  const clipY = !!yAxis.allowDataOverflow;
  const clip = clipX || clipY;
  const overlay = drawOverlay?.(state);
  return (
    <g
      className={`recharts-layer recharts-scatter${layerClassName ? ` ${layerClassName}` : ""}`}
      clipPath={clip ? `url(#${clipId})` : undefined}
    >
      {clip && (
        <defs>
          <clipPath id={clipId}>
            <rect
              x={clipX ? left : left - width / 2}
              y={clipY ? top : top - height / 2}
              width={clipX ? width : width * 2}
              height={clipY ? height : height * 2}
            />
          </clipPath>
        </defs>
      )}
      {overlayBehind && overlay}
      {marks}
      {!overlayBehind && overlay}
    </g>
  );
}

/** #4974 — a recorded checkpoint on the drawn axis, with the row whose minute holds it. */
type DrawnCheckpoint = CheckpointVertex & { rowIndex: number };

/** #4974 — a checkpoint dot's radius: small enough that dense checkpoints read as a journey, sparse ones as dots. */
const CHECKPOINT_DOT_RADIUS_PX = 2;

/**
 * #4974 — the scrub cursor, drawn at the snapped checkpoint's own x across the
 * plot (recharts' minute cursor stands down while a checkpoint is snapped).
 * Same stroke as recharts' default cursor.
 */
function SnappedCheckpointCursor({ x, offset }: { x: number; offset?: ChartRenderState["offset"] }) {
  const { top = 0, height = 0 } = offset ?? {};
  if (!Number.isFinite(x) || height <= 0) return null;
  return (
    <line
      className="publication-checkpoint-cursor"
      x1={x}
      x2={x}
      y1={top}
      y2={top + height}
      stroke="#ccc"
      strokeWidth={1}
      pointerEvents="none"
    />
  );
}

interface AtlasObservationRow {
  index: number;
  delta: number;
  prob: number;
  timestamp: string;
  atMs?: number;
}

interface AtlasSelectionBus {
  selected: AtlasSelectedReading | null;
  timeRange: string;
  listeners: Set<() => void>;
  select: (reading: AtlasSelectedReading | null) => void;
}

const ATLAS_SELECTION_BUS = new WeakMap<object, AtlasSelectionBus>();

function getAtlasSelectionBus(hostKey: object, timeRange: string): AtlasSelectionBus {
  let bus = ATLAS_SELECTION_BUS.get(hostKey);
  if (!bus) {
    const listeners = new Set<() => void>();
    bus = {
      selected: null,
      timeRange,
      listeners,
      select(reading: AtlasSelectedReading | null) {
        bus!.selected = reading;
        listeners.forEach((fn) => fn());
      },
    };
    ATLAS_SELECTION_BUS.set(hostKey, bus);
  } else if (bus.timeRange !== timeRange) {
    bus.timeRange = timeRange;
    bus.selected = null;
  }
  return bus;
}

function useAtlasSelectionBus(bus: AtlasSelectionBus): [AtlasSelectedReading | null, (r: AtlasSelectedReading | null) => void] {
  const [, setTick] = useState(0);
  useEffect(() => {
    const onUpdate = () => setTick((t) => t + 1);
    bus.listeners.add(onUpdate);
    return () => {
      bus.listeners.delete(onUpdate);
    };
  }, [bus]);
  return [bus.selected, bus.select];
}

function AtlasOddsChartHeader({
  bus,
  settled,
  showOpening,
  showRecordedReading,
  recordedReadingCount,
}: {
  bus: AtlasSelectionBus;
  settled: boolean;
  showOpening: boolean;
  showRecordedReading: boolean;
  recordedReadingCount: number;
}) {
  const [selectedReading, setSelectedReading] = useAtlasSelectionBus(bus);
  return (
    <div className="space-y-1.5 shrink-0" data-testid="event-atlas-chart-header">
      <details
        className="text-xs text-text-secondary"
        data-testid="event-atlas-how-to-read"
      >
        <summary className="cursor-pointer">How to read this</summary>
        <div className="mt-1.5">
          <AtlasChartMarkKey
            settled={settled}
            showOpening={showOpening}
            showRecordedReading={showRecordedReading}
            recordedReadingCount={recordedReadingCount}
            openingLabel="Pregame"
          />
        </div>
      </details>
      <AtlasSelectedReadingReadout
        reading={
          selectedReading && !showOpening && selectedReading.isOpening
            ? { ...selectedReading, isOpening: false }
            : selectedReading
        }
        onClear={() => setSelectedReading(null)}
      />
    </div>
  );
}

/**
 * #11974 Step E2 / #12615 — renders the shared Atlas mark grammar (`AtlasSeriesReadingMarks`
 * and `AtlasResultWordMark`) inside `<ComposedChart>` via Recharts `<Customized>`,
 * reusing `AtlasChartMarks` components.
 *
 * #12615: in the game window (`"Since Start"` / live), `solidMarkMode="all"` draws
 * a visible mark for every recorded reading (`stride = 1`, no thinning), matching
 * the projected final chart. In `"All"`, `solidMarkMode="none"` avoids smearing
 * thousands of pre-game readings while keeping the hollow `Pregame` opening mark,
 * the continuous change line, the settled result word, and tap/scrub readout on
 * every observation.
 */
function AtlasOddsChartMarksLayer({
  bus,
  observationRows,
  rowStartMs,
  outcomeName,
  color,
  includesOpening,
  solidMarkMode,
  settledResult,
  currentCallout,
  ...state
}: ChartRenderState & {
  bus: AtlasSelectionBus;
  observationRows: AtlasObservationRow[];
  rowStartMs: ReadonlyArray<number>;
  outcomeName: string;
  color: string;
  includesOpening: boolean;
  solidMarkMode: "all" | "none";
  settledResult: "won" | "lost" | null;
  currentCallout: { rowIndex: number; delta: number; atMs?: number } | null;
}) {
  const [selectedReading, setSelectedReading] = useAtlasSelectionBus(bus);
  const yAxis = Object.values(state.yAxisMap ?? {})[0];
  const scale = yAxis?.scale;
  if (!yAxis || typeof scale !== "function") return null;
  const plotLeft = state.offset?.left ?? 44;
  const plotRight = plotLeft + (state.offset?.width ?? 320);
  let rowXs: Array<number | null> | null = null;
  const points: AtlasChartReadingPoint[] = [];
  for (const row of observationRows) {
    let cx: number | null;
    if (row.atMs !== undefined) {
      rowXs ??= chartRowXs(state, rowStartMs.length);
      cx = timeToChartX(row.atMs, rowStartMs, rowXs);
    } else {
      cx = chartRowX(state, row.index);
    }
    const cy = scale(row.delta);
    if (cx === null || !Number.isFinite(cy)) continue;
    points.push({
      t: Date.parse(row.timestamp) || row.index,
      x: cx,
      y: cy,
      prob: row.prob,
      timestamp: row.timestamp,
    });
  }
  let resultCoord: { x: number; y: number } | null = null;
  const plotTop = yAxis.y ?? 10;
  const plotBottom = plotTop + (yAxis.height ?? 220);
  if (settledResult && currentCallout) {
    let cx: number | null;
    if (currentCallout.atMs !== undefined) {
      rowXs ??= chartRowXs(state, rowStartMs.length);
      cx = timeToChartX(currentCallout.atMs, rowStartMs, rowXs);
    } else {
      cx = chartRowX(state, currentCallout.rowIndex);
    }
    const cy = scale(currentCallout.delta);
    if (cx !== null && Number.isFinite(cy)) {
      const clampedY = Math.max(plotTop + 12, Math.min(plotBottom - 10, cy));
      resultCoord = { x: cx - 42, y: clampedY };
    }
  } else if (settledResult && points.length > 0) {
    const last = points[points.length - 1];
    const clampedY = Math.max(plotTop + 12, Math.min(plotBottom - 10, last.y));
    resultCoord = { x: last.x - 42, y: clampedY };
  }
  return (
    <g className="recharts-layer atlas-odds-chart-marks">
      <AtlasSeriesReadingMarks
        outcomeId={1}
        outcomeName={outcomeName}
        points={points}
        color={color}
        includesOpening={includesOpening}
        solidMarkMode={solidMarkMode}
        solidMarkRadius={points.length > 60 ? 2.5 : 3}
        selectedReading={selectedReading}
        onSelectReading={setSelectedReading}
      />
      {settledResult && resultCoord && (
        <AtlasResultWordMark
          outcomeId={1}
          result={settledResult}
          x={resultCoord.x}
          y={resultCoord.y}
          plotLeft={plotLeft}
          plotRight={plotRight}
        />
      )}
    </g>
  );
}

/** Resolved source info used for rendering */
interface ResolvedSource {
  key: string;
  dataKey: string;
  displayName: string;
  color: string;
  dashPattern: string | null;
  type: "model" | "market";
  snapshotCount: number;
}

/**
 * ═══ THE FAINT LINES STAY ANONYMOUS ON THE CHART — ALEX RULED 3B (UX-P154) ═══
 *
 * ⚠️ DO NOT REBUILD END-OF-LINE SOURCE LABELS HERE. This paragraph exists
 * because the argument for them is genuinely good and the next lane to read
 * this chart will make it again.
 *
 * UX-P152 read Alex's *"a faint gray line per source behind it, LABELED
 * (Kalshi / Polymarket / ESPN / sportsbook), barely-there but readable"*
 * (2026-08-28) as a request for an annotation ON the plot, built one
 * (`SourceEndLabel`: each series' name written in its own colour at its own
 * last real point), and put it beside the shipped treatment as panels 3A and
 * 3B for Alex to choose between.
 *
 * **Alex ratified 3B — the shipped `+ N sources` press — over 3A** (review of
 * P149/P150/P151/P152, relayed through the UX-P154 runner directive:
 * *"Panel 3B ('+ N sources' press) is RATIFIED over 3A."*). So 3A is reverted
 * in full: the label component, the last-real-point index, and the per-series
 * `label` prop are gone, and the chart is exactly what it was before UX-P152
 * touched it — the blend at width 3 on top, the source lines at width 1 /
 * opacity 0.28 behind it (L2-131, UX-P022), named only inside the legend.
 *
 * WHAT 3A WAS RIGHT ABOUT, so the finding is not lost with the code: an
 * end-of-line label is the only annotation that can carry WHEN a source stopped
 * being quoted — a sportsbook dropping out of a blowout has its line stop, and
 * a legend cannot show that. That remains true and unsurfaced. It is a real
 * gap, and the next attempt at it should start from that gap rather than from
 * "the faint lines are anonymous", which Alex has now considered and accepted.
 */

/**
 * #10249 — what a touch (or mouse) event means for an inspection of the chart.
 *
 * Recharts clears its tooltip only on `mouseleave`. Its `touchend` forwards to
 * an `onMouseUp` prop and nothing else (2.15.4, `handleTouchEnd`), so on a phone
 * a finger-drag left the tooltip, cursor and active dots latched on a historical
 * point after the finger lifted. The readout under the chart stayed there too,
 * and as live data shifted the index, the latched tooltip moved to a different
 * moment on its own (shopper, production `/events/15318028`, 2026-10-02
 * 23:31Z, 80 s observed).
 *
 * Lifting the last finger ends the inspection, the same as a mouse leaving the
 * plot. This reads TOUCH events, not pointer events. Chrome sends `pointercancel`
 * as soon as a drag could be a page scroll, while the touch events keep coming,
 * so treating `pointercancel` as "finger lifted" would hide the tooltip during
 * the drag itself (measured locally against `/events/15318028`). A mouse never
 * "releases": a mouse inspection ends on leave, which already works. A mouse
 * moving again resumes normal hovering.
 */
export function chartInspectionPhase(
  event: "touchstart" | "touchend" | "touchcancel" | "pointermove",
  detail: { pointerType?: string; touchesLeft?: number } = {},
): "inspect" | "release" | "none" {
  if (event === "touchstart") return "inspect";
  if (event === "pointermove") return detail.pointerType === "mouse" ? "inspect" : "none";
  // A pinch lifting one of two fingers is still an inspection.
  return (detail.touchesLeft ?? 0) > 0 ? "none" : "release";
}

/**
 * Ends a touch inspection: the readout returns to the current moment, and the
 * chart's own active state (tooltip, cursor, active dots) is cleared through
 * the same handler a mouse leaving the plot runs. `handleMouseLeave` is a
 * Recharts class field, not a documented prop, so it is called only if
 * present; the controlled `<Tooltip active={false}>` hides the card either way.
 */
export function releaseChartInspection(
  chart: unknown,
  onActivePointChange: ((point: null) => void) | undefined,
): void {
  onActivePointChange?.(null);
  const leave = (chart as { handleMouseLeave?: unknown } | null)?.handleMouseLeave;
  if (typeof leave === "function") leave.call(chart);
}

/**
 * #7848 — the tooltip card, lifted back onto the screen when recharts has pinned
 * it to a plot that is shorter than the card.
 *
 * The rule itself is `chartTooltipViewportShift` (see that file for why recharts
 * puts the card at the plot's top, and why the applied shift has to be fed back
 * in). This carries it, and exists AT MODULE SCOPE on purpose: `CustomTooltip` is
 * redefined on every render of the chart, so a hook owned by it would have a new
 * component identity each time and lose its state. This type is stable, so the
 * shift survives the reader moving along the chart.
 *
 * `useLayoutEffect`, not `useEffect`: the correction has to land in the same frame
 * the card is painted in, or the reader sees the card flash at the wrong place
 * first. It runs on every render with no dependency array because the card's
 * height changes with its contents — a point with five sources and a scoring play
 * is 174px taller than one with a bare blend reading.
 */
function ViewportFittedTooltipCard({
  className,
  children,
}: {
  className: string;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [shift, setShift] = useState(0);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof window === "undefined") return;
    const rect = el.getBoundingClientRect();
    // The mobile nav is painted over the bottom of the page, so the viewport's
    // bottom edge is not where the readable area ends. `display:none` on desktop
    // gives a zero rect, which the rule reads as "nothing in the way".
    const obstruction = document
      .querySelector(`[${VIEWPORT_BOTTOM_OBSTRUCTION_ATTR}]`)
      ?.getBoundingClientRect();
    const next = chartTooltipViewportShift({
      rectTop: rect.top,
      rectBottom: rect.bottom,
      appliedShift: shift,
      viewportHeight: window.innerHeight,
      bottomObstructionTop: obstruction?.height ? obstruction.top : null,
    });
    // The rule is idempotent, so this settles after one pass; the epsilon only
    // keeps sub-pixel rect noise from scheduling renders forever.
    if (Math.abs(next - shift) > 0.5) setShift(next);
  });

  return (
    <div
      ref={ref}
      className={className}
      /* Reported so the probe and the guard can read the correction that was
         applied, instead of inferring it from two rects. */
      data-tooltip-viewport-shift={Math.round(shift)}
      style={shift > 0 ? { transform: `translateY(-${shift}px)` } : undefined}
    >
      {children}
    </div>
  );
}

/**
 * Win probability chart with two display modes:
 *
 * **Mode A (Multi-source):** When multiple probability sources exist
 * (sportsbooks + ESPN/Kalshi/Polymarket/models), shows:
 *   - An aggregated "Bain Luck" line prominently (solid, with area fill)
 *   - Each individual SOURCE as a thin, semi-transparent line with its color
 *   - Individual bookmakers are HIDDEN
 *
 * **Mode B (Sportsbooks-only):** When only sportsbook data exists:
 *   - Sportsbook consensus line shown prominently (solid, with area fill)
 *   - Individual bookmaker lines shown faintly in grey
 */
export default function OddsChart({
  history,
  homeTeam,
  awayTeam,
  commenceTime,
  commenceTimeIsKickoff,
  evidenceContract,
  isLive = false,
  bookmakerHistory,
  espnHistory,
  winProbHistory,
  winProbSources,
  scoringPlays,
  scoreHistory,
  aggregateLine,
  aggregateEndpointIdentity = null,
  backendBlendServed = true,
  eventId,
  eventStatus,
  endedWithoutResult = false,
  fillContainer = false,
  periodBoundaries,
  homeTeamColor,
  awayTeamColor,
  awayTeamSecondaryColor,
  homeTeamLogo,
  awayTeamLogo,
  homeTeamAbbrev,
  awayTeamAbbrev,
  sportKey,
  onActivePointChange,
  onRenderedDomain,
  chartStartTime,
  chartEndTime,
  sharedTicks,
  chartLabelFormat,
  externalTimeRange,
  onTimeRangeChange,
  completedAt,
  servedStatus,
  awayWithheld = false,
  defaultSourcesExpanded = false,
  publications,
  tenths = false,
  atlasMode = false,
  settledWinnerSide,
}: OddsChartProps) {
  // #3419: the axis is categorical on this label, so it must be spelled the
  // same way the parent spelled its ticks. Absent a parent domain the window is
  // this chart's own min..max, which is what the 12-hour default assumes.
  const labelFormat = chartLabelFormat ?? CATEGORY_LABEL_FORMAT;
  const isClosed = eventStatus === "closed" || eventStatus === "completed";
  const { track } = useAnalyticsContext();

  // #8370 — `false` means `commenceTime` is the venue's expected resolution hour
  // (#8215), not a start. So no "Start" marker is drawn at it and no "Since
  // Start" is offered or defaulted to — the phone has declined both since #8323.
  // True and absent keep today's behaviour.
  const startIsKickoff = commenceTimeIsKickoff !== false;

  const hasPostStartData = useMemo(() => {
    if (!commenceTime || !startIsKickoff) return false;
    const cutoffTime = parseISO(commenceTime);
    // Check sportsbook history
    if (history?.some((point) => parseISO(point.timestamp) >= cutoffTime)) return true;
    // Check win prob history (ESPN, Kalshi, stat model, etc.)
    if (winProbHistory) {
      for (const pts of Object.values(winProbHistory)) {
        if (pts?.some((p) => parseISO(p.timestamp) >= cutoffTime)) return true;
      }
    }
    // Check ESPN history
    if (espnHistory?.some((p) => parseISO(p.timestamp) >= cutoffTime)) return true;
    return false;
  }, [history, winProbHistory, espnHistory, commenceTime, startIsKickoff]);

  const defaultTimeRange: TimeRange =
    (isClosed || isLive) && hasPostStartData ? "live" : "all";
  const [internalTimeRange, setInternalTimeRange] = useState<TimeRange>(defaultTimeRange);

  // Use external time range when provided (syncs both charts), fall back to internal
  const timeRange = externalTimeRange ?? internalTimeRange;
  const handleTimeRangeChange = (range: TimeRange) => {
    if (onTimeRangeChange) onTimeRangeChange(range);
    else setInternalTimeRange(range);
  };

  // Sync timeRange when data loads asynchronously — useState only uses
  // its initial value on mount, so if history arrives after first render
  // the default stays "all" even when it should be "live"
  const [hasUserOverridden, setHasUserOverridden] = useState(false);

  // The 50%-crossing diamonds are OFF by default (L2-131): they clutter the one
  // clean blend line. A toggle surfaces them for the games where they tell a story.
  const [showCrossings, setShowCrossings] = useState(false);

  // Source legend collapses to "Bain Luck + N sources" by default (L2-163 Item 1,
  // Ruling 1/4): the blend is labeled and dominant; the faint source lines stay
  // unlabeled until the reader expands the legend (or isolates one via hover).
  const [legendExpanded, setLegendExpanded] = useState(defaultSourcesExpanded);

  // #10249 — true from the moment a finger lifts until the next inspection
  // begins. The ref mirrors it for the Recharts callbacks, which must not wait
  // for a render: a tap is followed by compatibility mouse events, and their
  // `mousemove` would otherwise pin the tapped point all over again.
  const chartRef = useRef<unknown>(null);
  const [touchReleased, setTouchReleased] = useState(false);
  const touchReleasedRef = useRef(false);
  // #4974 slice 1 — the checkpoint a scrub has snapped to, or null. Set only
  // when it changes, so an ordinary hover re-renders nothing extra.
  const [snappedCheckpoint, setSnappedCheckpoint] = useState<PublicationReadout<DrawnCheckpoint> | null>(null);
  const snapTo = (next: PublicationReadout<DrawnCheckpoint> | null) =>
    setSnappedCheckpoint((prev) =>
      prev === next ||
      (prev !== null && next !== null && prev.vertex === next.vertex && prev.x === next.x)
        ? prev
        : next,
    );
  // #4974 slice 1 — true while the pointer's own instant is inside the
  // recorded window and no checkpoint is snapped: the blend has no reading
  // there, whatever the nearest minute row holds. Set only when it changes.
  const [blendWithheldAtCursor, setBlendWithheldAtCursor] = useState(false);
  const onChartInspection = (...args: Parameters<typeof chartInspectionPhase>) => {
    const phase = chartInspectionPhase(...args);
    if (phase === "none") return;
    const released = phase === "release";
    if (released) {
      releaseChartInspection(chartRef.current, onActivePointChange);
      snapTo(null);
      setBlendWithheldAtCursor(false);
    }
    if (touchReleasedRef.current !== released) {
      touchReleasedRef.current = released;
      setTouchReleased(released);
    }
  };

  // #925 — phone width prints the tooltip's probabilities as a table, so the card
  // fits inside the plot instead of hanging over the readout under the chart
  // (see `CHART_TOOLTIP_COMPACT_MEDIA_QUERY`). Read in the initializer as well as
  // the effect: the tooltip only renders on a hover, never in the first paint, so
  // there is no server markup for this to disagree with.
  const [compactTooltip, setCompactTooltip] = useState<boolean>(
    () =>
      typeof window !== "undefined" &&
      !!window.matchMedia?.(CHART_TOOLTIP_COMPACT_MEDIA_QUERY).matches,
  );
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia(CHART_TOOLTIP_COMPACT_MEDIA_QUERY);
    const sync = () => setCompactTooltip(mq.matches);
    sync();
    mq.addEventListener?.("change", sync);
    return () => mq.removeEventListener?.("change", sync);
  }, []);
  useEffect(() => {
    if (!hasUserOverridden && !externalTimeRange && defaultTimeRange === "live") {
      setInternalTimeRange("live");
    }
  }, [defaultTimeRange, hasUserOverridden, externalTimeRange]);

  // For "Since Start" mode, use commenceTime directly as the start cutoff.
  // Previously used a "smartStartTime" that scanned for the first 2% odds
  // change — but with sparse betting data (one point every ~30 min), this
  // often skipped 1-2 hours past the actual game start, showing 6:20 PM
  // instead of 4:30 PM for a game that started at 4:30 PM.
  // commenceTime is the actual game start from ESPN/StatPal/Odds API —
  // use it directly.

  // Determine chart end boundary for completed games.
  // Use last game data point (ESPN/odds), NOT completedAt which is a backend
  // processing timestamp often 30-45 minutes after the game actually ended.
  //
  // #10751: only over a body that knows the game finished. A Final detail over
  // the live body (the history read is a separate request) would cut at that
  // body's last sportsbook quote — 15333459 drew 19:27 for a line it had just
  // drawn to 19:57 — so that body is drawn as served until the next read.
  const smartEndTime = useMemo(() => {
    if (!isClosed || servedBeforeFinish({ status: servedStatus, completed_at: completedAt })) return null;

    const gameEndCandidates: Date[] = [];

    // ESPN history — most reliable game-end signal
    if (espnHistory && espnHistory.length > 0) {
      gameEndCandidates.push(parseISO(espnHistory[espnHistory.length - 1].timestamp));
    }

    // Game-end data sources only — sportsbooks/prediction markets poll late
    const GAME_END_SOURCES = new Set(["espn", "stat_model", "fangraphs", "mlb"]);
    if (winProbHistory) {
      for (const [source, points] of Object.entries(winProbHistory)) {
        if (points.length > 0 && GAME_END_SOURCES.has(source)) {
          gameEndCandidates.push(parseISO(points[points.length - 1].timestamp));
        }
      }
    }

    if (gameEndCandidates.length > 0) {
      const latestGameEnd = gameEndCandidates.reduce((a, b) => (a > b ? a : b));

      // Also check sportsbook data — if it extends slightly beyond game-end
      // sources, include it. This prevents premature cutoff when ESPN data
      // is sparse (e.g., baseball chart cutting off at 8th inning while
      // sportsbooks have data through the 9th).
      let endTime = latestGameEnd;
      const MAX_EXTENSION_MS = 10 * 60 * 1000; // 10 min max extension
      if (history && history.length > 0) {
        const lastBetting = parseISO(history[history.length - 1].timestamp);
        if (lastBetting > latestGameEnd && lastBetting.getTime() - latestGameEnd.getTime() <= MAX_EXTENSION_MS) {
          endTime = lastBetting;
        }
      }

      // End AT the final snapshot — no trailing buffer (L2-131 / gotcha #22).
      // The old +5 min pad forward-filled a flat tail that read like the game
      // kept going after it ended.
      return new Date(endTime.getTime());
    }

    // No game-end sources — end at the last sportsbook snapshot.
    if (history && history.length > 0) {
      const lastBetting = parseISO(history[history.length - 1].timestamp);
      return new Date(lastBetting.getTime());
    }

    // Last resort: completedAt (backend timestamp, not ideal)
    if (completedAt) {
      return new Date(parseISO(completedAt).getTime());
    }

    return null;
  }, [isClosed, servedStatus, completedAt, espnHistory, winProbHistory, history]);

  /**
   * #6987 — THE END CUTOFF IS NOT A PROPERTY OF THE RANGE.
   *
   * `smartEndTime` answers "when did this game actually end". Only the START of
   * the window is a range choice — "All" opens before kick-off, "Since Start"
   * opens at it — because a game ends once, whichever tab you are looking at.
   *
   * It used to be applied inside the `timeRange !== "all"` arm of all five
   * filters below, so "All" drew every point the venues kept quoting after the
   * whistle. Measured on production 2026-09-19 on /events/14638896 (Chiefs
   * 31-10 Broncos, FINAL): ESPN, the stat model and the sportsbooks all stop at
   * 03:16Z with the home side on an exact `1.0`, while Kalshi (`0.99`) and
   * Polymarket (`0.9995`) poll for ten more minutes — which the backend blends
   * into ten trailing `aggregate_line` minutes at `0.999`. So the callout, which
   * reads the last drawn point of `primarySeriesKey`, ended on `1.0` in "Since
   * Start" and printed `100%`, and ended on `0.999` in "All" and printed
   * `>99%`. Not one point served two ways — two different points ten minutes
   * apart, with the tab a reader happened to land on deciding whether the chart
   * was willing to say the Chiefs had won.
   *
   * `GAME_END_SOURCES` above already encodes the reason: prediction markets
   * quote past the final whistle, which is exactly why they are excluded from
   * deriving the end. And `computeSharedChartDomain` already ends a completed
   * game's X-AXIS there in BOTH ranges, so this is the ink catching up with the
   * axis it is drawn on, not a new policy. The flat post-final tail is the one
   * L2-131 / gotcha #22 removed from the other end ("no trailing buffer — the
   * old +5 min pad forward-filled a flat tail that read like the game kept
   * going after it ended"); "All" simply never reached that code.
   *
   * 🔴 THE FLOOR IS LOAD-BEARING, AND IT IS WHY THIS IS A MEMO AND NOT A `&&`.
   * "All" is the window the chart RESETS TO when the live one draws nothing
   * (#6349, `nothingToDrawInLiveWindow`) — nothing rescues an empty "All". The
   * `completedAt` last-resort branch above is a backend processing timestamp
   * that can precede the data entirely (on /events/15300276 the same class of
   * field is a ticker-derived midnight 15h56m before the first point), and the
   * sportsbook-tail branch can too on a game whose only in-play series is a
   * prediction market. A cutoff with no point at or before it would not trim a
   * tail, it would delete the journey — so it is discarded, the same remedy and
   * the same reasoning as `computeSharedChartDomain`'s own FLOOR.
   */
  const rangeEndTime = useMemo(() => {
    if (endedWithoutResult && chartEndTime) return parseISO(chartEndTime);
    if (!smartEndTime) return null;
    const endMs = smartEndTime.getTime();
    const survives = (points?: { timestamp: string }[] | null): boolean =>
      !!points?.some((point) => parseISO(point.timestamp).getTime() <= endMs);
    if (survives(history)) return smartEndTime;
    if (survives(espnHistory)) return smartEndTime;
    if (survives(aggregateLine)) return smartEndTime;
    for (const points of Object.values(winProbHistory ?? {})) {
      if (survives(points)) return smartEndTime;
    }
    for (const points of Object.values(bookmakerHistory ?? {})) {
      if (survives(points)) return smartEndTime;
    }
    return null;
  }, [
    endedWithoutResult,
    chartEndTime,
    smartEndTime,
    history,
    espnHistory,
    aggregateLine,
    winProbHistory,
    bookmakerHistory,
  ]);

  /**
   * #7161 — THE CAP REACHED THE AXIS AND NEVER REACHED THE INK.
   *
   * The start of the window is the one the PARENT computed, in both tabs, and
   * only falls back to `commenceTime` when no parent supplied one.
   *
   * `computeSharedChartDomain` caps a completed game's "All" start to two hours
   * before kick-off, and builds `sharedTicks` and the `h:mm a` label format on
   * THAT window — deliberately, because a sub-12h window does not need a
   * date-qualified label (L2-163 Item 2c). But the "All" arm here passed `null`
   * for the start, so `chartData` kept every point the payload served while the
   * axis described five hours of it.
   *
   * Measured on production 2026-09-19, /events/14638896 (Chiefs 31-10 Broncos,
   * FINAL, 390px): the served series open 2026-05-12 and 4,017 of 4,607
   * `aggregate_line` points — 87% — fall before the day of the game. So the
   * categorical XAxis carried four MONTHS of categories under a format unique
   * only inside twelve hours, every tick string matched the FIRST category
   * bearing it, and the axis rendered `7:00 PM` at x=21 with `3:15 PM` at
   * x=257. A reader is told the game ran backwards. The ink agreed: 96% of the
   * drawn line's width was flat pre-season drift and the game itself was one
   * spike at the right edge, inside a y-axis (60–80%) scaled by the months, not
   * by the match.
   *
   * 🔴 THE CONTROL WAS ALREADY ON THE PAGE. `ScoreDifferentialChart` prunes its
   * points to `chartStartTime`/`chartEndTime` and, in the same frame, on the same
   * window, drew `3:15 PM · 5:00 PM · 7:00 PM · 8:16 PM` in order. Two charts,
   * one domain, one clipping and one not — which is why this is the ink catching
   * up with the axis it is drawn on, not a new policy.
   *
   * 🔴 THE FLOOR IS LOAD-BEARING, for the same reason `rangeEndTime`'s is. A
   * start cutoff with no point at or after it would not trim a pre-window slab,
   * it would delete the journey — and "All" is the window the chart RESETS TO
   * when the live one draws nothing (#6349), so nothing rescues an empty "All".
   * `computeSharedChartDomain` already declines to cap when nothing survives the
   * cap, and already widens an inverted window back to the full extent; this is
   * the same test applied where the ink is cut, so a domain arriving from
   * anywhere cannot blank the chart.
   */
  const rangeStartTime = useMemo(() => {
    const parentStart = chartStartTime ? parseISO(chartStartTime) : null;
    // #8215 — the same rule `computeSharedChartDomain` applies to `liveStart`, applied where this
    // chart cuts its own ink. This fallback is NOT dead code behind the parent's domain: the
    // fullscreen chart (`app/events/[id]/page.tsx`) passes no `chartStartTime` at all, so on a
    // Kalshi-clocked fixture it is this line, not the parent, that cut 525 points down to 4.
    // A served `false` means `commenceTime` is the expected resolution hour, so there is no start
    // to cut at — draw the whole extent rather than a window the match was not played in.
    // #6158 — the parent's domain opens a late start at the observed first period; this
    // fallback (the fullscreen chart) must open at the same instant, or the two views of one
    // chart disagree about when the game began.
    const observedStartMs =
      commenceTimeIsKickoff !== false ? observedPlayStartMs(commenceTime, periodBoundaries) : null;
    const commenceCut =
      commenceTime && commenceTimeIsKickoff !== false
        ? observedStartMs !== null
          ? new Date(observedStartMs)
          : parseISO(commenceTime)
        : null;
    const fallback =
      timeRange === "all"
        ? null
        : commenceCut
          ? commenceCut
          : commenceTimeIsKickoff === false
            ? null
            : new Date();
    const candidate = parentStart ?? fallback;
    if (!candidate || isNaN(candidate.getTime())) return null;
    const startMs = candidate.getTime();
    const survives = (points?: { timestamp: string }[] | null): boolean =>
      !!points?.some((point) => parseISO(point.timestamp).getTime() >= startMs);
    if (survives(history)) return candidate;
    if (survives(espnHistory)) return candidate;
    if (survives(aggregateLine)) return candidate;
    for (const points of Object.values(winProbHistory ?? {})) {
      if (survives(points)) return candidate;
    }
    for (const points of Object.values(bookmakerHistory ?? {})) {
      if (survives(points)) return candidate;
    }
    return null;
  }, [
    chartStartTime,
    timeRange,
    commenceTime,
    commenceTimeIsKickoff,
    periodBoundaries,
    history,
    espnHistory,
    aggregateLine,
    winProbHistory,
    bookmakerHistory,
  ]);

  /**
   * The one window every series is cut to, or `null` when there is nothing to
   * cut. Five filters used to spell this rule out for themselves and the end
   * half had already drifted out of one of them (#6987) — a rule written at
   * five call sites is a rule that can be wrong at one of them and right at the
   * other four, which is precisely how two tabs came to disagree about the same
   * finished game.
   */
  // A preview can re-evaluate the survival guards above without moving the
  // cutoff. Depend on its value, not the freshly allocated Date, so unchanged
  // source histories keep their filtered arrays and support classifications.
  const startMs = rangeStartTime ? rangeStartTime.getTime() : null;
  const endMs = rangeEndTime ? rangeEndTime.getTime() : null;
  const inChartRange = useMemo(() => {
    if (startMs === null && endMs === null) return null;
    return (timestamp: string): boolean => {
      const t = parseISO(timestamp).getTime();
      if (startMs !== null && t < startMs) return false;
      if (endMs !== null && t > endMs) return false;
      return true;
    };
  }, [startMs, endMs]);

  // Filter history to the chart window
  const filteredHistory = useMemo(() => {
    if (!history || history.length === 0) return [];
    if (!inChartRange) return history;
    return history.filter((point) => inChartRange(point.timestamp));
  }, [history, inChartRange]);

  // Filter bookmaker history to the chart window
  const filteredBookmakerHistory = useMemo(() => {
    if (!bookmakerHistory || Object.keys(bookmakerHistory).length === 0)
      return {};
    if (!inChartRange) return bookmakerHistory;
    const filtered: Record<string, BookmakerHistoryPoint[]> = {};
    for (const [bookmaker, points] of Object.entries(bookmakerHistory)) {
      filtered[bookmaker] = points.filter((point) =>
        inChartRange(point.timestamp)
      );
    }
    return filtered;
  }, [bookmakerHistory, inChartRange]);

  // Build the list of all sources to display (betting + model sources)
  const resolvedSources = useMemo((): ResolvedSource[] => {
    const sources: ResolvedSource[] = [];

    // Always include betting odds as a labeled source
    if (history && history.length > 0) {
      const bettingConfig = FALLBACK_SOURCE_CONFIG.betting;
      sources.push({
        key: "betting",
        dataKey: "homeDelta",
        displayName: bettingConfig.display_name,
        color: bettingConfig.color,
        dashPattern: bettingConfig.dash_pattern,
        type: bettingConfig.type,
        snapshotCount: history.length,
      });
    }

    if (winProbHistory && Object.keys(winProbHistory).length > 0) {
      for (const [key, points] of Object.entries(winProbHistory)) {
        if (points.length === 0) continue;

        // Hide stat model when most data points used wall-clock estimation
        // (imprecise fallback for games where ESPN name matching fails).
        if (key === "stat_model" && points.length >= 3) {
          const wallClockCount = points.filter(
            (p) => p.game_state?.time_source === "wall_clock"
          ).length;
          if (wallClockCount > points.length * 0.5) continue;
        }

        const meta = winProbSources?.[key];
        const fallback = FALLBACK_SOURCE_CONFIG[key];
        sources.push({
          key,
          dataKey: `wp_${key}_delta`,
          // #2442: registry first. The payload serves `"Betting Odds"` for
          // the sportsbook source, and a runtime string is invisible to the
          // shipped-copy scan — so the name is resolved here, not trusted.
          displayName: sourceLabel(key, meta?.display_name ?? fallback?.display_name ?? key),
          color: meta?.color ?? fallback?.color ?? "#6b7280",
          dashPattern: meta?.dash_pattern ?? fallback?.dash_pattern ?? "4 4",
          type: meta?.type ?? fallback?.type ?? "model",
          snapshotCount: points.length,
        });
      }
    } else if (espnHistory && espnHistory.length > 0) {
      sources.push({
        key: "espn",
        dataKey: "espnDelta",
        displayName: "ESPN",
        color: "#f97316",
        dashPattern: "6 3",
        type: "model",
        snapshotCount: espnHistory.length,
      });
    }

    return sources;
  }, [history, winProbHistory, winProbSources, espnHistory]);

  // Non-betting sources
  const nonBettingSources = useMemo(
    () => resolvedSources.filter((s) => s.key !== "betting"),
    [resolvedSources]
  );

  // ── Display mode detection ──
  // Multi-source mode: when we have at least 1 non-betting source with data
  const isMultiSource = nonBettingSources.length > 0;

  // Filter win prob history to the chart window
  const filteredWinProbHistory = useMemo(() => {
    if (!winProbHistory || Object.keys(winProbHistory).length === 0) return {};
    if (!inChartRange) return winProbHistory;
    const filtered: Record<string, WinProbHistoryPoint[]> = {};
    for (const [source, points] of Object.entries(winProbHistory)) {
      filtered[source] = points.filter((point) =>
        inChartRange(point.timestamp)
      );
    }
    return filtered;
  }, [winProbHistory, inChartRange]);

  // Filter ESPN history (legacy fallback) to the chart window
  const filteredEspnHistory = useMemo(() => {
    if (!espnHistory || espnHistory.length === 0) return [];
    if (!inChartRange) return espnHistory;
    return espnHistory.filter((point) => inChartRange(point.timestamp));
  }, [espnHistory, inChartRange]);

  // #8565 — same window as the ESPN rows it sits beside in the score carry.
  const filteredScoreHistory = useMemo(() => {
    if (!scoreHistory || scoreHistory.length === 0) return [];
    if (!inChartRange) return scoreHistory;
    return scoreHistory.filter((point) => inChartRange(point.timestamp));
  }, [scoreHistory, inChartRange]);

  // Filter aggregate line — use commenceTime (not smartStartTime) because the
  // aggregate line is already a clean backend-computed weighted median without
  // the noisy flat pre-game data that smartStartTime is designed to skip.
  const filteredAggregateLine = useMemo(() => {
    if (!aggregateLine || aggregateLine.length === 0) return [];
    if (!inChartRange) return aggregateLine;
    return aggregateLine.filter((point) => inChartRange(point.timestamp));
  }, [aggregateLine, inChartRange]);

  // ── #1003: the blend line is the BACKEND blend, or it is nothing ──
  // `bainLuckDelta` used to fall back to an unweighted frontend mean of whatever
  // per-source series happened to be loaded, and still rendered under the
  // "Bain Luck (aggregated)" name. An unweighted mean is NOT the blend —
  // production weights are betting 3.0, ESPN 1.5, stat_model 1.0,
  // Kalshi/Polymarket/MLB 0.8 — so that line, its tooltip row, its callout and
  // the live hero it feeds via `onActivePointChange` could all print a number
  // the hero and the Discover card never show. Standing ruling #1 is
  // card == hero == chart, one number per question, and a fabricated mean
  // wearing the blend's name is the 57-vs-20 bug with better manners.
  //
  // The two gates disagreed by construction, which is why the path existed:
  // the backend emits `aggregate_line` only when `len(agg_sources) > 1`
  // (bookmaker consensus counts as one), while the chart drew the aggregated
  // line whenever `nonBettingSources.length > 0` (bookmakers do not count).
  //
  // Now: no backend blend, no blend line. The chart falls back to the same
  // primary series it uses in sportsbooks-only mode, which is a real measured
  // source that is labelled as itself.
  //
  // #8066 adds the third gate: the points must be the BACKEND's blend. The
  // live stream hands the page real published blend values for a single-source
  // event too, and `mergeLiveChartHistory` puts them in the same array — so
  // "there are aggregate points" stopped meaning "the backend blended this
  // event" the moment #920 shipped. The hero still reads those points; the
  // chart does not draw a blend line out of them.
  const showBlendLine =
    isMultiSource && backendBlendServed && filteredAggregateLine.length > 0;

  // #4974 slice 1 — the recorded checkpoints, or null for today's chart. Only
  // where the blend line is drawn (they ARE the blend's recorded values) and
  // only on a finished game: a live chart keeps its motion exactly. When
  // `atlasMode` is active (#11974 / #12615), the chart draws the continuous
  // blend line (`— Change`) and the recorded minute marks via `AtlasOddsChartMarksLayer`.
  const checkpoints = useMemo(
    () =>
      !atlasMode && showBlendLine && isClosed && !isLive
        ? eligibleCheckpoints(publications, { finished: true })
        : null,
    [atlasMode, showBlendLine, isClosed, isLive, publications],
  );
  const checkpointWindow = useMemo(
    () => (checkpoints ? recordedWindow(checkpoints) : null),
    [checkpoints],
  );

  // The primary series every "what is the number here" reader uses: the fill
  // gradient, the lead-change count, the current-probability callout, and the
  // hover payload sent to the live hero. Single definition so those four can
  // never disagree about which line the chart is actually about.
  const primarySeriesKey: string = showBlendLine
    ? "bainLuckDelta"
    : history && history.length > 0
      ? "homeDelta"
      : nonBettingSources.length > 0
        ? nonBettingSources[0].dataKey
        : "homeDelta";

  /**
   * The primary series' value at one chart point, or null where it has none
   * (#3425).
   *
   * The three readers below each used to test the raw property against `null`,
   * which is not the same question. `ensurePoint` seeds only `homeDelta`,
   * `espnDelta` and `bainLuckDelta`, so when `primarySeriesKey` is a per-source
   * key — every single-source chart, since that branch picks
   * `nonBettingSources[0].dataKey` — a gap-filled minute carries no such
   * property at all and reads `undefined`. Forward-fill does not cover it
   * either: minutes BEFORE the first real point have no `lastKnown` to carry,
   * and a shared domain routinely opens before the data (a ticker-derived
   * `commence_time` put 15h56m of them in front of /events/15300276).
   *
   * `undefined !== null` is true, so the old guards admitted it and a
   * `(v): v is number` annotation asserted it was a number. `Math.max` of that
   * is NaN, which is how every event page emitted
   * `<stop offset="NaN">` — eight-plus console errors a load, and a fill the
   * browser then declined to paint.
   */
  const primaryValueAt = (pt: ChartDataPoint): number | null => {
    const v = pt[primarySeriesKey];
    return typeof v === "number" && Number.isFinite(v) ? v : null;
  };

  const useNewWinProbData = Object.keys(filteredWinProbHistory).length > 0;
  const bookmakers = useMemo(
    () => Object.keys(filteredBookmakerHistory),
    [filteredBookmakerHistory]
  );

  /**
   * Every ChartDataPoint key this chart can draw as a line.
   *
   * One list, two readers: the forward-fill below carries these keys across
   * gap-filled minutes, and `filteredPeriodBoundaries` uses them to find where
   * the ink actually starts. Those two must agree — a key the chart plots but
   * the boundary guard does not know about would let a chip sit left of the
   * line, and a key the guard counts but nothing plots would put one over blank
   * axis (CERT-1984). Keeping them one definition is the guarantee.
   */
  const plottedProbKeys = useMemo(() => {
    const keys = ["homeDelta", "bainLuckDelta", "espnDelta"];
    for (const source of nonBettingSources) keys.push(source.dataKey);
    for (const bookmaker of Object.keys(filteredBookmakerHistory)) {
      keys.push(`${bookmaker}_delta`);
    }
    return keys;
  }, [nonBettingSources, filteredBookmakerHistory]);

  /**
   * #7878 — which minutes each observation series actually supports.
   *
   * Keyed by the same dataKeys `plottedProbKeys` lists (minus the blend: the
   * backend blend has its own edge policy, #3898/#3911, and is not a reading
   * of any one source). Judged per series against its own in-game cadence —
   * the policy and its limits are documented in `lib/chartObservationSupport`.
   * The forward-fill below consults this so a carried value never runs past
   * a stale right edge (a TRAILING interval), and the tooltip and the
   * stale-edge caption read it to say how old the line's last reading is.
   * #11929: an INTERIOR interval is drawn through like any other segment.
   */
  const observationSupport = useMemo((): Record<string, SeriesSupport> => {
    const gameStartMs = commenceTime ? parseISO(commenceTime).getTime() : NaN;
    const timestampsMs: number[] = [];
    const series: Record<string, SupportObservation[]> = {};
    const push = (key: string, obs: SupportObservation) => {
      (series[key] ??= []).push(obs);
      timestampsMs.push(obs.atMs);
    };
    for (const p of filteredHistory) {
      push("homeDelta", {
        atMs: parseISO(p.timestamp).getTime(),
        observedUntilMs: p.valid_until ? parseISO(p.valid_until).getTime() : undefined,
      });
    }
    for (const [bookmaker, points] of Object.entries(filteredBookmakerHistory)) {
      for (const p of points) {
        push(`${bookmaker}_delta`, {
          atMs: parseISO(p.timestamp).getTime(),
          observedUntilMs: p.valid_until ? parseISO(p.valid_until).getTime() : undefined,
        });
      }
    }
    // The served evidence contract, when there is one, judges the win-prob
    // series by what each point says it is, at the served resolution — the
    // cadence heuristic and `valid_until` are not consulted for those keys.
    // Sportsbook and legacy ESPN series are not classified by the producer and
    // keep the heuristic.
    const contractS = evidenceResolutionS(evidenceContract);
    const contractKeys = new Set<string>();
    if (useNewWinProbData && contractS !== null) {
      for (const [sourceKey, points] of Object.entries(filteredWinProbHistory)) {
        const key = `wp_${sourceKey}_delta`;
        contractKeys.add(key);
        for (const p of points) {
          const obs = contractObservation(p);
          if (obs) push(key, obs);
        }
      }
    } else if (useNewWinProbData) {
      for (const [sourceKey, points] of Object.entries(filteredWinProbHistory)) {
        for (const p of points) {
          // The settled terminal point (`game_state.final`) is a real endpoint
          // — the outcome — and stays an observation. Only the synthesised
          // live edge is a delivery time.
          push(`wp_${sourceKey}_delta`, {
            atMs: parseISO(p.timestamp).getTime(),
            observedUntilMs: p.valid_until ? parseISO(p.valid_until).getTime() : undefined,
            synthetic: p.live_edge === true,
          });
        }
      }
    } else {
      for (const p of filteredEspnHistory) {
        push("espnDelta", { atMs: parseISO(p.timestamp).getTime() });
      }
    }
    // The right edge the forward-fill will carry to: the parent's shared
    // domain when there is one, else the last timestamp this chart holds —
    // the same two branches `chartData` uses below.
    //
    // FINISHED GAMES HAVE NO STALE EDGE. A trailing hole is "the right edge
    // is now and this source has not spoken for a while" — a live-page
    // claim. On a completed game the right edge is the end of the game, and
    // a market that stopped quoting when the venue settled (measured on
    // 15316298: Kalshi and Polymarket end 04:24Z, ESPN's post-final echoes
    // run to 04:48Z) is finished, not stale; captioning it "none since" would
    // read as an outage warning on a game that is over. So the trailing
    // anchor is withheld once the game is closed, and the settled tail keeps
    // today's behaviour (#922's domain). Interior holes are still classified,
    // but since #11929 nothing reads them: they are drawn like any segment.
    let domainEndMs: number | null = null;
    if (isClosed) {
      domainEndMs = null;
    } else if (chartEndTime) {
      domainEndMs = parseISO(chartEndTime).getTime();
    } else if (timestampsMs.length > 0) {
      domainEndMs = Math.max(...timestampsMs);
    }
    const out: Record<string, SeriesSupport> = {};
    for (const [key, obs] of Object.entries(series)) {
      out[key] = classifySeriesSupport(obs, {
        gameStartMs: Number.isFinite(gameStartMs) ? gameStartMs : null,
        domainEndMs: domainEndMs !== null && Number.isFinite(domainEndMs) ? domainEndMs : null,
        evidenceResolutionS: contractKeys.has(key) ? contractS : null,
      });
    }
    return out;
  }, [filteredHistory, filteredBookmakerHistory, filteredWinProbHistory, filteredEspnHistory, filteredScoreHistory, useNewWinProbData, commenceTime, chartEndTime, isClosed, evidenceContract]);

  // #11356 — with Sources closed over the blend no source line is drawn, so
  // nothing may describe one (the tooltip's stale-edge notes, the stale caption).
  const sourcesHiddenBehindBlend = showBlendLine && !legendExpanded;

  /** Series whose line ends before the chart does, with nothing observed since. */
  const staleTrailingEdges = useMemo(() => {
    const out: Array<{ key: string; displayName: string; color: string; interval: UnsupportedInterval }> = [];
    if (sourcesHiddenBehindBlend) return out;
    for (const source of resolvedSources) {
      const support = observationSupport[source.dataKey];
      const trailing = support?.unsupported.find((iv) => iv.kind === "trailing");
      if (trailing) out.push({ key: source.key, displayName: source.displayName, color: source.color, interval: trailing });
    }
    return out;
  }, [resolvedSources, observationSupport, sourcesHiddenBehindBlend]);

  // Transform data: convert probabilities to delta from 50%
  // Bucket by minute so each category label is unique (see `labelFormat`,
  // #3419) — required for
  // Recharts ReferenceLine (period markers) to match categorical XAxis values.
  const chartData: ChartDataPoint[] = useMemo(() => {
    // #10090 — this transform's own timestamp→ms reuse; see the helper.
    const chartTimestampMs = createChartTimestampMs();
    const dataMap = new Map<string, ChartDataPoint>();
    // Explicit source withdrawal ends carry; seeded empty minutes do not.
    const withdrawn = new Map<string, Set<string>>();

    const ensurePoint = makeEnsurePoint<ChartDataPoint>(dataMap, () => ({
      homeDelta: null,
      espnDelta: null,
      bainLuckDelta: null,
    }), labelFormat);

    const soccerThreeWaySpecs: Array<{
      awayKey: string;
      drawKey: string;
      supportKey: string;
      weight: number;
    }> = [];

    // Add aggregate data points (betting odds consensus). Values are the raw
    // home win probability on a 0–100 axis (single-axis, not ±50 delta).
    let hasBettingThreeWay = false;
    for (const point of filteredHistory) {
      const delta =
        point.home_probability !== null
          ? homeProbToChartAxis(point.home_probability)
          : null;

      const dp = ensurePoint(point.timestamp);
      dp.homeDelta = delta;

      const threeWay = awayWithheld ? extractThreeWaySample(point, sportKey) : null;
      if (threeWay) {
        hasBettingThreeWay = true;
        dp.__s3_betting_away = homeProbToChartAxis(threeWay.away);
        dp.__s3_betting_draw = homeProbToChartAxis(threeWay.draw);
      }

      // Expand valid_until
      if (point.valid_until) {
        const endTime = parseISO(point.valid_until);
        const startTime = parseISO(point.timestamp);
        if (endTime.getTime() - startTime.getTime() > 60000 &&
            (!endedWithoutResult || !inChartRange || inChartRange(point.valid_until))) {
          const endDp = ensurePoint(point.valid_until);
          if (endDp.homeDelta === null) endDp.homeDelta = delta;
          if (threeWay) {
            if (endDp.__s3_betting_away === undefined) {
              endDp.__s3_betting_away = homeProbToChartAxis(threeWay.away);
            }
            if (endDp.__s3_betting_draw === undefined) {
              endDp.__s3_betting_draw = homeProbToChartAxis(threeWay.draw);
            }
          }
        }
      }
    }
    if (hasBettingThreeWay) {
      soccerThreeWaySpecs.push({
        awayKey: "__s3_betting_away",
        drawKey: "__s3_betting_draw",
        supportKey: "homeDelta",
        weight: 3.0,
      });
    }

    // Add bookmaker lines (single line per bookmaker - home prob delta)
    for (const [bookmaker, points] of Object.entries(
      filteredBookmakerHistory
    )) {
      for (const point of points) {
        const delta =
          point.home_probability !== null
            ? homeProbToChartAxis(point.home_probability)
            : null;

        const dp = ensurePoint(point.timestamp);
        dp[`${bookmaker}_delta`] = delta;

        // Expand valid_until
        if (point.valid_until) {
          const endTime = parseISO(point.valid_until);
          const startTime = parseISO(point.timestamp);
          if (endTime.getTime() - startTime.getTime() > 60000 &&
              (!endedWithoutResult || !inChartRange || inChartRange(point.valid_until))) {
            const endDp = ensurePoint(point.valid_until);
            if (endDp[`${bookmaker}_delta`] === undefined) {
              endDp[`${bookmaker}_delta`] = delta;
            }
          }
        }
      }
    }

    // Ensure all bookmaker keys exist on all data points
    const allBookmakers = Object.keys(filteredBookmakerHistory);
    const allPoints = Array.from(dataMap.values());
    for (const point of allPoints) {
      for (const bookmaker of allBookmakers) {
        if (point[`${bookmaker}_delta`] === undefined) {
          point[`${bookmaker}_delta`] = null;
        }
      }
    }

    // Add win probability source data (new multi-source or legacy ESPN)
    if (useNewWinProbData) {
      for (const [sourceKey, points] of Object.entries(filteredWinProbHistory)) {
        const dataKey = `wp_${sourceKey}_delta`;
        const awayKey = `__s3_wp_${sourceKey}_away`;
        const drawKey = `__s3_wp_${sourceKey}_draw`;
        let hasSourceThreeWay = false;
        for (const point of points) {
          const delta =
            point.home_probability !== null
              ? homeProbToChartAxis(point.home_probability)
              : null;
          const threeWay = awayWithheld ? extractThreeWaySample(point, sportKey) : null;

          const dp = ensurePoint(point.timestamp);
          if (delta === null && point.game_state?.live_source_withdrawal === true) {
            // Keep the last real reading in this minute, then lift the pen.
            // A null vertex must not erase an in-minute price and resurrect
            // the previous minute through the ordinary gap fill (#11272).
            const keys = withdrawn.get(dp.timestamp) ?? new Set<string>();
            keys.add(dataKey);
            keys.add(awayKey);
            keys.add(drawKey);
            withdrawn.set(dp.timestamp, keys);
            if (typeof dp[dataKey] !== "number") dp[dataKey] = null;
          } else if (delta !== null) {
            dp[dataKey] = delta;
            withdrawn.get(dp.timestamp)?.delete(dataKey);
            if (threeWay) {
              hasSourceThreeWay = true;
              dp[awayKey] = homeProbToChartAxis(threeWay.away);
              dp[drawKey] = homeProbToChartAxis(threeWay.draw);
              withdrawn.get(dp.timestamp)?.delete(awayKey);
              withdrawn.get(dp.timestamp)?.delete(drawKey);
            }
          } else if (!withdrawn.get(dp.timestamp)?.has(dataKey)) {
            dp[dataKey] = null;
          }
        }
        if (hasSourceThreeWay) {
          const w =
            sourceKey === "espn" ? 1.5 : sourceKey === "stat_model" ? 1.0 : 0.8;
          soccerThreeWaySpecs.push({
            awayKey,
            drawKey,
            supportKey: dataKey,
            weight: w,
          });
        }
      }

      // Ensure all source keys exist on all data points
      const allDataPoints = Array.from(dataMap.values());
      for (const point of allDataPoints) {
        for (const source of nonBettingSources) {
          if (point[source.dataKey] === undefined) {
            point[source.dataKey] = null;
          }
        }
      }
    } else {
      // Legacy ESPN data
      for (const point of filteredEspnHistory) {
        const delta =
          point.home_probability !== null
            ? homeProbToChartAxis(point.home_probability)
            : null;

        const dp = ensurePoint(point.timestamp);
        dp.espnDelta = delta;
      }
    }

    // ── Compute Bain Luck aggregated line (multi-source mode) ──
    // The backend aggregate_line is a weighted median with staleness decay —
    // the same blend the hero and the Discover card render.
    // #1003: ONLY the backend-computed aggregate line. There is deliberately no
    // frontend fallback — see `showBlendLine` above. If the backend did not
    // compute a blend, `bainLuckDelta` stays null and no blend line is drawn.
    if (showBlendLine) {
      for (const point of filteredAggregateLine) {
        const delta = homeProbToChartAxis(point.home_probability);
        const dp = ensurePoint(point.timestamp);
        if (!insideRecordedWindow(chartTimestampMs(dp.timestamp), checkpointWindow)) {
          dp.bainLuckDelta = delta;
          dp.bainLuckAt = point.timestamp;
        }
      }
    }

    // ── Enrich chart points with game state (score, period, clock) ──
    // ESPN history first, win-prob `game_state` as the secondary source; each
    // field stamped by the row that observed it (#925). Moved verbatim into
    // `stampObservedGameState` (#8565) so the play/score guard runs this code.
    stampObservedGameState(
      dataMap,
      filteredEspnHistory,
      useNewWinProbData ? Object.values(filteredWinProbHistory) : null,
    );

    // Map scoring plays onto chart data points — at or after the play's
    // minute, so the point's readout already includes the play (#8565,
    // `attachScoringPlays`); the nearest-point rule put the 17–34 touchdown on
    // a point still carrying 17–27.
    if (Array.isArray(scoringPlays) && scoringPlays.length > 0) {
      const sortedPoints = Array.from(dataMap.values()).sort(
        (a, b) => chartTimestampMs(a.timestamp) - chartTimestampMs(b.timestamp)
      );
      attachScoringPlays(sortedPoints, scoringPlays);
    }

    // Fill missing minutes for uniform x-axis spacing.
    // Both OddsChart and ScoreDifferentialChart use categorical XAxis where
    // each category gets equal pixel width. Without filling gaps, the charts
    // have non-linear x-axes (chunks of time appear compressed or expanded).
    // Filling every minute ensures linear time and identical category sets.
    {
      let first: Date | null = null;
      let last: Date | null = null;

      if (chartStartTime && chartEndTime) {
        // Use shared domain from parent for perfect chart alignment
        first = parseISO(chartStartTime);
        last = parseISO(chartEndTime);
      } else {
        const allTimestamps = Array.from(dataMap.keys()).sort();
        if (allTimestamps.length >= 2) {
          first = parseISO(allTimestamps[0]);
          last = parseISO(allTimestamps[allTimestamps.length - 1]);
        }
      }

      if (first && last) {
        fillMinuteGaps(first, last, ensurePoint);
      }
    }

    // Ensure period boundary timestamps exist as chart data points.
    // ReferenceLine on a categorical x-axis only renders when the x value
    // matches an existing category. Without this, boundaries that fall
    // between data points silently vanish.
    if (periodBoundaries && periodBoundaries.length > 0) {
      for (const b of periodBoundaries) {
        if (!endedWithoutResult || !inChartRange || inChartRange(b.timestamp)) {
          ensurePoint(b.timestamp);
        }
      }
    }

    // Forward-fill probability data: carry last known value through gap-filled
    // minutes so lines appear continuous instead of showing visual gaps.
    // Without this, gap-filled minutes have null deltas and Recharts must rely
    // on connectNulls to draw a thin interpolation — which can look broken
    // when there are many consecutive nulls (e.g., sparse MLB betting data).
    // Forward-filling is semantically correct: the probability IS the last
    // known value until a new data point arrives.
    const sorted = Array.from(dataMap.values()).sort(
      (a, b) => chartTimestampMs(a.timestamp) - chartTimestampMs(b.timestamp)
    );

    // Every key this chart draws (see `plottedProbKeys`) gets forward-filled.
    const soccerCarryKeys = soccerThreeWaySpecs.flatMap((s) => [s.awayKey, s.drawKey]);
    const probKeys = [...plottedProbKeys, ...soccerCarryKeys];

    const lastKnown: Record<string, number | null> = {};
    for (const key of probKeys) {
      lastKnown[key] = null;
    }
    let prevRowMs: number | null = null;
    // #10090: the point a carried blend value came from travels with it.
    let lastBlendAt: string | undefined;
    for (const pt of sorted) {
      // #4974 slice 1 — inside the recorded window the legacy blend is not
      // drawn: the checkpoints are. The writer above already skips the window;
      // here nothing is carried into it or across it. The test is the span from
      // the previous row to this one, not this row alone: a window inside one
      // minute has no row of its own, and a value carried from the row before
      // it into the row after it would bridge it all the same.
      const rowMs = chartTimestampMs(pt.timestamp);
      const touchesCheckpointWindow = spanTouchesRecordedWindow(prevRowMs ?? rowMs, rowMs, checkpointWindow);
      const inCheckpointWindow = insideRecordedWindow(rowMs, checkpointWindow);
      prevRowMs = rowMs;
      for (const key of probKeys) {
        if (touchesCheckpointWindow && key === "bainLuckDelta") {
          lastKnown[key] = null;
          if (inCheckpointWindow) continue;
        }
        const val = pt[key];
        if (withdrawn.get(pt.timestamp)?.has(key)) {
          lastKnown[key] = null;
          continue;
        }
        if (typeof val === "number") {
          lastKnown[key] = val;
          if (key === "bainLuckDelta") lastBlendAt = pt.bainLuckAt;
        } else if (lastKnown[key] !== null) {
          pt[key] = lastKnown[key];
          if (key === "bainLuckDelta") pt.bainLuckAt = lastBlendAt;
        }
      }
    }

    // #7878 — THE CARRY HAS A BOUND AT THE RIGHT EDGE ONLY. A TRAILING
    // unsupported interval (see `observationSupport`) is a live line whose
    // source has stopped reporting: every minute after its last observation
    // is withdrawn again, so the line ends ON that observation instead of
    // being drawn on to "now" — there is no far end to reach.
    //
    // #11929 (Alex, 2026-11-04 12:09 PT) SUPERSEDES #7878's interior-hole
    // contract: "A solid line through unobserved time. A hole between two
    // observations is drawn like any other segment of that line (the chart's
    // normal interpolation): no bridge, no dotted treatment, no label." So an
    // INTERIOR interval keeps the forward-fill above — the carried value runs
    // to the next observation and the `type="linear"` line steps to it on that
    // minute, exactly as it does between any two adjacent observations. No
    // break, no connector, nothing in the tooltip names the stretch.
    const supportTargetKeys = new Map<string, string[]>();
    for (const key of plottedProbKeys) {
      supportTargetKeys.set(key, [key]);
    }
    for (const spec of soccerThreeWaySpecs) {
      const existing = supportTargetKeys.get(spec.supportKey) ?? [];
      existing.push(spec.awayKey, spec.drawKey);
      supportTargetKeys.set(spec.supportKey, existing);
    }
    for (const [supportKey, targetKeys] of supportTargetKeys.entries()) {
      const support = observationSupport[supportKey];
      if (!support) continue;
      for (const iv of support.unsupported) {
        if (iv.kind !== "trailing") continue;
        const fromMinute = Math.floor(iv.fromMs / 60_000) * 60_000;
        for (const pt of sorted) {
          // Every minute after the last reading is withdrawn, live edge
          // included.
          if (chartTimestampMs(pt.timestamp) > fromMinute) {
            for (const tk of targetKeys) pt[tk] = null;
          }
        }
      }
    }

    // Ruling 211-A: populate blended/primary three-way soccer columns (`soccerHomeDelta`,
    // `soccerDrawDelta`, `soccerAwayDelta`) on 0–100 whenever genuine 3-way observations exist.
    if (awayWithheld && soccerThreeWaySpecs.length > 0) {
      for (const pt of sorted) {
        const homeVal = primaryValueAt(pt);
        if (homeVal === null) {
          pt.soccerHomeDelta = null;
          pt.soccerDrawDelta = null;
          pt.soccerAwayDelta = null;
          continue;
        }
        let wSum = 0;
        let awayWeighted = 0;
        let drawWeighted = 0;
        for (const spec of soccerThreeWaySpecs) {
          const a = pt[spec.awayKey];
          const d = pt[spec.drawKey];
          if (typeof a === "number" && Number.isFinite(a) && typeof d === "number" && Number.isFinite(d)) {
            wSum += spec.weight;
            awayWeighted += spec.weight * a;
            drawWeighted += spec.weight * d;
          }
        }
        if (wSum > 0) {
          const rawAway = awayWeighted / wSum;
          const rawDraw = drawWeighted / wSum;
          const norm = normalizeSoccerThreeWayPercents(homeVal, rawDraw, rawAway, {
            preserveHome: showBlendLine,
          });
          if (norm) {
            pt.soccerHomeDelta = norm.home;
            pt.soccerDrawDelta = norm.draw;
            pt.soccerAwayDelta = norm.away;
          } else {
            pt.soccerHomeDelta = null;
            pt.soccerDrawDelta = null;
            pt.soccerAwayDelta = null;
          }
        } else {
          pt.soccerHomeDelta = null;
          pt.soccerDrawDelta = null;
          pt.soccerAwayDelta = null;
        }
      }
    }

    // Forward-fill game state: carry most recent score/period/clock to
    // subsequent points, dating each field by the row that actually observed
    // it (#925 — `lib/chartGameState.ts`, pure and tested; this component is
    // its only mounted consumer). `_clockApprox` keeps the meaning it has had
    // since `8bf2bf8d`; the period/score flags and the three `_*ObservedAt`
    // stamps are what let `GamePlayCard` say how old a carried readout is.
    // #8565 — `score_history` joins the score carry, dated by its own
    // timestamp: the server stamps plays from it (#8501), so a readout that
    // skipped it printed a play beside the score from before it.
    foldScoreObservations(sorted, filteredScoreHistory);
    carryGameStateForward(sorted);

    return sorted;
  // #1003: `resolvedSources` and `isMultiSource` dropped — both were read only
  // by the naive-mean fallback that no longer exists. `showBlendLine` added: it
  // now decides whether `bainLuckDelta` is written at all. (`timeRange` is also
  // unread here, but it predates this change and is left alone.)
  }, [filteredHistory, filteredBookmakerHistory, filteredWinProbHistory, filteredEspnHistory, useNewWinProbData, nonBettingSources, showBlendLine, filteredAggregateLine, scoringPlays, timeRange, periodBoundaries, plottedProbKeys, observationSupport, checkpointWindow, awayWithheld, sportKey, endedWithoutResult, inChartRange, chartStartTime, chartEndTime]);

  const hasSoccerThreeLines = useMemo(
    () =>
      awayWithheld &&
      chartData.some(
        (pt) =>
          typeof pt.soccerHomeDelta === "number" &&
          typeof pt.soccerDrawDelta === "number" &&
          typeof pt.soccerAwayDelta === "number",
      ),
    [awayWithheld, chartData],
  );

  // Report the chart's actual rendered time domain to parent so
  // ScoreDifferentialChart can match its x-axis exactly.
  useEffect(() => {
    if (!onRenderedDomain || chartData.length === 0) return;
    const first = chartData[0].timestamp;
    const last = chartData[chartData.length - 1].timestamp;
    onRenderedDomain(first, last);
  }, [chartData, onRenderedDomain]);

  // #4974 slice 1 — the legacy blend's two sides of the recorded window, as
  // readers of the one `bainLuckDelta` column (null when no window is shown).
  const legacyBlendSides = useMemo(() => {
    if (!checkpointWindow) return null;
    const { startMs, endMs } = checkpointWindow;
    const side = (key: string, keep: (ms: number) => boolean) => ({
      key,
      read: (pt: ChartDataPoint): number | null => {
        const v = pt.bainLuckDelta;
        return typeof v === "number" && keep(parseISO(pt.timestamp).getTime()) ? v : null;
      },
    });
    return [
      side("blend-before-recorded-window", (ms) => ms < startMs),
      side("blend-after-recorded-window", (ms) => ms > endMs),
    ];
  }, [checkpointWindow]);
  // #11356 — the drawn line(s) the end callout labels, as the `dataKey`s the
  // `<Line>`s below are given: the blend (or its two #4974 sides), else the
  // primary series. The callout's label steps off this ink at the frame.
  const calloutLineKeys: ReadonlyArray<unknown> = showBlendLine
    ? legacyBlendSides
      ? legacyBlendSides.map((side) => side.read)
      : ["bainLuckDelta"]
    : [primarySeriesKey];

  // #4974 slice 1 — each row's minute, and the checkpoints that land on the
  // drawn axis (inside this range's window and the rows' extent), each with the
  // row whose minute holds it. A checkpoint outside them is neither drawn nor
  // readable; the served vertex fields are carried unchanged.
  const rowStartMs = useMemo(
    () => chartData.map((pt) => parseISO(pt.timestamp).getTime()),
    [chartData],
  );
  const drawableCheckpoints = useMemo((): DrawnCheckpoint[] => {
    if (!checkpoints || rowStartMs.length === 0) return [];
    const endExclusive = rowStartMs[rowStartMs.length - 1] + 60_000;
    const out: DrawnCheckpoint[] = [];
    for (const vertex of checkpoints) {
      if (inChartRange && !inChartRange(vertex.t)) continue;
      if (vertex.tMs >= endExclusive) continue;
      const rowIndex = rowIndexAt(vertex.tMs, rowStartMs);
      if (rowIndex === null) continue;
      out.push({ ...vertex, rowIndex });
    }
    return out;
  }, [checkpoints, rowStartMs, inChartRange]);

  // ═══ #11356 — ONE LINE BETWEEN THE TWO TEAM POLES ═══
  //
  // Where the backend blend is drawn, it is the only line on the plot until
  // the reader opens Sources. The per-source lines used to be painted faint
  // underneath it (and #9483 added a second, complementary copy of the blend
  // on NFL pages), and the axis was sized to all of them — so a hidden or
  // near-invisible vendor line, or the blend read upside down, set the zoom
  // for the one line a reader came to follow. Alex (#11356, /events/14780562):
  // opening Sources swapped one chart for another.
  //
  // Now the blend's line keeps its colour, weight and orientation in every
  // state; Sources adds the vendor lines over the SAME time window, plot box
  // and gutter, and re-fits the vertical window to what it added; Hide returns
  // to the blend's own window. With no blend drawn (one source, sportsbooks
  // only) nothing here changes: every line is still drawn and still sized.
  const sourceLinesShown = isMultiSource && (!showBlendLine || legendExpanded);

  /**
   * #11356 — the keys whose INK sizes the vertical window, which is the set of
   * lines actually drawn. The blend collapsed: the blend alone. Sources open:
   * the blend and each admitted source line now visible. No blend: today's
   * list, unchanged. A key the chart does not draw never widens the axis —
   * that was how a hidden line flattened the visible one.
   */
  const axisProbKeys = useMemo(() => {
    if (!showBlendLine) return plottedProbKeys;
    if (!legendExpanded) return ["bainLuckDelta"];
    return ["bainLuckDelta", ...resolvedSources.map((s) => s.dataKey)];
  }, [showBlendLine, legendExpanded, plottedProbKeys, resolvedSources]);



  /**
   * The extent of the DRAWN LINE — the first and last category actually
   * carrying a plotted value — as opposed to `chartData`'s extent, which also
   * holds null-valued odds buckets, gap-filled minutes and marker timestamps
   * this component inserts itself (CERT-1984).
   */
  const drawnExtent = useMemo(() => {
    const isDrawn = (p: ChartDataPoint) =>
      plottedProbKeys.some((key) => typeof p[key] === "number");
    const first = chartData.findIndex(isDrawn);
    if (first === -1) return null;
    let last = chartData.length - 1;
    while (last > first && !isDrawn(chartData[last])) last--;
    return {
      firstIdx: first,
      lastIdx: last,
      startMs: parseISO(chartData[first].timestamp).getTime(),
      endMs: parseISO(chartData[last].timestamp).getTime(),
    };
  }, [chartData, plottedProbKeys]);

  // #6349 — THE "SINCE START" SELF-RESET IS AN EFFECT, NOT A RENDER-TIME CALL.
  // It used to sit inside the early return below and call `handleTimeRangeChange`
  // — which on the event page is the PARENT's setter — in the middle of this
  // component's render. That was harmless only because the guard around it could
  // never be true once a shared domain was supplied (see the early return). The
  // honest `drawnExtent` test makes it reachable, and reachable setState-during-
  // render of another component is a React warning and an ordering hazard, so it
  // moves here before anything can return.
  const nothingToDrawInLiveWindow =
    !drawnExtent && timeRange === "live" && !!history && history.length > 0;
  useEffect(() => {
    if (!nothingToDrawInLiveWindow) return;
    handleTimeRangeChange("all");
    setHasUserOverridden(false);
    // `handleTimeRangeChange` is re-created every render; the flag above is the
    // real trigger and it goes false as soon as the wider window draws.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nothingToDrawInLiveWindow]);

  // Compute "Game Start" reference line time (formatted to match chart categories)
  const gameStartTime = useMemo(() => {
    if (!commenceTime || !startIsKickoff || chartData.length === 0 || !drawnExtent) return null;
    const startMs = parseISO(commenceTime).getTime();
    // Bound against the DRAWN LINE, not `chartData`'s extent (CERT-1984, and
    // #3419 for this marker). The old test used chartData[0], which is the
    // chart's own gap fill — and since #3419 made that fill inclusive of the
    // shared domain's start, `commence_time` became chartData[0] BY
    // CONSTRUCTION, so the test could no longer fail. That is the same
    // circularity CERT-1984 removed from the period markers: a marker creates
    // the very category it is then judged to be inside.
    //
    // It matters because `commence_time` is exactly the field that is wrong
    // when a start was never reported. On /events/15300276 it is a
    // ticker-derived midnight 15h56m before the first Kalshi point, so a
    // "Start" flag pinned to it told the reader the match began on a night it
    // had not yet begun. No ink at that instant, no claim about it.
    if (startMs < drawnExtent.startMs || startMs > drawnExtent.endMs) return null;
    // Round to minute for categorical match
    const d = parseISO(commenceTime);
    d.setSeconds(0, 0);
    return format(d, labelFormat);
  }, [commenceTime, startIsKickoff, chartData, labelFormat, drawnExtent]);

  // Filter period boundaries to match chart time range, deduplicate close markers,
  // and alternate label positions to prevent overlapping text.
  const filteredPeriodBoundaries = useMemo(() => {
    if (!periodBoundaries || periodBoundaries.length === 0 || chartData.length === 0) return [];

    // Bound against the DRAWN LINE, not the chart's data extent (CERT-1984).
    //
    // `chartData` is not the line. It holds a row per odds bucket even when the
    // aggregate probability came back null, plus gap-filled minutes, plus the
    // boundary timestamps this component itself inserts so Recharts can match a
    // categorical ReferenceLine. Measuring the extent of THAT is circular: a
    // boundary over an empty plot creates the very category it is then judged to
    // be inside, which is how a "1H" chip came to hang over a blank chart.
    //
    // So find the first and last point carrying a value we actually plot. The
    // server drops markers no chart can place, but it cannot know which of the
    // two charts sharing this array is the blank one — only we do. Shared with
    // the "Start" marker via `drawnExtent` so the two bounds cannot drift.
    if (!drawnExtent) return [];
    const chartStart = drawnExtent.startMs;
    const chartEnd = drawnExtent.endMs;

    // Label spacing below is a PIXEL problem, so it is measured on the x-axis —
    // the full data extent — and not on the drawn subset above. Narrowing it to
    // the ink would shrink `minSpacing` and let back the label smear UX-P022 fixed.
    const chartDuration =
      parseISO(chartData[chartData.length - 1].timestamp).getTime() -
      parseISO(chartData[0].timestamp).getTime();

    // Which period markers get drawn, and where.
    //
    // UX-P022: spacing used to be `max(duration * 3%, 2 minutes)`. Label
    // collision is a function of PIXELS, but the 2-minute floor is a function of
    // TIME, and the two only agree at one chart length. On a 3-hour game 2
    // minutes is ~1% of the width and far too tight; on a 21-minute live game it
    // is ~10% of the width, so two markers 2 minutes apart were both kept and
    // their labels printed on top of each other — the unreadable "T9|1" smear on
    // a live Red Sox chart.
    //
    // The rule is purely proportional and lives in `placePeriodLabels`, shared
    // with the score differential chart below, which carried a private
    // pre-UX-P022 copy and smeared its inning labels (latency/467).
    const filtered = periodBoundaries
      .filter((b) => {
        const t = parseISO(b.timestamp).getTime();
        if (t < chartStart || t > chartEnd) return false;
        // Drop any "Final"-like boundary — the single explicit Final marker below
        // owns the game-end label, so there is exactly one (L2-131).
        if (/^(final|ft|f|full\s*time)$/i.test(b.label.trim())) return false;
        return true;
      })
      .sort((a, b) => parseISO(a.timestamp).getTime() - parseISO(b.timestamp).getTime());

    // #7876, first of two passes: drop markers that name one moment twice
    // ("End of 2nd Quarter" then "Halftime"; "end of the 2nd" then "Top 3rd").
    // Span-independent, because whether two markers mean the same thing is a
    // fact about the game and not about how wide the chart is.
    const distinct = collapseDuplicateTransitions(filtered);

    // #6882 / #7876: a crowded pair drops a row rather than losing a label —
    // NFL's `HT → Q3` is 15 min and paints 3.4px apart at 390px, so one of the
    // two rows is the only way both survive. A marker is dropped only when
    // BOTH rows are inside one label's ink, and then the later one wins
    // ("End of Q2" immediately followed by "HT" -> keep "HT").
    const rowed = placePeriodLabels(
      distinct,
      chartDuration,
      // The axis the labels are actually painted on. Spacing measured in time
      // instead of categories smeared `T8`/`T9` by 8px at 390px (#7876).
      chartData.map((d) => d.timestamp),
    );

    // #7371: every label grows RIGHT out of its rule (UX-P022 — anchoring them
    // all the same way is what makes the gap between two markers the space
    // available to the first one's text). The one marker that cannot is the one
    // sitting ON the last category: a live game's newest half-inning starts at
    // the newest data, so `T10` grew out of the svg and reached the page as a
    // bare `T`. `anchorPeriodLabels` flips exactly those and spaces the flip;
    // it is shared with the score differential chart, which clips identically.
    //
    // The right rule is the LAST CATEGORY, not the drawn extent: a categorical
    // axis places a marker by index, and `chartData`'s last row is the column
    // the rule is painted on.
    const anchored = anchorPeriodLabels(
      rowed,
      chartDuration,
      parseISO(chartData[chartData.length - 1].timestamp).getTime(),
    );

    return anchored.map((b) => ({
      ...b,
      time: format(parseISO(b.timestamp), labelFormat),
    }));
  }, [periodBoundaries, chartData, plottedProbKeys, labelFormat, drawnExtent]);

  /**
   * #7134 — how many ROWS of period chips are painted at the top of the plot.
   *
   * Derived from the same rowed list the `<ReferenceLine>` labels are drawn
   * from, so the depth the callout clears and the depth the chips occupy cannot
   * drift apart. `assignPeriodLabelRows` documents why two rows are provably
   * enough; this does not assume it, it counts.
   */
  const periodChipRowCount = useMemo(
    () =>
      filteredPeriodBoundaries.reduce(
        (deepest, b) => Math.max(deepest, ((b as { labelRow?: number }).labelRow ?? 0) + 1),
        0,
      ),
    [filteredPeriodBoundaries],
  );

  // "Final" marker (settled games only): a single vertical line at the last
  // chart category — i.e. the final snapshot, which is now the chart's right
  // edge (buffer removed). Exactly one, deduped against period boundaries above.
  const finalMarkerTime = useMemo(() => {
    if (!isClosed || chartData.length === 0) return null;
    return chartData[chartData.length - 1].time;
  }, [isClosed, chartData]);

  // Single 0–100 win-probability axis (L2-131): the line is the HOME team's win
  // probability read straight up the scale. This replaces the old mirrored ±50
  // dual-axis where the same "80%" appeared both above and below center.
  //
  // #3973: the SCALE is now the window the line lives in rather than the whole
  // 0–100 range — a tennis market that spends its life inside 4 points drew as
  // a horizontal line on the fixed axis. The direction, the meaning of the
  // numbers and the 50% mark are unchanged; only the zoom moves. The rules and
  // the production measurement behind them are in `computeWinProbYAxis`.
  //
  // Fed from `axisProbKeys` — the lines actually DRAWN, which is
  // `plottedProbKeys` wherever no blend is drawn (see its docstring). That is
  // deliberate in both directions: a series the chart draws but the axis did
  // not size would be the one that runs off the plot, which is the exact class
  // of bug this is fixing; and a series the axis sizes but the chart does not
  // draw flattens the one it does (#11356).
  //
  // #9906: each series' LAST value is passed as `mustShow`, so the end of every
  // drawn line — the callout's number, and a settled chart's result — is inside
  // the axis even when the percentile zoom would treat it as an outlier.
  // #10093 — the primary line's within-minute range, while the game is live
  // (#12298: the current minute's only).
  // Read off the SAME input series `chartData` wrote the primary key from, so a
  // range is never wider than what that line's own observations covered. Only
  // live: the held tail is where push frames land several to a minute, and a
  // settled chart's ending (#9906) is not this change's to redraw.
  const primaryMinuteRanges = useMemo((): Map<string, { lo: number; hi: number }> => {
    if (!isLive || isClosed) return new Map();
    // #12298: the current minute only — a closed minute is its last value.
    if (primarySeriesKey === "bainLuckDelta") return currentMinuteRange(filteredAggregateLine);
    if (primarySeriesKey === "homeDelta") return currentMinuteRange(filteredHistory);
    const source = nonBettingSources.find((s) => s.dataKey === primarySeriesKey);
    return source ? currentMinuteRange(filteredWinProbHistory[source.key] ?? []) : new Map();
  }, [isLive, isClosed, primarySeriesKey, filteredAggregateLine, filteredHistory, nonBettingSources, filteredWinProbHistory]);

  // Stamped onto the chartData points, the same way `crossingDelta` and
  // `calloutDelta` are (a separate data array would break the categorical
  // domain). Every ranged minute holds two real observations of the primary
  // series, so the line is drawn there: #7878 withdraws only the minutes
  // after a stale right edge, and the inputs are already cut to the chart window.
  const primaryLineColor = primarySeriesKey === "bainLuckDelta"
    ? BAIN_LUCK_CONFIG.color
    : resolvedSources.find((s) => s.dataKey === primarySeriesKey)?.color ?? sourceHex("betting");

  const drawnMinuteRanges = useMemo(() => {
    const drawn: Array<ChartRowMark & { lo: number; hi: number }> = [];
    chartData.forEach((pt, index) => {
      delete pt.minuteRangeHi;
      delete pt.minuteRangeLo;
      const range = primaryMinuteRanges.get(pt.timestamp);
      if (!range) return;
      pt.minuteRangeHi = range.hi;
      pt.minuteRangeLo = range.lo;
      drawn.push({ index, y: range.hi, payload: pt, lo: range.lo, hi: range.hi });
    });
    return drawn;
  }, [chartData, primaryMinuteRanges]);

  const { domain: yDomain, ticks: yTicks } = useMemo(() => {
    // Ruling 201 (#12750): draw-priced 3-way soccer charts always keep 0 to 100.
    if (awayWithheld) return FULL_WIN_PROB_Y_AXIS;
    const values: number[] = [];
    const lastByKey = new Map<string, number>();
    // #11356 — a revealed source line is a comparison the reader asked for, so
    // its own high and low are on the plot: the percentile zoom (rule 1) may
    // treat a source's swing as an outlier, and a line run off the frame under
    // a window that claims to fit it is the clipping this disclosure exists to
    // avoid. The blend keeps today's rule; only revealed sources add extremes.
    const revealedExtremes: number[] = [];
    const revealed = new Set(
      showBlendLine && legendExpanded ? resolvedSources.map((s) => s.dataKey) : [],
    );
    for (const key of axisProbKeys) {
      let lo = Infinity;
      let hi = -Infinity;
      for (const point of chartData) {
        const v = point[key];
        if (typeof v === "number") {
          values.push(v);
          lastByKey.set(key, v);
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
      }
      if (revealed.has(key) && hi >= lo) revealedExtremes.push(lo, hi);
    }
    // #10093 — a live minute's high and low are inked, so they are inside the
    // axis too: a spike the zoom treated as an outlier would run off the frame.
    const rangeEnds = drawnMinuteRanges.flatMap((r) => [r.lo, r.hi]);
    // #4974 — the checkpoint dots are inked, so they are inside the axis, and
    // the latest one is a series end like any other (it can carry the callout).
    for (const v of drawableCheckpoints) values.push(homeProbToChartAxis(v.p));
    const lastCheckpoint = latestCheckpoint(drawableCheckpoints);
    if (lastCheckpoint) lastByKey.set("publicationCheckpoint", homeProbToChartAxis(lastCheckpoint.p));
    return computeWinProbYAxis(values, [...lastByKey.values(), ...rangeEnds, ...revealedExtremes]);
  }, [chartData, axisProbKeys, showBlendLine, legendExpanded, resolvedSources, drawnMinuteRanges, drawableCheckpoints, awayWithheld]);

  /**
   * #7940 — which end of the plot the period-label strip is painted at.
   *
   * The labels are pinned to a band, and this chart plots the HOME team's
   * probability, so on every home win the series is pinned against the same
   * frame the labels are drawn on and the line is ruled through their glyphs.
   * ux/1431 measured it: every home win collides, neither home loss does, which
   * is about half of all completed games.
   *
   * Read against `yDomain` and not the raw values, because `computeWinProbYAxis`
   * zooms the axis (#3973): a tennis series living inside four points sits mid-
   * plot on its own range and hard against the frame on the axis actually drawn,
   * and the frame is what a label collides with.
   *
   * Fed from `axisProbKeys` — the same drawn lines the axis is sized to
   * (#11356). A series this chart draws but the strip did not consider would be
   * the one that runs through a label; one it does not draw collides with
   * nothing.
   */
  const periodStripBand = useMemo(
    () =>
      choosePeriodStripBand(
        chartData.map((point) => axisProbKeys.map((key) => point[key] as number | null | undefined)),
        yDomain as [number, number],
        {
          // The window is the labels' own x span, and it is read from the SAME
          // rowed list the `<ReferenceLine>`s are drawn from. A pre-game stretch
          // has no labels in it, so averaging across it answers a question about
          // part of the plot the strip never occupies — measured on 15315580,
          // where doing that left all four collisions in place.
          categoryTimestamps: chartData.map((point) => point.timestamp as string),
          boundaries: filteredPeriodBoundaries,
        },
      ),
    [chartData, axisProbKeys, yDomain, filteredPeriodBoundaries],
  );

  // ── Count the primary series' crossings of the 50% line ──
  //
  // ═══ #4882: THIS IS NOT A LEAD CHANGE, AND IT USED TO SAY IT WAS ═══
  //
  // It counted the same thing it counts now and called the chip "Lead changes".
  // Alex, watching the NFL opener at 13–10: `Lead changes (9)` on a game with
  // about three. A worse one: `/events/15296797` (Banfield v Central, FINAL
  // 1–1) printed **138** — all of them crossings of a fifteen-day PRE-KICKOFF
  // odds line, on a page carrying zero post-kickoff points. At 9-on-3 a reader
  // can believe the number is merely wrong; at 138 on a 1–1 draw it is
  // impossible as a fact about the score, so the chip was reading market churn
  // in in-game vocabulary.
  //
  // So the fix is the NOUN, not the threshold — no tightening of a crossing
  // count makes "lead changes" true of a pre-game price series. Two nouns that
  // look right and are not, both rejected on the record (#4882):
  //   · "Momentum swings" — a match that has not started has no momentum
  //     either. Half the specimens here are pages reading "Starts in 3h".
  //   · "Favorite flips" — true for NFL and tennis, an overclaim on a THREE-WAY
  //     sport, where this axis is home-win% against everything else: home
  //     crossing 50 means more-likely-than-not became less, while the favourite
  //     may be the draw or the away side. The 138 specimen is soccer.
  //
  // ═══ AND THE WORD IS NOT MINE TO PICK: THE HOUSE ALREADY PICKED IT ═══
  //
  // `highlights.py:1312` ruled this exact class under #5439 (T10-1) — *"'Lead
  // change' named a SPORTING event and was produced by a PRICE one … nobody
  // scored, the favourite swapped"* — for a flag fed by the same 50%-crossing
  // count (`TimeSeriesMetrics.lead_changes`). It prints **"Odds flipped"**, and
  // iOS already classifies that string (`EventCardView.swift:531`). So the chip
  // says "Odds flipped" too: one quantity, one name, on the card, the chart and
  // the app. Inventing a second ("Crossed 50%", which was this branch's first
  // answer) would have been correct English and a second vocabulary.
  //
  // Instead of creating a separate data array (which breaks Recharts categorical
  // X-axis domain), we stamp `crossingDelta` directly onto chartData points.
  const crossingCount = useMemo(() => {
    if (chartData.length < 2) return 0;
    const key = primarySeriesKey;
    // Clear any previous stamps
    for (const pt of chartData) {
      delete pt.crossingDelta;
    }
    // #10318: on a market that prices a draw, home crossing 50% is not the
    // favourite changing (the favourite may be the draw or the away side; see
    // "Favorite flips" above). Parma–Ternana counted seven flips while Parma
    // were twice Ternana's price. No count, so no chip, markers or legend.
    if (awayWithheld) return 0;
    // #4974 — a crossing needs a drawn segment that passes 50%. Two recorded
    // checkpoints are disconnected dots: what was published between them is
    // unknown, so 40% then 60% says nothing about whether, or when, 50% was
    // crossed. So checkpoints never enter the count, and neither does a legacy
    // pair whose span touches the recorded window (no segment joins it).
    // Legacy segments wholly outside the window count as they always have.
    const blendWindow = primarySeriesKey === "bainLuckDelta" ? checkpointWindow : null;
    let count = 0;
    let prevDelta: number | null = null;
    let prevMs: number | null = null;
    chartData.forEach((pt, index) => {
      const delta = primaryValueAt(pt);
      if (delta === null) return;
      if (prevDelta !== null && prevMs !== null && !spanTouchesRecordedWindow(prevMs, rowStartMs[index], blendWindow)) {
        // A crossing is the primary series passing the 50% line (0–100 axis).
        if ((prevDelta > 50 && delta <= 50) || (prevDelta < 50 && delta >= 50)) {
          pt.crossingDelta = 50; // Stamp at y=50 (the 50% line)
          count++;
        }
      }
      prevDelta = delta;
      prevMs = rowStartMs[index];
    });
    return count;
  }, [chartData, primarySeriesKey, awayWithheld, checkpointWindow, rowStartMs]);

  // ── Current probability callout (last non-null data point) ──
  // Stamp `calloutDelta` directly onto the chartData point (same reason as above).
  const tenthsLabel = tenths && !isClosed;
  const currentCallout = useMemo(() => {
    if (chartData.length === 0) return null;
    const key = primarySeriesKey;
    // Clear any previous stamps
    for (const pt of chartData) {
      delete pt.calloutDelta;
    }
    // #4974 — when the latest thing drawn is a checkpoint (the recorded window
    // runs past the last legacy point), the callout labels THAT dot, at its own
    // instant, with its own value. Otherwise the walk below is unchanged.
    let lastLegacy = chartData.length - 1;
    while (lastLegacy >= 0 && primaryValueAt(chartData[lastLegacy]) === null) lastLegacy--;
    const lastCheckpoint = latestCheckpoint(drawableCheckpoints);
    const checkpointEnds =
      lastCheckpoint !== null && (lastLegacy < 0 || rowStartMs[lastLegacy] < lastCheckpoint.tMs);
    // Walk backwards to find last non-null value
    for (let i = checkpointEnds ? lastCheckpoint.rowIndex : chartData.length - 1; i >= 0; i--) {
      const delta = checkpointEnds ? homeProbToChartAxis(lastCheckpoint.p) : primaryValueAt(chartData[i]);
      if (delta !== null) {
        const homeProb = delta; // 0–100 axis: the value IS the home probability
        chartData[i].calloutDelta = delta; // Stamp onto chartData point
        // #3892 — ROUND THE PROBABILITY, NOT THE AXIS VALUE.
        //
        // This label sits directly under the hero and, since #3898 pinned the
        // pre-match edge to the blend, prints THE SAME NUMBER. It was rounding
        // the 0–100 axis value, which is `probability * 100` — and that product
        // is not the quoted decimal. `0.575 * 100` is `57.49999999999999`, so
        // `Math.round` gave 57 while the hero's `renderedPercent` gave 58.
        //
        // Read on production 2026-09-08 on `/events/15307463` (Khachanov, a US
        // Open quarter-final quoted at 0.575): hero **58%**, this callout
        // **57%**, one card, one number, two answers. Going back through the
        // axis recovers the decimal the venue actually quoted, so both arms
        // round the same input under the same rule.
        //
        // `chartAxisPercents` rather than the arithmetic inline: it is the
        // tested home of this rule, it derives the second end so a complement
        // pair cannot print 101, and an expression repeated at two call sites
        // is a rule that can drift at one of them.
        const percents = chartAxisPercents(homeProb);
        // NO CALLOUT RATHER THAN A FALLBACK. The first draft of this kept
        // `?? Math.round(homeProb)` for a non-finite axis value, which reads
        // like a safety net and is not one: `Math.round(NaN)` is `NaN`, so the
        // old code drew the literal text "NaN%" in that case. `null` here means
        // the label is not drawn at all, which is the honest answer when there
        // is no number — and it keeps the one rounding rule unduplicated.
        // `homeLabel` is in the guard so the callout below gets a `string`, not
        // a `string | null` it would have to re-check inside a render shape.
        // The four are null together, so this widens nothing.
        if (
          percents.home === null ||
          percents.away === null ||
          percents.homeLabel === null
        ) {
          return null;
        }
        return {
          time: chartData[i].time,
          // #6987 — the minute this callout is anchored to, in UTC. `time` above
          // is the CATEGORY, a locally formatted clock string, so it answers
          // "which tick" and not "which instant" — and it moves with the reader's
          // timezone, which a guard cannot pin. The defect this carries evidence
          // of was two tabs labelling two points ten minutes apart, so the
          // instant is the thing worth exporting.
          timestamp: checkpointEnds ? lastCheckpoint.t : chartData[i].timestamp,
          // #10092 — the row the dot is drawn on (`ChartRowMarks`).
          rowIndex: i,
          // #4974 — and the checkpoint's own instant inside that row's minute.
          atMs: checkpointEnds ? lastCheckpoint.tMs : undefined,
          // #10090 — the exact aggregate point this dot draws, when it draws one.
          blendAt: !checkpointEnds && key === "bainLuckDelta" ? chartData[i].bainLuckAt : undefined,
          delta,
          homeProb: percents.home,
          awayProb: percents.away,
          // #6858 — the PRINTABLE form, carried from the same call that resolved
          // the pair. The integer above stays for anything that measures (the
          // plate is sized off the label's own length, so `<1%` widens it).
          homeLabel: percents.homeLabel,
          // #11356 — what the dot's label prints: the chance of the side the
          // dot sits on, the same reading the tick beside it prints
          // (`teamAxisTick`). Both ends come from the one resolved pair, so it
          // is still the hero's number for that side. A draw-priced market has
          // no away side to name (#10318) and keeps the home side's.
          // #10090 — with tenths on, the label is the same side, in tenths
          // from the pair the hero derives (`tenthsSideLabel`).
          label: tenthsLabel
            ? tenthsSideLabel(chartAxisToHomeProb(delta), !(awayWithheld || delta >= 50 || percents.awayLabel === null))
            : awayWithheld || delta >= 50 || percents.awayLabel === null
              ? percents.homeLabel
              : percents.awayLabel,
        };
      }
    }
    return null;
  }, [chartData, primarySeriesKey, drawableCheckpoints, rowStartMs, awayWithheld, tenthsLabel]);

  // #11974 Step E2 — settled result word ("won" / "lost") and real reading rows
  // for the shared Atlas mark layer when `atlasMode` is enabled. Deliberately
  // uses no extra hooks in `OddsChart` so `useId()` order inside `<ChartRowMarks>`
  // stays byte-identical to `master` when `atlasMode` is off (#10090).
  const atlasSettledResult: "won" | "lost" | null = (() => {
    if (!atlasMode) return null;
    const endDelta =
      currentCallout?.delta ??
      (chartData.length > 0 ? primaryValueAt(chartData[chartData.length - 1]) : null) ??
      50;
    const endSide: "home" | "away" = !awayWithheld && endDelta < 50 ? "away" : "home";
    if (settledWinnerSide === "home" || settledWinnerSide === "away") {
      return settledWinnerSide === endSide ? "won" : "lost";
    }
    if (settledWinnerSide === null) return null;
    if (!isClosed || !scoreHistory || scoreHistory.length === 0) return null;
    const last = scoreHistory[scoreHistory.length - 1];
    if (
      last.home_score == null ||
      last.away_score == null ||
      last.home_score === last.away_score
    ) {
      return null;
    }
    const winnerSide: "home" | "away" =
      last.home_score > last.away_score ? "home" : "away";
    return winnerSide === endSide ? "won" : "lost";
  })();

  const atlasIncludesOpening = timeRange === "all";
  const atlasShowsRecordedMarks = timeRange !== "all";
  const atlasSolidMarkMode: "all" | "none" = atlasShowsRecordedMarks ? "all" : "none";
  const atlasSelectionBus = atlasMode ? getAtlasSelectionBus(chartRef, timeRange) : null;

  const atlasObservationRows: AtlasObservationRow[] = (() => {
    if (!atlasMode || chartData.length === 0) return [];
    const exactByMinute = new Map<string, string>();
    const rawPoints: ReadonlyArray<{
      timestamp: string;
      home_probability: number | null;
      live_edge?: boolean;
    }> =
      primarySeriesKey === "bainLuckDelta"
        ? filteredAggregateLine
        : primarySeriesKey === "homeDelta"
          ? filteredHistory
          : primarySeriesKey === "espnDelta"
            ? filteredEspnHistory
            : (() => {
                const src = nonBettingSources.find((s) => s.dataKey === primarySeriesKey);
                return src ? (filteredWinProbHistory[src.key] ?? []) : [];
              })();
    for (const p of rawPoints) {
      if (
        p.home_probability === null ||
        !Number.isFinite(p.home_probability) ||
        p.live_edge === true
      ) {
        continue;
      }
      if (!Number.isFinite(Date.parse(p.timestamp))) continue;
      exactByMinute.set(toMinuteKey(p.timestamp), p.timestamp);
    }
    const rows: AtlasObservationRow[] = [];
    let prevDelta: number | null = null;
    for (let i = 0; i < chartData.length; i++) {
      const delta = primaryValueAt(chartData[i]);
      if (delta === null) continue;
      const exactTs = exactByMinute.get(chartData[i].timestamp);
      const isChangeOrFirst = prevDelta === null || delta !== prevDelta;
      prevDelta = delta;
      if (exactTs !== undefined || (exactByMinute.size === 0 && isChangeOrFirst)) {
        rows.push({
          index: i,
          delta,
          prob: chartAxisToHomeProb(delta),
          timestamp: exactTs ?? chartData[i].bainLuckAt ?? chartData[i].timestamp,
        });
      }
    }
    if (primarySeriesKey === "bainLuckDelta" && drawableCheckpoints.length > 0) {
      for (const cp of drawableCheckpoints) {
        rows.push({
          index: cp.rowIndex,
          delta: homeProbToChartAxis(cp.p),
          prob: cp.p,
          timestamp: cp.t,
          atMs: cp.tMs,
        });
      }
      rows.sort((a, b) => (Date.parse(a.timestamp) || a.index) - (Date.parse(b.timestamp) || b.index));
    }
    return rows;
  })();

  // #8392 — the axis gutter gives each team name the room the other does not
  // need. A hook, so it sits above the empty-chart return below; the raw names
  // are its re-measure key (the printed short names are derived from them).
  const { gutterRef: axisGutterRef, caps: axisPoleCaps } = useAxisPoleFit(homeTeam, awayTeam);

  // Early return for empty data across ALL sources (not just sportsbook odds)
  // If "Since Start" filter caused empty data, auto-reset to "all"
  //
  // #6349 — `chartData.length === 0` IS NOT "NOTHING TO DRAW", AND ON THIS PAGE
  // IT NEVER FIRES. `chartData` is padded by this component: `fillMinuteGaps`
  // inserts a category for every minute of the parent's shared domain, and
  // `ensurePoint` adds one per period boundary. So once the event page supplies
  // `chartStartTime`/`chartEndTime` — which it always does — a window holding no
  // odds at all still produces hundreds of value-less rows, the length test is
  // false, and BOTH this guard and the "Since Start" self-reset beneath it are
  // dead code. The reader gets the thing the guard exists to prevent: axes, a
  // "+ 3 sources" control and three `<path>` elements with an empty `d`.
  //
  // `drawnExtent` is already the honest test — the first and last category
  // actually carrying a plotted value, null when there is none — and it is
  // computed above for exactly this distinction (CERT-1984). Measured on
  // /events/15296797, a 1-1 Argentine Primera game whose books closed 19h52m
  // before kickoff: zero post-start points on every odds series, so "Since
  // Start" drew an empty grid while its own pill sat DISABLED.
  if (endedWithoutResult && !chartEndTime) {
    return (
      <div className="min-h-[412px] flex items-center justify-center">
        <p className="text-center text-sm text-text-muted">No recent probability</p>
      </div>
    );
  }
  if (chartData.length === 0 || !drawnExtent) {
    if (nothingToDrawInLiveWindow) {
      // Data exists but all pre-start — the effect above resets the filter.
      // Hold the chart height while the reset renders so sections below don't jump.
      return <div className="min-h-[412px]" aria-hidden="true" />;
    }
    const isPreGame = eventStatus === "scheduled";
    return (
      <div className="min-h-[412px] flex flex-col items-center justify-center bg-surface-elevated rounded-lg text-text-muted gap-2">
        {isPreGame ? (
          <>
            <svg width="48" height="48" viewBox="0 0 48 48" fill="none" className="opacity-30">
              <circle cx="24" cy="24" r="22" stroke="currentColor" strokeWidth="2" strokeDasharray="4 4" />
              <path d="M24 14v10l7 4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
            <p className="text-sm font-medium">Chart available at game time</p>
            {/* Ruling 142: "will update … once the game starts" promised a
                future state. Say what the chart plots instead. */}
            <p className="text-xs">This chart plots win probability minute by minute.</p>
          </>
        ) : (
          <p className="text-sm">No history data available</p>
        )}
      </div>
    );
  }

  // Compute gradient offset for area fill-by-value.
  // #1003: reads `primarySeriesKey`. This used to be a second, independently
  // written copy of the same ladder — it fell back to a non-betting source when
  // sportsbooks were missing, while the callout and the hover payload fell back
  // to `homeDelta`. One definition now, so the fill, the callout, the
  // lead-change count and the live hero cannot disagree about which line the
  // chart is actually about.
  // Short team names — #4285. This was `homeTeam.split(" ").pop()`, a THIRD
  // independent shortening rule with no designator list at all, so the axis
  // labelled Manchester City "FC" and Sunderland "AFC" directly under a hero
  // that had just named both clubs correctly.
  //
  // Measured before the change, over all 13,630 distinct production team names
  // on `events` in 45 days: the last-word rule disagreed with what the hero
  // prints on 2,221 names / 20,505 team-slots, and on 3,390 events (3.4%) it
  // gave BOTH ends of this axis the SAME word — `← TOWN` above `→ TOWN` on
  // Mansfield Town v Huddersfield Town, with no way to tell which is which.
  //
  // THE PAIR FORM, not `teamShortName` alone: the collision is the worst of the
  // three symptoms and one side on its own cannot see it. `teamShortNames`
  // already owns that backstop — its docstring names this exact failure
  // ("otherwise the card says 'FC' beat 'FC'") — and it fails safe, since every
  // token it lacks only makes an output LESS short.
  //
  // The abbreviation is passed but is now a RESCUE rather than a preference,
  // which is the helper's rule and a deliberate change from `*Abbrev ||`: it is
  // reached for only once the last-word rule has given up AND both sides carry
  // one. The helper measured the preference form making a card worse
  // ("Dockers / Hawks" -> "FRE / HAW"), and #3353/#4599 have abbreviations
  // actively wrong for hundreds of teams, one shared by up to 50.
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam, abbreviation: homeTeamAbbrev },
    { name: awayTeam, abbreviation: awayTeamAbbrev },
    sportKey,
  );

  // #11356 — the team-to-team frame. The axis value is still the home side's
  // chance (0–100); each tick prints the chance of the side it sits on, in that
  // side's own colour (the gutter's), so the top of a full axis is the home
  // side at 100% and the bottom the away side at 100%. A draw-priced market
  // has no away side to print (#10318), so it keeps the home side's chance.
  const twoSidedAxis = !awayWithheld;
  const axisEdges = teamAxisEdges(yDomain as [number, number], twoSidedAxis);
  const sideName = (side: "home" | "away" | "even") =>
    side === "home" ? homeShort : side === "away" ? awayShort : "";
  const axisEdgeSentence = (
    where: "top" | "bottom",
    edge: (typeof axisEdges)["top"],
  ): string => {
    const noun = edge.isPole ? "axis" : "view";
    if (edge.side === "even") return `the ${where} of this ${noun} is 50/50.`;
    return `the ${where} of this ${noun} is ${sideName(edge.side)} at ${edge.percent}%.`;
  };
  const awayCurated = lookupTeamColors(awayTeam);
  const homeCurated = lookupTeamColors(homeTeam);
  const resolvedAwaySec = effectiveAwaySecondaryColor(awayTeam, awayTeamSecondaryColor);
  const resolvedTeamColors = resolveMatchupTeamColors({
    homePrimary: homeTeamColor ?? homeCurated?.primary,
    awayPrimary: awayTeamColor ?? awayCurated?.primary,
    awaySecondary: resolvedAwaySec,
  });
  const effectiveHomeTeamColor = resolvedTeamColors.home ?? homeTeamColor;
  const effectiveAwayTeamColor = resolvedTeamColors.away ?? awayTeamColor;
  const soccerHomeLineHex =
    teamTextColor(effectiveHomeTeamColor) ??
    teamTextColor(homeTeamColor) ??
    "#2563EB";
  const soccerAwayLineHex =
    teamTextColor(effectiveAwayTeamColor) ??
    teamTextColor(resolvedAwaySec ?? awayTeamSecondaryColor) ??
    "#64748B";
  const soccerDrawLineHex = SOCCER_DRAW_LINE_HEX;
  const tickInk = {
    home: teamTextColor(effectiveHomeTeamColor) || "#16a34a",
    away: teamTextColor(effectiveAwayTeamColor) || "#2563eb",
    even: "#4B5563",
  } as const;
  const renderYTick = (props: { x?: number; y?: number; payload?: { value?: number } }) => {
    const value = props.payload?.value;
    if (typeof value !== "number") return <g />;
    const tick = teamAxisTick(value, twoSidedAxis);
    return (
      <text
        x={props.x}
        y={props.y}
        className="recharts-text recharts-cartesian-axis-tick-value"
        textAnchor="end"
        fontSize={13}
        fill={twoSidedAxis ? tickInk[tick.side] : tickInk.even}
        data-axis-tick-side={tick.side}
        data-axis-value={value}
      >
        <tspan x={props.x} dy="0.355em">{tick.text}</tspan>
      </text>
    );
  };

  // Custom tooltip showing actual probabilities
  /**
   * #7878 — what the tooltip says about a series past its stale right edge:
   * never a number, always the time of its last reading. Spelled with the
   * axis's own label format so it matches the ticks the reader is looking at.
   * #11929 — an INTERIOR hole gets no note: it is drawn as an ordinary
   * segment of the line and nothing may call the reader's attention to it.
   */
  const gapNotesAt = (bucketTimestamp: string): Array<{ key: string; displayName: string; color: string; text: string }> => {
    const ms = parseISO(bucketTimestamp).getTime();
    const notes: Array<{ key: string; displayName: string; color: string; text: string }> = [];
    // #11356 — a note about a line describes a DRAWN line: with Sources closed
    // over the blend, no source line is on the plot to have a stale edge. The
    // gate is "sources hidden behind the blend", not "source lines drawn": with
    // no blend the one Sportsbooks line is drawn and its stale edge keeps its note.
    if (sourcesHiddenBehindBlend) return notes;
    for (const source of resolvedSources) {
      const support = observationSupport[source.dataKey];
      if (!support) continue;
      const verdict = bucketSupport(ms, support);
      if (verdict.kind !== "gap" || verdict.interval.kind !== "trailing") continue;
      const from = new Date(verdict.interval.fromMs);
      const text = `last reading ${withReaderZone(format(from, labelFormat), from)}, none since`;
      notes.push({ key: source.key, displayName: source.displayName, color: source.color, text });
    }
    return notes;
  };

  const CustomTooltip = ({
    active,
    payload,
    label,
  }: {
    active?: boolean;
    payload?: Array<{
      value?: number | null;
      name: string;
      color: string;
      dataKey: string;
    }>;
    label?: string;
  }) => {
    if (active && payload && payload.length) {
      // #6238 — the `100 - homeProb` that stood here is the same subtraction the
      // readout under this chart was making, in a different format: on a
      // draw-priced sport it is "the home team does not win", not the away
      // side's chances. Both callers now read one rule in
      // `drawPricedWinner.ts`, so the tooltip and the readout cannot drift into
      // saying different things about the same match on the same card.
      // `delta` is the 0–100 axis value and IS the home probability.
      const formatProb = (delta: number) =>
        chartTooltipPair(homeTeam, delta, awayTeam, awayWithheld);

      // Look up game state from chartData for this time label
      const matchingPoint = chartData.find((d) => d.time === label);
      const clockLabel =
        label && matchingPoint ? withReaderZone(label, parseISO(matchingPoint.timestamp)) : label;
      const hasGameState = matchingPoint && (matchingPoint._homeScore != null || matchingPoint._period);
      // #925 — the tooltip prints the same carried period/clock the readout
      // under the chart does, and until this said nothing about their age. One
      // rule (`lib/chartGameState.ts`), one sibling line: the period/clock span
      // below is pinned by #7860 to the bare `formatLiveClockLabel` call and
      // is not touched.
      const carriedDisclosure =
        matchingPoint && hasGameState
          ? carriedStateDisclosure({
              timestamp: matchingPoint.timestamp as string,
              period: matchingPoint._period as string | null | undefined,
              clock: matchingPoint._clock as string | null | undefined,
              hasScore: matchingPoint._homeScore != null && matchingPoint._awayScore != null,
              periodObservedAt: matchingPoint._periodObservedAt as string | null | undefined,
              clockObservedAt: matchingPoint._clockObservedAt as string | null | undefined,
              scoreObservedAt: matchingPoint._scoreObservedAt as string | null | undefined,
              periodApprox: matchingPoint._periodApprox as boolean | undefined,
              clockApprox: matchingPoint._clockApprox as boolean | undefined,
              scoreApprox: matchingPoint._scoreApprox as boolean | undefined,
            })
          : null;

      // #9481: filterNull=false preserves stale-edge disclosures, but also gives
      // us entries with undefined values before that source's first reading.
      // Only finite numbers may reach the shared probability formatter.
      const pricedPayload = payload.filter(
        (entry): entry is typeof entry & { value: number } =>
          typeof entry.value === "number" && Number.isFinite(entry.value)
      );

      // Bain Luck aggregated line (multi-source mode). #4974: a scrub snapped
      // to a recorded checkpoint reads that checkpoint, with its own clock; a
      // pointer inside the recorded window reads nothing else; outside it the
      // legacy row's own value (its two lines are `tooltipType="none"`).
      const legacyBlendAtRow = matchingPoint?.bainLuckDelta;
      const bainLuckEntry = showBlendLine
        ? snappedCheckpoint
          ? { value: homeProbToChartAxis(snappedCheckpoint.vertex.p), dataKey: "bainLuckDelta" }
          : legacyBlendSides
            ? !blendWithheldAtCursor && typeof legacyBlendAtRow === "number" && Number.isFinite(legacyBlendAtRow)
              ? { value: legacyBlendAtRow, dataKey: "bainLuckDelta" }
              : null
            : (pricedPayload.find((e) => e.dataKey === "bainLuckDelta") as
                | { value: number; dataKey: string }
                | undefined) ?? null
        : null;
      const checkpointClock = showBlendLine && snappedCheckpoint ? snappedCheckpoint.clock : null;

      // Find entries for each resolved source
      const sourceEntries = resolvedSources
        .map((source) => {
          const entry = pricedPayload.find(
            (e) => e.dataKey === source.dataKey
          );
          return entry ? { ...source, value: entry.value } : null;
        })
        .filter((e): e is ResolvedSource & { value: number } => e !== null);

      // Bookmaker entries (only shown in sportsbooks-only mode)
      const bookmakerEntries = !isMultiSource
        ? pricedPayload.filter(
            (e) =>
              e.dataKey !== "homeDelta" &&
              e.dataKey !== "bainLuckDelta" &&
              !e.dataKey.startsWith("wp_") &&
              e.dataKey !== "espnDelta"
          )
        : [];

      // #7878: a series past its stale right edge says so, instead of
      // vanishing from the card as if it had never existed.
      const gapNotes = matchingPoint ? gapNotesAt(matchingPoint.timestamp) : [];
      // Nothing to say (a minute before any line starts): no card, as before.
      if (!bainLuckEntry && sourceEntries.length === 0 && bookmakerEntries.length === 0 && gapNotes.length === 0) {
        return null;
      }

      return (
        /* #1833 — the width cap has to be read off the VIEWPORT, not the chart.
           This card is absolutely positioned with auto width and its content (score header +
           period + the blend row + one row per source) wants more than a phone gives it, so
           `max-w-sm` never bound: the card simply grew to its containing block, the chart
           wrapper. Recharts then places it with
             translateX = Math.max(coord.x - width - offset, viewBox.x)   (util/tooltip/translate)
           i.e. when the card cannot fit to the left of the cursor it is pinned at `viewBox.x`,
           the y-axis inset — measured 44px on both surfaces. A card as wide as the wrapper
           therefore ends 44px PAST the wrapper's right edge, every time, wherever the reader
           touches. Measured on /events/14780544 at 390px: inline card 306px pinned at left=100
           → right=406 (16px gone) on 4 of 5 positions; the fullscreen modal 330px at left=88 →
           right=418 (28px gone) on 5 of 5. The page does not scroll sideways, so what was
           sheared off is the right-hand column — the period and clock ("Halftime",
           "End of 3rd Quarter") that `justify-between` puts there.
           So bound the card by the space that actually exists: worst-case left inset is
           wrapperLeft(56) + viewBox.x(44) = 100, and 7rem leaves that plus a small margin.
           `min()` keeps the desktop card exactly as it was — the cap only binds under 496px.
           The sibling ScoreDifferentialChart is NOT this bug and is deliberately untouched:
           its tooltip measures 110–187px, well inside the same container (same probe run).
           The underscores are load-bearing: Tailwind turns `_` into a space, and `calc(100vw-7rem)`
           without spaces around the minus is INVALID CSS that the browser drops silently — which
           would look exactly like a shipped fix that changed nothing. Asserted in the guard test. */
        /* #7848 — the same card also ran off the BOTTOM: recharts pins it at the
           plot's top (`viewBox.y`) whenever it is taller than the plot, and this
           one is 303–477px against a ~300px inline plot, so it ended at y=923 on
           an 844px screen and the last source rows were simply off the display.
           The wrapper lifts it back onto the viewport; it is a no-op on every
           surface that already fitted, the fullscreen modal included. */
        <ViewportFittedTooltipCard className="bg-surface-card p-3 rounded-lg shadow-lg border border-surface-border max-w-[min(24rem,calc(100vw_-_7rem))]">
          {/* Game state header — score, period, clock */}
          {hasGameState ? (
            <div className="mb-2 pb-2 border-b border-surface-border">
              <div className="flex items-center justify-between gap-3">
                {matchingPoint._homeScore != null && matchingPoint._awayScore != null ? (
                  <span className="text-sm font-bold text-text-primary font-mono">
                    {homeShort} {matchingPoint._homeScore as number} – {matchingPoint._awayScore as number} {awayShort}
                    {endedWithoutResult && <span className="ml-1 text-xs font-normal text-text-muted">last seen</span>}
                  </span>
                ) : (
                  <span className="text-xs text-text-muted">{clockLabel}</span>
                )}
                {/* #7860 — ESPN's period detail ALREADY CONTAINS THE CLOCK, so appending
                    `_clock` printed it twice. Measured on production 2026-09-21 by hovering
                    the real chart: `/events/14780544` (KC 33-30 IND) served
                    `period: "9:44 - 2nd Quarter"` beside `game_clock: "9:44"`, and the card
                    rendered `9:44 - 2nd Quarter 9:44`. At the whistle both fields read
                    "Final" and the card said `Final Final`. Across four completed games,
                    454 of 487 NFL rows (93%) and 64 of 127 NHL rows (50%) printed a repeat.

                    The rule is NOT written here. `trustedLiveClock` has decided exactly this
                    since #6684 and three other surfaces already go through it (EventCard,
                    FeedCard, the event-page header) — this tooltip was the one call site
                    still concatenating by hand. Its two clauses cover both shapes seen:
                    `alreadySpelledOut` (a clock-shaped token the period already contains)
                    and `repeatsPeriod` ("Final"/"Final").

                    #10414 — THE SPORT KEY IS NOW PASSED. #7860 passed none because this
                    component had none; #5634 has since handed it `sportKey`. Without it,
                    `sportVocab(undefined).gameHasAClock` is `true`, so the helper's sport
                    arm (#6684: a game with no clock never paints one) could not fire, and
                    every MLB tooltip read `Top 9th 0:00` — ESPN's constant placeholder —
                    after the header, cards and feed had stopped. Only sports that DECLARE
                    `gameHasAClock: false` lose the token (baseball, tennis); a clocked
                    sport, or an absent key, keeps exactly what #7860 rendered.

                    The outer `_period &&` guard is KEPT so this stays a pure deletion: with
                    a clock but no period the helper alone would render a bare "9:44" where
                    today nothing renders, and widening is not what this fixes. */}
                {matchingPoint._period && (
                  <span className="text-xs text-text-muted whitespace-nowrap">
                    {formatLiveClockLabel(
                      matchingPoint._period as string,
                      matchingPoint._clock as string | undefined,
                      " ",
                      sportKey,
                    )}
                  </span>
                )}
              </div>
              {!(matchingPoint._homeScore != null && matchingPoint._awayScore != null) && (
                <p className="text-[10px] text-text-muted mt-0.5">{clockLabel}</p>
              )}
              {carriedDisclosure && (
                <p
                  className="text-[10px] text-text-muted mt-0.5 tabular-nums"
                  data-testid="chart-tooltip-state-as-of"
                >
                  {carriedDisclosure.text}
                </p>
              )}
            </div>
          ) : (
            <p className="text-xs text-text-muted mb-2">{clockLabel}</p>
          )}
          {/* Scoring play annotation (tooltip only — no dots on chart) */}
          {matchingPoint?._scoringPlay && (() => {
            const play = matchingPoint._scoringPlay as ScoringPlay;
            return (
              <div className="mb-2 pb-2 border-b border-surface-border">
                <p className="text-xs font-semibold text-amber-400 flex items-center gap-1">
                  <span className="inline-block w-2 h-2 rounded-full bg-amber-400" />
                  {play.description || play.type}
                </p>
              </div>
            );
          })()}

          {/* Ruling 211-A: three-way soccer probabilities (Home, Draw, Away) */}
          {hasSoccerThreeLines &&
            typeof matchingPoint?.soccerHomeDelta === "number" &&
            typeof matchingPoint?.soccerDrawDelta === "number" &&
            typeof matchingPoint?.soccerAwayDelta === "number" && (() => {
              const fmtTriple = (v: number) =>
                tenths ? `${v.toFixed(1)}%` : `${Math.round(v)}%`;
              return (
                <div
                  className="mb-2 pb-2 border-b border-surface-border space-y-0.5 text-xs tabular-nums"
                  data-testid="soccer-three-way-tooltip"
                >
                  <div className="flex items-center justify-between gap-3 font-semibold" style={{ color: soccerHomeLineHex }}>
                    <span>{homeShort}</span>
                    <span>{fmtTriple(matchingPoint.soccerHomeDelta)}</span>
                  </div>
                  <div className="flex items-center justify-between gap-3 font-medium" style={{ color: soccerDrawLineHex }}>
                    <span>Draw</span>
                    <span>{fmtTriple(matchingPoint.soccerDrawDelta)}</span>
                  </div>
                  <div className="flex items-center justify-between gap-3 font-semibold" style={{ color: soccerAwayLineHex }}>
                    <span>{awayShort}</span>
                    <span>{fmtTriple(matchingPoint.soccerAwayDelta)}</span>
                  </div>
                </div>
              );
            })()}

          {/* #925 — at phone width the same numbers as a table: one row per
              source, one column per team, so each source costs one line instead
              of the two or three its wrapped `Team: 62.4% | Other: 37.6%` sentence
              took, and the card fits inside the plot rather than covering the
              readout under the chart. Same order, colours and rounding
              (`chartTooltipCells` is the rule `chartTooltipPair` reads), and a
              withheld away side drops its whole column, header included. */}
          {compactTooltip && ((showBlendLine && bainLuckEntry) || sourceEntries.length > 0) ? (
            <div
              className={`grid ${awayWithheld ? "grid-cols-[1fr_auto]" : "grid-cols-[1fr_auto_auto]"} gap-x-3 gap-y-0.5 text-xs tabular-nums`}
              data-testid="chart-tooltip-table"
            >
              <span aria-hidden="true" />
              <span className="text-[10px] text-text-muted text-right truncate max-w-[6rem]">{homeShort}</span>
              {!awayWithheld && (
                <span className="text-[10px] text-text-muted text-right truncate max-w-[6rem]">{awayShort}</span>
              )}
              {showBlendLine && bainLuckEntry && (() => {
                const cells = chartTooltipCells(bainLuckEntry.value, awayWithheld);
                return (
                  <Fragment key="blend">
                    <span className="font-semibold min-w-0" style={{ color: BAIN_LUCK_CONFIG.color }}>
                      {BAIN_LUCK_CONFIG.displayName}
                      {checkpointClock && (
                        <span className="ml-1 font-normal text-text-muted" data-checkpoint-clock>{checkpointClock}</span>
                      )}
                    </span>
                    <span className="font-semibold text-right" style={{ color: BAIN_LUCK_CONFIG.color }}>{cells.home}</span>
                    {cells.away !== null && (
                      <span className="font-semibold text-right" style={{ color: BAIN_LUCK_CONFIG.color }}>{cells.away}</span>
                    )}
                    {sourceEntries.length > 0 && (
                      <span className="col-span-full border-t border-surface-border my-0.5" aria-hidden="true" />
                    )}
                  </Fragment>
                );
              })()}
              {sourceEntries.map((source) => {
                const cells = chartTooltipCells(source.value, awayWithheld);
                const lead = !isMultiSource && source.key === "betting";
                const style = isMultiSource || source.key !== "betting" ? { color: source.color } : undefined;
                const valueClass = `text-right ${lead ? "font-semibold text-text-primary" : "font-medium"}`;
                return (
                  <Fragment key={source.key}>
                    <span className="text-text-muted min-w-0">{source.displayName}</span>
                    <span className={valueClass} style={style}>{cells.home}</span>
                    {cells.away !== null && (
                      <span className={valueClass} style={style}>{cells.away}</span>
                    )}
                  </Fragment>
                );
              })}
            </div>
          ) : (
          <>
          {/* Multi-source mode: Bain Luck aggregated first, then individual sources */}
          {showBlendLine && bainLuckEntry && (
            <div className="mb-2 pb-2 border-b border-surface-border">
              <p className="text-xs text-text-muted mb-0.5">
                {BAIN_LUCK_CONFIG.displayName}
                <span className="text-text-muted ml-1">(aggregated)</span>
                {checkpointClock && (
                  <span className="text-text-muted ml-1" data-checkpoint-clock>{checkpointClock}</span>
                )}
              </p>
              <p className="text-sm font-semibold" style={{ color: BAIN_LUCK_CONFIG.color }}>
                {formatProb(bainLuckEntry.value)}
              </p>
            </div>
          )}

          {/* Individual sources */}
          {sourceEntries.length > 0 && (
            <div className="space-y-1">
              {isMultiSource && (
                <p className="text-xs text-text-muted mb-0.5">Sources:</p>
              )}
              {sourceEntries.map((source) => (
                <div key={source.key}>
                  {/* #2442: the `(market)` / `(model)` suffix is our OWN
                      taxonomy, printed at the reader. It is the same class
                      L2-157 stripped from the hero — "internal ranking taxonomy
                      pills are NOT user information" — and on a tennis page it
                      rendered as `Betting Odds (market)`, one of the six
                      gambling formats Alex counted on one screen. The source
                      NAME is the useful half and it stays; `source.type` is
                      still carried on the object and still drives styling. */}
                  <p className="text-xs text-text-muted mb-0.5">
                    {source.displayName}
                  </p>
                  <p
                    className={`text-xs font-medium ${
                      !isMultiSource && source.key === "betting"
                        ? "text-sm font-semibold text-text-primary"
                        : ""
                    }`}
                    style={
                      isMultiSource || source.key !== "betting"
                        ? { color: source.color }
                        : undefined
                    }
                  >
                    {formatProb(source.value)}
                  </p>
                </div>
              ))}
            </div>
          )}

          </>
          )}

          {/* #7878 — a stale right edge, named as such. Never a price: "none
              since" is the whole claim; whether the market was quiet, closed
              or unpolled is not something this payload can say. */}
          {gapNotes.length > 0 && (
            <div className={sourceEntries.length > 0 || (showBlendLine && bainLuckEntry) ? "mt-2 pt-2 border-t border-surface-border space-y-1" : "space-y-1"}>
              {gapNotes.map((note) => (
                <div key={`gap-${note.key}`} data-testid="chart-gap-note">
                  <p className="text-xs text-text-muted mb-0.5" style={{ color: note.color }}>
                    {note.displayName}
                  </p>
                  <p className="text-xs text-text-muted italic">{note.text}</p>
                </div>
              ))}
            </div>
          )}

          {/* Bookmaker breakdown (sportsbooks-only mode) */}
          {bookmakerEntries.length > 0 && (
            <div className="mt-2 pt-2 border-t border-surface-border">
              <p className="text-xs text-text-muted mb-1">By sportsbook:</p>
              {bookmakerEntries.map((entry) => {
                const bookmaker = entry.dataKey.replace("_delta", "");
                const homeProb = entry.value as number; // 0–100 axis (nulls filtered above)
                // #3892 — same rule as the edge callout above, and for the same
                // reason: `toFixed(0)` on the axis value rounds
                // `57.49999999999999` down to 57 where the contract says 58.
                //
                // It also rounded the two ends INDEPENDENTLY, so a book quoting
                // an exact complement on the half-percent grid could print
                // `57% / 43%` beside `58%` in the hero. Deriving the second end
                // from the first keeps a sportsbook's own pair summing to 100.
                const percents = chartAxisPercents(homeProb);
                // A book with no usable number is omitted rather than listed
                // with a placeholder — same reason as the callout above.
                if (percents.home === null || percents.away === null) return null;
                // #6858 — the same boundary rule as the callout and the hero. A
                // book quoting 0.999 read `100% / 0%` here while the hero on the
                // same page read `>99%`.
                return (
                  <p key={bookmaker} className="text-xs text-text-muted">
                    {bookmaker}: {percents.homeLabel} /{" "}
                    {percents.awayLabel}
                  </p>
                );
              })}
            </div>
          )}
        </ViewportFittedTooltipCard>
      );
    }
    return null;
  };

  return (
    <div
      className={fillContainer ? "flex flex-col h-full gap-1" : "space-y-3"}
      /* HOW MANY PERIOD CHIPS THIS CHART WILL DRAW, on the wrapper (CERT-1984).
         Same reason as ScoreDifferentialChart's `data-*-series`: recharts renders
         nothing inside `ResponsiveContainer` without a viewport, so a server
         render — all a guard or the capture rig can see — cannot observe a
         `<ReferenceLine>`. A guard that looked for the missing "1H" label would
         pass on both arms and be worth nothing. This is the count actually
         rendered below, after the drawn-line bound. */
      data-period-boundaries={filteredPeriodBoundaries.length}
      /* #6882: which row each surviving label lands on, in x order —
         "0,0,1,0" is the NFL shape. recharts draws no <ReferenceLine> in a
         server render (no viewport), so the stagger is unobservable in the
         markup; this is the same channel CERT-1984 opened for the count. */
      data-period-label-rows={filteredPeriodBoundaries.map((b) => (b as { labelRow?: number }).labelRow ?? 0).join(",")}
      /* #7940: WHICH END the strip is anchored to — "top" or "bottom". The rows
         above say how the labels stack relative to their band and cannot say
         which band that is, so a chart with the strip in the wrong place reports
         an identical row shape. Server-render-safe for the same reason the rows
         channel is: the decision is data-space, so it is decided before any
         viewport exists, unlike the `<ReferenceLine>`s themselves. */
      data-period-strip-band={periodStripBand}
      /* #7876: WHICH labels survive, in x order — "Q2,HT,Q3,Q4,OT". The count
         and the rows above cannot answer the question that issue was filed
         about: a chart that drew `Q2 Q3 Q4 OT` reported four boundaries on two
         rows and looked healthy, and the only way to see that the missing one
         was HALFTIME is to read the names. */
      data-period-labels={filteredPeriodBoundaries.map((b) => b.label).join(",")}
      /* #7901: WHEN each surviving label is drawn, in x order, as epoch ms.
         The three channels above answer how many, on which row and under what
         name — none of them can see a marker drawn at the WRONG INSTANT, which
         is present, correctly named, correctly spelled and simply not where the
         evidence puts it. `T1` stood 47 minutes left of its served timestamp on
         a late-starting MLB game and every existing guard passed.

         Reading it off the painted rule instead is not an option and not just
         inconvenient: recharts draws no `<ReferenceLine>` without a viewport, so
         a server render sees nothing, and in a browser the rule's x must be
         inverted through the axis — which `tools/period-marker-position-7901.mjs`
         does, and which needs the axis to be linear and its edge ticks to be
         un-shifted. This is the timestamp the component actually handed recharts. */
      data-period-times={filteredPeriodBoundaries.map((b) => parseISO(b.timestamp).getTime()).join(",")}
      /* #6987: the end-callout's printed string, on the wrapper, for the same
         reason as the two above — the label is drawn inside a recharts `shape`,
         which renders nothing without a viewport, so a guard reading the markup
         for "100%" would find nothing on either arm. This is the exact text a
         reader sees beside the dot, not a re-derivation of it: the empty string
         means no callout is drawn at all.
         #11356 — on the team-to-team axis the dot prints the chance of the side
         it sits on, so below 50/50 the printed text is the AWAY side's. This
         attribute stays the HOME side's printable reading — the contract the
         headline-agreement guards and probes compare against the hero — and
         `data-callout-text` carries the exact printed string. Both come from one
         resolved pair, so they always sum to 100. */
      data-callout-label={currentCallout?.homeLabel ?? ""}
      data-callout-text={currentCallout?.label ?? ""}
      /* #6987: the timestamp the callout is anchored to. The defect was never a
         rounding rule — "Since Start" and "All" were labelling two points ten
         minutes apart — so a guard needs to see WHICH point, not only what it
         printed. */
      data-callout-at={currentCallout?.timestamp ?? ""}
      /* #10090: WHICH ADOPTED STATE the end dot draws. `data-callout-at` is its
         minute; this is the exact aggregate point behind it, and the page's
         identity for the line's endpoint is printed only when it is that same
         point — otherwise `unavailable`, never the line's identity borrowed for
         an older dot. `data-chart-history` is the committed coverage behind it. */
      {...chartEndpointAttributes(currentCallout?.blendAt, aggregateEndpointIdentity)}
      /* #6987: the first and last instant this chart puts INK on, in epoch ms —
         `drawnExtent`, the same bound the period chips and the Start flag are
         judged against, not `chartData`'s extent. The callout above is one
         reader of the window; the trailing flat tail was the whole of the
         defect, and only this says where the line actually stops. Empty when
         nothing is drawn. */
      data-drawn-extent={drawnExtent ? `${drawnExtent.startMs},${drawnExtent.endMs}` : ""}
      /* #8370: the "Start" ReferenceLine's category, or "" when none is drawn —
         a server render cannot see a ReferenceLine (same channel as above). */
      data-start-marker={gameStartTime && filteredPeriodBoundaries.length === 0 ? gameStartTime : ""}
      /* #7161: the first and last CATEGORY, in epoch ms, and how many there are.
         Deliberately not `data-drawn-extent`: a categorical XAxis places a tick
         by matching its string against the category list, so a category outside
         the parent's window mis-places a tick whether or not it carries ink —
         which is how `7:00 PM` came to sit left of `3:15 PM`. The ink and the
         categories are two different facts and the guard needs both. */
      data-category-span={
        chartData.length > 0
          ? `${parseISO(chartData[0].timestamp).getTime()},${parseISO(chartData[chartData.length - 1].timestamp).getTime()},${chartData.length}`
          : ""
      }
    >
      {/* Time range selector */}
      <div className="flex flex-wrap items-center gap-1 shrink-0">
        {TIME_RANGE_OPTIONS.filter((option) => startIsKickoff || option.value !== "live").map((option) => {
          const isDisabled = option.value === "live" && !hasPostStartData;
          return (
          <button
            key={option.value}
            disabled={isDisabled}
            /* #6987: which range is ON, said out loud. These two buttons are a
               toggle group, and the only thing that distinguished the selected
               one was its fill — invisible to a screen reader, and readable by a
               probe only as a Tailwind class it would then be pinned to. */
            aria-pressed={timeRange === option.value}
            onClick={() => {
              if (isDisabled) return;
              const previousRange = timeRange;
              handleTimeRangeChange(option.value);
              setHasUserOverridden(true);
              if (eventId) {
                track('chart_time_range', {
                  chart_type: 'probability_trend',
                  event_id: eventId,
                  range: option.value,
                  previous_range: previousRange,
                  has_data: filteredHistory.length > 0,
                  data_points_count: filteredHistory.length,
                });
              }
            }}
            className={`font-medium rounded-full transition-colors ${
              isDisabled
                ? "opacity-30 cursor-not-allowed px-3 py-1.5 text-xs bg-surface-elevated text-text-secondary"
                /* #10362 — the fullscreen view used its own white-on-dark pill
                   (`text-white/15`) from when the modal was black. The dialog is
                   `bg-surface-card` now, so those pills were invisible: the
                   fullscreen chart had a range control nobody could see. One pill. */
                : `px-3 py-1.5 text-xs ${
                    timeRange === option.value
                      ? "bg-text-primary text-surface-deep"
                      : "bg-surface-elevated text-text-secondary hover:bg-surface-border"
                  }`
            }`}
          >
            {option.label}
          </button>
          );
        })}

        {/* Odds-flip toggle — only offered when there are crossings to show.
            Hidden in the compact fillContainer (fullscreen) layout.
            #4882: the label names the market, not the score — see the counter. */}
        {!fillContainer && crossingCount > 0 && (
          <button
            onClick={() => setShowCrossings((v) => !v)}
            className={`ml-auto flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-full transition-colors ${
              showCrossings
                ? "bg-text-primary text-surface-deep"
                : "bg-surface-elevated text-text-secondary hover:bg-surface-border"
            }`}
            title={showCrossings ? "Hide the odds flips" : "Show the odds flips"}
            aria-pressed={showCrossings}
          >
            <svg width="9" height="9" viewBox="0 0 10 10" className="shrink-0">
              <polygon points="5,0 10,5 5,10 0,5" fill="currentColor" />
            </svg>
            Odds flipped ({crossingCount})
          </button>
        )}
        {atlasMode && atlasSelectionBus && (
          <div className="w-full pt-1">
            <AtlasOddsChartHeader
              bus={atlasSelectionBus}
              settled={atlasSettledResult !== null}
              showOpening={atlasIncludesOpening}
              showRecordedReading={atlasShowsRecordedMarks}
              recordedReadingCount={atlasObservationRows.length}
            />
          </div>
        )}
      </div>

      {/* Probability Chart with vertical team labels */}
      <div className={`flex ${fillContainer ? "flex-1 min-h-0" : "h-80"}`}>
        {/* ═══ THE GUTTER IS AN AXIS, NOT TWO MORE SERIES NAMES (#2448) ═══

            Alex, on `/events/15293846`: *"the y-axis is labelled with both
            player names vertically, while the single plotted line is labelled
            `Betting Odds` — three labels, one line."*

            He was right about what he saw and the names were not the error. The
            axis genuinely runs from "the away player wins" at 0% to "the home
            player wins at 100%", so both names belong in the gutter — they are
            its two POLES. What was missing is the only thing that turns two
            names into an axis: a DIRECTION. Without it a reader has two names,
            a 0–100 scale and a line, and no rule connecting them; every one of
            the three labels is equally likely to be the line's.

            One caret per pole fixes it and adds no words. `↑ BERRETTINI` at the
            top and `↓ WAWRINKA` at the bottom says "up is Berrettini", which is
            exactly the missing rule, and the section heading above the chart
            ("Win Probability") already names the quantity while the legend
            below names the source. Three ideas, each said once, instead of
            three names competing to be the same one.

            `aria-hidden` on the caret and a real sentence in `sr-only`: a
            screen reader cannot see which end of a gutter a label is at, so the
            glyph carries nothing for it and the sentence carries everything. */}
        {/* #11356 — the gutter is drawn in every two-pole / one-line state:
            when three soccer lines (Home, Draw, Away) are drawn (Ruling 211-A),
            "up" belongs to no single team, so the one-team pole gutter is hidden. */}
        {!hasSoccerThreeLines && (
        <div
          ref={axisGutterRef}
          className="flex flex-col items-center justify-between py-3 shrink-0"
          style={{ width: 28 }}
          data-axis-top={`${axisEdges.top.side}:${axisEdges.top.percent}`}
          data-axis-bottom={`${axisEdges.bottom.side}:${axisEdges.bottom.percent}`}
        >
          <div
            className="flex items-center gap-1"
            style={axisPoleStyle(axisPoleCaps.home)}
            data-testid="chart-axis-pole"
            data-pole="home"
            data-capped={axisPoleCaps.home !== null ? "true" : undefined}
            title={axisPoleCaps.home !== null ? homeShort : undefined}
          >
            <span className="sr-only">
              The line rises towards {homeShort}: {axisEdgeSentence("top", axisEdges.top)}
            </span>
            {homeTeamLogo && (
              <img src={homeTeamLogo} alt="" width={12} height={12} className="object-contain shrink-0" style={{ transform: "rotate(90deg)" }} />
            )}
            <span
              aria-hidden="true"
              data-axis-label
              className="text-[11px] font-bold uppercase tracking-wider"
              style={{ color: teamTextColor(effectiveHomeTeamColor) || "#16a34a", ...axisLabelStyle(axisPoleCaps.home) }}
            >
              {"↑"} {homeShort}
            </span>
          </div>
          {/* #10318: NO AWAY POLE ON A THREE-WAY QUESTION. The line is the home
              side's chance; on a market that prices a draw, its bottom is "the
              home side does not win" (a draw OR the away side), never the away
              side at 100%. The gutter keeps the home pole alone, the same rule
              as the tooltip's withheld away cell (#6238). */}
          {!awayWithheld && (
            <div
              className="flex items-center gap-1"
              style={axisPoleStyle(axisPoleCaps.away)}
              data-testid="chart-axis-pole"
              data-pole="away"
              data-capped={axisPoleCaps.away !== null ? "true" : undefined}
              title={axisPoleCaps.away !== null ? awayShort : undefined}
            >
              <span className="sr-only">
                The line falls towards {awayShort}: {axisEdgeSentence("bottom", axisEdges.bottom)}
              </span>
              {awayTeamLogo && (
                <img src={awayTeamLogo} alt="" width={12} height={12} className="object-contain shrink-0" style={{ transform: "rotate(90deg)" }} />
              )}
              <span
                aria-hidden="true"
                data-axis-label
                className="text-[11px] font-bold uppercase tracking-wider"
                style={{ color: teamTextColor(effectiveAwayTeamColor) || "#2563eb", ...axisLabelStyle(axisPoleCaps.away) }}
              >
                {"↓"} {awayShort}
              </span>
            </div>
          )}
        </div>
        )}

        {/* Chart area. #10249: Recharts' own touch handling never ends an
            inspection, so the last finger lifting ends it here. */}
        {/* #4974 — while a scrub is snapped to a checkpoint the cursor is drawn
            AT the checkpoint (`SnappedCheckpointCursor`), so recharts' minute
            cursor is hidden rather than draw a second, unsnapped one. */}
        <div
          className={snappedCheckpoint ? "flex-1 min-w-0 [&_.recharts-tooltip-cursor]:hidden" : "flex-1 min-w-0"}
          onTouchStart={() => onChartInspection("touchstart")}
          onTouchEnd={(e) => onChartInspection("touchend", { touchesLeft: e.touches.length })}
          onTouchCancel={(e) => onChartInspection("touchcancel", { touchesLeft: e.touches.length })}
          onPointerMove={(e) => onChartInspection("pointermove", { pointerType: e.pointerType })}
        >
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            ref={chartRef as never}
            data={chartData}
            margin={{ top: 15, right: 10, left: 0, bottom: 5 }}
            onMouseMove={(state: { activeTooltipIndex?: number; chartX?: number }) => {
              // #10249 — after a finger lifts, the only mouse events are the
              // browser's compatibility copies of the tap. They must not
              // re-latch the point that the release just cleared.
              if (touchReleasedRef.current) {
                releaseChartInspection(chartRef.current, onActivePointChange);
                snapTo(null);
                setBlendWithheldAtCursor(false);
                return;
              }
              const idx = state?.activeTooltipIndex;
              const inPlot = idx != null && idx >= 0 && idx < chartData.length;
              // #4974 slice 1 — a checkpoint within reach of the pointer is
              // what the scrub reads: its own value, its own instant, and the
              // cursor drawn at it. Beyond reach there is no blend reading
              // inside the recorded window (those rows are null below).
              // Beyond reach, the pointer's own instant decides: inside the
              // window the blend reads nothing, even where recharts' nearest
              // minute row sits outside it and still holds a legacy value.
              const rowXs =
                inPlot && checkpointWindow && typeof state.chartX === "number"
                  ? chartRowXs((chartRef.current as { state?: ChartRenderState } | null)?.state ?? {}, rowStartMs.length)
                  : null;
              const scrub = rowXs
                ? scrubAtPointer(drawableCheckpoints, checkpointWindow, state.chartX!, rowStartMs, rowXs)
                : null;
              const readout = scrub?.readout ?? null;
              const blendWithheld = scrub?.blendWithheld ?? false;
              snapTo(readout);
              setBlendWithheldAtCursor(blendWithheld);
              if (!onActivePointChange) return;
              if (!inPlot) {
                onActivePointChange(null);
                return;
              }
              if (readout) {
                const at = chartData[readout.vertex.rowIndex];
                onActivePointChange({
                  timestamp: readout.vertex.t,
                  homeProb: readout.vertex.p,
                  awayProb: 1 - readout.vertex.p,
                  homeScore: at._homeScore as number | null | undefined,
                  awayScore: at._awayScore as number | null | undefined,
                  period: at._period as string | null | undefined,
                  clock: at._clock as string | null | undefined,
                  clockApprox: at._clockApprox as boolean | undefined,
                  periodObservedAt: at._periodObservedAt as string | null | undefined,
                  periodApprox: at._periodApprox as boolean | undefined,
                  clockObservedAt: at._clockObservedAt as string | null | undefined,
                  scoreObservedAt: at._scoreObservedAt as string | null | undefined,
                  scoreApprox: at._scoreApprox as boolean | undefined,
                  scoringPlay: at._scoringPlay as ScoringPlay | null | undefined,
                });
                return;
              }
              const pt = chartData[idx];
              const delta = blendWithheld ? null : (pt[primarySeriesKey] as number | null);
              // #7878 — a minute the primary series does not support (the
              // stretch after a stale edge) has no number to hand the hero.
              // The old `: 0.5` fallback would have
              // printed 50% there; clearing the hover is the honest answer
              // and is what `onMouseLeave` already does.
              if (delta == null) {
                onActivePointChange(null);
                return;
              }
              const homeProb = chartAxisToHomeProb(delta); // 0–100 axis → 0–1
              onActivePointChange({
                timestamp: pt.timestamp,
                homeProb,
                awayProb: 1 - homeProb,
                homeScore: pt._homeScore as number | null | undefined,
                awayScore: pt._awayScore as number | null | undefined,
                period: pt._period as string | null | undefined,
                clock: pt._clock as string | null | undefined,
                clockApprox: pt._clockApprox as boolean | undefined,
                periodObservedAt: pt._periodObservedAt as string | null | undefined,
                periodApprox: pt._periodApprox as boolean | undefined,
                clockObservedAt: pt._clockObservedAt as string | null | undefined,
                scoreObservedAt: pt._scoreObservedAt as string | null | undefined,
                scoreApprox: pt._scoreApprox as boolean | undefined,
                scoringPlay: pt._scoringPlay as ScoringPlay | null | undefined,
              });
            }}
            onMouseLeave={() => {
              snapTo(null);
              setBlendWithheldAtCursor(false);
              if (onActivePointChange) onActivePointChange(null);
            }}
          >
            {/*
              #3425: the `probFillGradient-<id>` <defs> block that stood here is
              gone. It was DEAD — one definition, and not a single
              `fill="url(#probFillGradient-…)"` anywhere in the frontend, no
              <Area>, nothing. It painted nothing and never had, but it emitted
              its two <stop offset="NaN"> on every event page (8+ console errors
              a load), because its offset came from a `dataMax / (dataMax -
              dataMin)` written for the old mirrored ±50 delta axis and read
              through a guard that let `undefined` through.

              Deleted rather than repaired: computing a correct split for a
              gradient nothing references would be inventing a visual nobody
              asked for and changing every event page's fill to do it. If the
              two-tone fill is wanted back, it is a design decision with a fresh
              offset — the midpoint on today's 0–100 axis is 50, not 0.
            */}
            <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,0,0,0.06)" />
            <XAxis
              dataKey="time"
              tick={{ fontSize: 12, fill: "#6B7280" }}
              tickLine={false}
              axisLine={{ stroke: "rgba(0,0,0,0.1)" }}
              tickFormatter={zoneOnLastTick(chartData, sharedTicks)}
              {...(sharedTicks
                ? { ticks: sharedTicks }
                : { interval: chartData.length <= 10 ? 0 : "preserveStartEnd", minTickGap: 50 }
              )}
            />
            <YAxis
              domain={yDomain}
              ticks={yTicks}
              // #3973: the domain is now narrower than the data can be, so
              // the handful of samples outside it must be CLIPPED. recharts
              // does not clamp their coordinates — it emits the true y and
              // fits a clip path only when an axis asks for one. With this
              // off, no clip path is fitted and the early spike is painted at
              // its true height: outside the plot, over the card's chrome.
              allowDataOverflow
              width={44}
              tick={renderYTick}
              tickLine={false}
              axisLine={{ stroke: "rgba(0,0,0,0.1)" }}
            />
            {/* 50% reference line.

                #3525: IT USED TO CARRY A `50%` LABEL AND THAT LABEL WAS NEVER
                ONCE READ BY ANYONE. `position: "right"` puts a label OUTSIDE the
                plot's right edge, and this chart's right margin is 10px against
                a ~22px label, so what actually reached the page was a bare `5`
                clipped at the card boundary, floating beside the dashes at the
                50% gridline with nothing to attach it to. Alex's reading of it —
                a digit a reader can take for a score or a set count — is the
                whole cost, and there was no benefit on the other side of it:
                `yTicks` already includes 50 and the left axis already prints
                `50%` on this exact line, so the label was a duplicate even in the
                world where it rendered. Deleted rather than moved inside, because
                moving it in would put a second `50%` on a chart that already has
                one. The guard is on the class: no rendered text outside a
                chart's plot bounds. */}
            {/* #3973 pins `ifOverflow` rather than leaving it defaulted. The
                axis is no longer always 0–100, so 50 is no longer always on it:
                a market that never approaches 50 has no crossing, nothing
                drawn at 50, and no use for a dashed rule welded to its plot
                frame. `discard` (recharts' default, stated here because it is
                now load-bearing) drops it in that case. The value that must
                never appear is `extendDomain` — it would pull 50 back into the
                domain and silently undo the zoom for every narrow market. Both
                halves of #3525's reasoning below survive: whenever the line
                touches 50, `computeWinProbYAxis` keeps 50 in the domain and on
                the tick set, so the axis is still printing `50%` on this
                exact line. */}
            <ReferenceLine
              y={50}
              ifOverflow="discard"
              stroke="rgba(0,0,0,0.2)"
              strokeWidth={1.5}
              strokeDasharray="4 4"
            />
            {/* #7878 — `filterNull={false}`: recharts' default drops every
                null-valued entry and then renders no card at all when none
                remain, which is exactly the minute after a stale edge. The
                card has something true to say there ("last reading …, none
                since"), so it must be asked. `CustomTooltip` still
                shows a number only for entries that carry one, and returns
                nothing when it has neither a number nor a note. */}
            {/* #10249 — `active={false}` once a finger has lifted, so no later
                data can bring back the card the release cleared. `undefined`
                otherwise, which leaves Recharts in charge as before. */}
            <Tooltip
              content={<CustomTooltip />}
              filterNull={false}
              active={touchReleased ? false : undefined}
            />

            {/* #7878 — `connectNulls` is GONE from every observation series
                below. It was the second half of the defect: the forward-fill
                left no nulls to connect, and where the fill withdraws a carry
                after a stale right edge, `connectNulls` would draw the line
                on regardless. #11929: an interior hole is not withdrawn at
                all — the forward-fill carries through it and the line is one
                ordinary segment, with no connector, dash or label. The
                backend blend keeps its `connectNulls`: it is not an
                observation series and is not judged here. */}
            {/* #10090 — every probability line below is `isAnimationActive={false}`.
                Recharts' default eases each new data array in over 1.5 s, and
                when the row count changes (every history read on a live page:
                the 32 s poll and the fresh read a frame asks for) it starts
                each vertex from a NEIGHBOURING row's old position. Measured on
                a held live page (15326254): the line's live end jumped ~5–10 px
                to a value no source published and slid back for ~1.5 s after
                each read, while the hero had adopted the frame within 30 ms.
                A price lands where it is, on the next paint. */}
            {/* ── MODE B: Sportsbooks-only — individual bookmaker lines (thin grey) ── */}
            {!isMultiSource && bookmakers.map((bookmaker) => (
              <Line
                key={`${bookmaker}_delta`}
                type="linear"
                dataKey={`${bookmaker}_delta`}
                stroke="rgba(0,0,0,0.15)"
                strokeWidth={1}
                dot={false}
                isAnimationActive={false}
                activeDot={{ r: 3, fill: "rgba(0,0,0,0.3)" }}
                legendType="none"
              />
            ))}

            {/* ── MODE A: Multi-source — individual source lines (near-invisible so
                the one blended Bain Luck line clearly dominates, per L2-131) ── */}
            {/* #11356 — with the blend drawn, the source lines wait behind
                "+ N sources" (`sourceLinesShown`): collapsed is one line, and a
                line the axis is not sized to is not painted under it. */}
            {sourceLinesShown && resolvedSources.map((source) => {
              const isPrimarySource = source.dataKey === primarySeriesKey;
              if (hasSoccerThreeLines && !legendExpanded) return null;
              return (
              <Line
                key={source.dataKey}
                type="linear"
                dataKey={source.dataKey}
                name={source.displayName}
                stroke={source.color}
                // UX-P022: these were pinned at width 1 / opacity 0.28 in BOTH
                // states. At that weight, on a light card, a source line that
                // tracks the blend closely is invisible — so pressing
                // "+ N sources" listed the sources in the legend and changed
                // NOTHING on the graph. The control looked broken because, as
                // far as the reader could tell, it was.
                //
                // Collapsed still means blend-dominant (L2-131, and "the blend
                // is the product"). Expanding is the reader explicitly asking to
                // see the spread, so the lines become legible — a deliberate
                // comparison surface, entered on purpose, not shown by default.
                //
                // #3151/#3111: de-emphasis is only correct when something else
                // DOMINATES. `isMultiSource` is true at ONE non-betting source
                // (its own comment says so), and `showBlendLine` needs a backend
                // aggregate — so a Kalshi-only match took this branch with no
                // blend line above it, and the only line on the plot was a 1px
                // 28%-opacity dash. Measured in the production DOM for
                // /events/15300276: 559 points, `stroke-opacity: 0.28`, a
                // correct 852px path nobody can see. It reads as an empty chart.
                //
                // `primarySeriesKey` already names the series the lead-change
                // count and the current-probability callout are computed from.
                // Drawing THAT one at full weight is what keeps the line the
                // reader sees and the numbers printed beside it the same line.
                // When a blend IS drawn it owns `primarySeriesKey`, no source
                // matches, and every source stays faint exactly as before.
                strokeWidth={isPrimarySource ? 2.5 : legendExpanded ? 1.75 : 1}
                strokeOpacity={isPrimarySource ? 1 : legendExpanded ? 0.85 : 0.28}
                strokeDasharray={source.dashPattern ?? undefined}
                dot={false}
                isAnimationActive={false}
                activeDot={{ r: isPrimarySource ? 4 : 3, fill: source.color }}
              />
              );
            })}
            {/* MODE B's non-betting branch used to stand here, drawing
                `nonBettingSources` at strokeWidth 2.5 under `!isMultiSource`.
                It could never run: `isMultiSource` IS `nonBettingSources.length
                > 0`, so `!isMultiSource` guarantees the array it maps is empty.
                The single-source case it was written for always fell into MODE
                A above instead and was drawn faint — which is #3151/#3111.
                Removed rather than left as a second place to fix the same bug;
                MODE A now handles the primary source at full weight. */}

            {/* Legacy ESPN line (when winProbHistory not available and not multi-source) */}
            {!isMultiSource && !useNewWinProbData && filteredEspnHistory.length > 0 && (
              <Line
                type="linear"
                dataKey="espnDelta"
                name="ESPN Model"
                stroke={sourceHex("espn")}
                strokeWidth={2.5}
                strokeDasharray="6 3"
                dot={false}
                isAnimationActive={false}
                activeDot={{ r: 4, fill: sourceHex("espn") }}
              />
            )}

            {/* Area fill removed — was causing green semi-circle artifacts */}

            {/* Ruling 211-A: soccer charts draw all three lines — Home, Draw (lighter grey), and Away — on 0 to 100 */}
            {hasSoccerThreeLines && (
              <>
                <Line
                  type="linear"
                  dataKey="soccerDrawDelta"
                  name="Draw"
                  stroke={soccerDrawLineHex}
                  strokeWidth={2}
                  dot={false}
                  isAnimationActive={false}
                  activeDot={{ r: 4, fill: soccerDrawLineHex }}
                  connectNulls={showBlendLine}
                />
                <Line
                  type="linear"
                  dataKey="soccerAwayDelta"
                  name={awayShort}
                  stroke={soccerAwayLineHex}
                  strokeWidth={2.75}
                  dot={false}
                  isAnimationActive={false}
                  activeDot={{ r: 4.5, fill: soccerAwayLineHex }}
                  connectNulls={showBlendLine}
                />
                <Line
                  type="linear"
                  dataKey="soccerHomeDelta"
                  name={homeShort}
                  stroke={soccerHomeLineHex}
                  strokeWidth={2.75}
                  dot={false}
                  isAnimationActive={false}
                  activeDot={{ r: 5, fill: soccerHomeLineHex }}
                  connectNulls={showBlendLine}
                />
              </>
            )}

            {/* ── MODE A: Multi-source — aggregated Bain Luck line (prominent, on top) ── */}
            {!hasSoccerThreeLines && showBlendLine && !legacyBlendSides && (
              <Line
                type="linear"
                dataKey="bainLuckDelta"
                name={BAIN_LUCK_CONFIG.displayName}
                stroke={BAIN_LUCK_CONFIG.color}
                strokeWidth={3}
                dot={false}
                isAnimationActive={false}
                activeDot={{ r: 5, fill: BAIN_LUCK_CONFIG.color }}
                connectNulls
              />
            )}
            {/* #4974 slice 1 — with checkpoints shown, the legacy blend is two
                lines: the rows before the recorded window and the rows after
                it. No segment can join the two sides, however close their rows
                sit (a window inside one minute has no row of its own to break
                on), and each side keeps today's `connectNulls`. They only READ
                `bainLuckDelta`; the tooltip reads the row (`tooltipType`). */}
            {!hasSoccerThreeLines && showBlendLine && legacyBlendSides &&
              legacyBlendSides.map((side) => (
                <Line
                  key={side.key}
                  type="linear"
                  dataKey={side.read}
                  name={BAIN_LUCK_CONFIG.displayName}
                  stroke={BAIN_LUCK_CONFIG.color}
                  strokeWidth={3}
                  dot={false}
                  isAnimationActive={false}
                  activeDot={{ r: 5, fill: BAIN_LUCK_CONFIG.color }}
                  connectNulls
                  tooltipType="none"
                />
              ))}

            {/* #4974 slice 1 — one dot per recorded checkpoint, at its own
                instant, and nothing joining two of them: no stroke, no step, no
                area. An unrecorded stretch is empty space. A snapped scrub draws
                its cursor at the checkpoint and enlarges that one dot. */}
            {drawableCheckpoints.length > 0 && (
              <Customized component={<ChartRowMarks
                layerClassName="publication-checkpoints"
                rowStartMs={rowStartMs}
                rows={drawableCheckpoints.map((v) => ({
                  index: v.rowIndex,
                  y: homeProbToChartAxis(v.p),
                  atMs: v.tMs,
                  payload: { checkpointRev: v.rev },
                }))}
                shape={(props: { cx?: number; cy?: number; payload?: Record<string, unknown> }) => {
                  const { cx = 0, cy = 0 } = props;
                  const rev = props.payload?.checkpointRev;
                  const snapped = snappedCheckpoint !== null && snappedCheckpoint.vertex.rev === rev;
                  return (
                    <circle
                      data-checkpoint-rev={typeof rev === "number" ? rev : undefined}
                      cx={cx}
                      cy={cy}
                      r={snapped ? 4 : CHECKPOINT_DOT_RADIUS_PX}
                      fill={BAIN_LUCK_CONFIG.color}
                      stroke="none"
                    />
                  );
                }}
              />} />
            )}
            {snappedCheckpoint && (
              <Customized component={<SnappedCheckpointCursor x={snappedCheckpoint.x} />} />
            )}

            {/* ── MODE B: Sportsbooks-only — betting odds line (solid, prominent, on top).
                Dark slate (#0f172a), NOT the old near-white #e5e7eb that vanished on
                the light-mode card (L2-131 "the blend line absent/gray"). ── */}
            {!hasSoccerThreeLines && !isMultiSource && (
              <Line
                type="linear"
                dataKey="homeDelta"
                name={sourceLabel("betting")}
                stroke={sourceHex("betting")}
                strokeWidth={3}
                dot={false}
                isAnimationActive={false}
                activeDot={{ r: 5, fill: sourceHex("betting") }}
              />
            )}

            {/* #10093 — a live minute's real low-to-high, inked at that minute
                in the primary line's own colour (see `intraMinuteRanges`). The
                line still passes through the minute's last reading, which is
                the number the hero and callout print. Static: nothing animates
                while the price is quiet, and a quiet minute draws nothing.
                #10092: drawn on its ranged rows only (`ChartRowMarks`). */}
            {drawnMinuteRanges.length > 0 && (
              <Customized component={<ChartRowMarks
                rows={drawnMinuteRanges}
                shape={(props: {
                  cx?: number;
                  cy?: number;
                  payload?: Record<string, unknown>;
                  yAxis?: { scale?: (v: number) => number };
                }) => {
                  const hi = props.payload?.minuteRangeHi;
                  const lo = props.payload?.minuteRangeLo;
                  const scale = props.yAxis?.scale;
                  if (typeof hi !== "number" || typeof lo !== "number" || typeof scale !== "function") return <g />;
                  const { cx = 0, cy = 0 } = props;
                  const y2 = scale(lo);
                  if (!Number.isFinite(cx) || !Number.isFinite(cy) || !Number.isFinite(y2)) return <g />;
                  return (
                    <line
                      data-minute-range-lo={lo}
                      data-minute-range-hi={hi}
                      x1={cx} x2={cx} y1={cy} y2={y2}
                      stroke={primaryLineColor}
                      strokeWidth={2.5}
                      strokeLinecap="round"
                    />
                  );
                }}
              />} />
            )}



            {/* Crossing markers — diamonds at 50% crossings (default off) */}
            {showCrossings && crossingCount > 0 && (
              <Scatter
                dataKey="crossingDelta"
                fill="none"
                shape={(props: { cx?: number; cy?: number; payload?: Record<string, unknown> }) => {
                  if (props.payload?.crossingDelta == null) return <g />;
                  const { cx = 0, cy = 0 } = props;
                  return (
                    <g>
                      <polygon
                        points={`${cx},${cy - 6} ${cx + 5},${cy} ${cx},${cy + 6} ${cx - 5},${cy}`}
                        fill="rgba(0,0,0,0.7)"
                        stroke="rgba(0,0,0,0.3)"
                        strokeWidth={1}
                      />
                      <polygon
                        points={`${cx},${cy - 3} ${cx + 2.5},${cy} ${cx},${cy + 3} ${cx - 2.5},${cy}`}
                        fill="#fbbf24"
                      />
                    </g>
                  );
                }}
                legendType="none"
              />
            )}

            {/* Current probability callout — dot at the last data point.
                #10092: drawn on that one row (`ChartRowMarks`), not as a
                series over every row of the chart. */}
            {currentCallout && (
              <Customized component={<ChartRowMarks
                rows={[{ index: currentCallout.rowIndex, y: currentCallout.delta, payload: chartData[currentCallout.rowIndex], atMs: currentCallout.atMs }]}
                rowStartMs={rowStartMs}
                overlayBehind={endedWithoutResult}
                drawOverlay={
                  atlasMode && atlasSelectionBus && (atlasObservationRows.length > 0 || atlasSettledResult !== null)
                    ? (renderState) => (
                        <AtlasOddsChartMarksLayer
                          {...renderState}
                          bus={atlasSelectionBus}
                          observationRows={atlasObservationRows}
                          rowStartMs={rowStartMs}
                          outcomeName={homeTeam}
                          color={primaryLineColor}
                          includesOpening={atlasIncludesOpening}
                          solidMarkMode={atlasSolidMarkMode}
                          settledResult={atlasSettledResult}
                          currentCallout={currentCallout}
                        />
                      )
                    : undefined
                }
                shape={(props: {
                  cx?: number;
                  cy?: number;
                  payload?: Record<string, unknown>;
                  /* The plot rect, straight from the renderer. recharts hands the
                     shape its resolved `yAxis`, whose `y`/`height` ARE the plot's
                     top and height — so #5581's clamp never re-derives the frame
                     from `margin.top` and cannot drift from the real layout.
                     Optional because the library's types do not promise it; if it
                     ever stops arriving the clamp no-ops back to today's
                     behaviour, and `chartCalloutClearsTheTopStrip5581` goes red,
                     which is how anyone would find out. */
                  yAxis?: { y?: number; height?: number };
                  lineYExtent?: (dataKeys: ReadonlyArray<unknown>, x0: number, x1: number) => { top: number; bottom: number } | null;
                }) => {
                  if (props.payload?.calloutDelta == null) return <g />;
                  const { cx = 0, cy = 0 } = props;
                  const fillColor = hasSoccerThreeLines
                    ? soccerHomeLineHex
                    : showBlendLine
                      ? BAIN_LUCK_CONFIG.color
                      : sourceHex("betting");
                  // #4338 — the plate under the number. Anchored `end` at
                  // `cx - CALLOUT_GAP_PX`, so the glyphs run LEFT from there.
                  // #6858 — the boundary rule's answer, not the bare integer:
                  // `0.001` prints `<1%` here exactly as it does in the hero
                  // directly above. `label.length` still sizes the plate below.
                  const label = currentCallout.label;
                  const textRight = cx - CALLOUT_GAP_PX;
                  const glyphWidth =
                    label.length * CALLOUT_FONT_PX * CALLOUT_MONO_ADVANCE_EM;
                  const glyphHeight = CALLOUT_FONT_PX * CALLOUT_GLYPH_BOX_EM;
                  // #11356 — the labelled line's ink under the plate's own x span.
                  const lineInk = props.lineYExtent?.(
                    calloutLineKeys,
                    textRight - glyphWidth - CALLOUT_PLATE_PAD_X,
                    textRight + CALLOUT_PLATE_PAD_X,
                  );
                  // #5581 — the label's row, which is the dot's row on every
                  // chart that does not finish against the frame. See
                  // `calloutLabelCenterY` for why the dot does NOT move with it.
                  const labelY =
                    props.yAxis?.y != null && props.yAxis?.height != null
                      ? calloutLabelCenterY({
                          cy,
                          plotTop: props.yAxis.y,
                          plotHeight: props.yAxis.height,
                          // #7134 — the strip's DEPTH, read off the same rowed
                          // list the `<ReferenceLine>` labels below are drawn
                          // from, so the band can never disagree with the ink.
                          //
                          // #10502 — and the END it is drawn at (#7940). A
                          // bottom strip is cleared from below, not skipped: the
                          // band is chosen over the whole labelled span while
                          // this label sits where the series ENDS, so a late
                          // collapse puts both at the bottom. A top band is
                          // still never paid for a bottom strip, which is the
                          // half of #7940's reasoning that was right.
                          periodChipRows: periodChipRowCount,
                          periodStripBand,
                          avoid: lineInk
                            ? {
                                top: lineInk.top - CALLOUT_LINE_HALF_STROKE_PX,
                                bottom: lineInk.bottom + CALLOUT_LINE_HALF_STROKE_PX,
                              }
                            : null,
                        })
                      : cy;
                  return (
                    <g
                      data-testid={endedWithoutResult ? "odds-chart-end-callout" : undefined}
                      pointerEvents={endedWithoutResult ? "none" : undefined}
                    >
                      {/* Outer glow */}
                      <circle cx={cx} cy={cy} r={8} fill={fillColor} fillOpacity={0.2} />
                      {/* Inner dot */}
                      <circle cx={cx} cy={cy} r={5} fill={fillColor} stroke="#FFFFFF" strokeWidth={2} />
                      {/* Probability label.

                          #3525 (found by its guard, not by the issue): this
                          was `cx + 12`, anchored `start`, and it had NEVER
                          rendered. The callout marks the LAST data point, and
                          since the right-hand buffer was removed the last data
                          point IS the plot's right edge — so `cx + 12` is
                          always past it, and the svg clips its own overflow.
                          What a reader got was the dot with no number, which is
                          the one thing the callout exists to say; it is visible
                          in `artifacts-live-073/sabalenka-townsend.png`, a
                          ringed green dot at 81% with nothing beside it.

                          It goes on the LEFT unconditionally rather than
                          flipping on a measurement, because there is nothing to
                          measure: the anchor point is the right edge by
                          construction, so the right-hand side is never the
                          answer. 12px clears the dot's 8px glow.

                          #3561, THE HALO: once the number rendered, it rendered
                          ON the line. `cy` is the last data point and the series
                          TERMINATES there, so a label centred on `cy` sits
                          exactly where the line arrives — a collision by
                          construction, not a property of one specimen. It
                          bisected the digits and turned `41%` into `41°`.

                          Lifting it vertically is the obvious answer and is
                          wrong: on a steeply-arriving series the line just left
                          of the dot is ABOVE `cy`, so a lift walks the label
                          into the line instead of out of it, and it would need a
                          clamp against the plot ceiling as well. The label has
                          to stay on the dot's row — it is labelling the dot — so
                          it is made legible OVER ink instead. A painted-under
                          white stroke is slope-independent and needs no
                          geometry.

                          #5581 NARROWS THAT LAST SENTENCE AND DOES NOT REVOKE
                          IT. The row is still the answer wherever the label fits
                          on it. It does not fit when the series finishes ON the
                          frame: there the clip takes half the glyphs and the
                          period strip takes what is left, so `labelY` above
                          moves the row by the least that makes it readable.
                          Note this paragraph already named the ceiling clamp
                          such a move would need — that was a reason not to lift
                          the label for a DIFFERENT problem, never a reason to
                          leave the frame case cut in half.

                          #4338, THE THICKET: a halo is enough over ONE line and
                          not over the four that cross this label at the plot's
                          busiest end. See `CALLOUT_MONO_ADVANCE_EM` above for
                          the measurement and for why the answer is to fill the
                          same white across the glyph box rather than to move
                          the label — which #3561 already ruled out. The plate is
                          painted here, immediately under the text and after the
                          dot, so paint order is glow → dot → plate → glyphs. */}
                      <rect
                        x={textRight - glyphWidth - CALLOUT_PLATE_PAD_X}
                        y={labelY - glyphHeight / 2 - CALLOUT_PLATE_PAD_Y}
                        width={glyphWidth + CALLOUT_PLATE_PAD_X * 2}
                        height={glyphHeight + CALLOUT_PLATE_PAD_Y * 2}
                        rx={3}
                        fill="#FFFFFF"
                      />
                      <text
                        x={textRight}
                        y={labelY}
                        textAnchor="end"
                        dominantBaseline="central"
                        fill={fillColor}
                        stroke="#FFFFFF"
                        strokeWidth={3}
                        paintOrder="stroke"
                        fontSize={11}
                        fontWeight={700}
                        fontFamily="monospace"
                      >
                        {/* The same `label` the plate was sized from. Printing
                            `{currentCallout.homeProb}%` here instead would let
                            the string and its backing drift apart silently. */}
                        {label}
                      </text>
                    </g>
                  );
                }}
              />} />
            )}

            {/* ── EVENT MARKERS: LAST CHILDREN ON PURPOSE (#6964) ──────────────

                A reader on `/events/14638444` (Bills–Lions, 390px) saw the `Q3`
                marker on the score-differential chart render as a bare `3`. The
                label text was never wrong: the orange step line ran through the
                same pixels and painted the `Q` out.

                These three blocks used to sit above the series and pass
                `isFront`, with a comment claiming they were "rendered in front of
                data area". `isFront` IS A DEAD PROP. In recharts 2.15.4 it appears
                exactly once per reference component — `isFront: false` in
                defaultProps — and is read nowhere in the library; it is also in
                the `.d.ts`, so it type-checks and nothing ever warned. It is a
                recharts v1 survival.

                SVG has no z-index, so paint order is document order, and
                `renderByOrder` (util/ReactUtils) pushes children in JSX order.
                Measured on production before the move: every reference-line group
                sat at document index 51–69 and every series at 73–127 — markers
                under data on BOTH charts, on every event page, not just this one.

                So the only thing that puts an annotation above the plot is being
                later in this list. Moving these costs nothing and there is no
                prop that substitutes for it.

                The horizontal guide rules (`y=50` here, `y=0` on the score chart)
                deliberately stay above the series: they are background rules a
                reader reads the data AGAINST, not annotations that sit on top.
                `artifacts/ux-1366/paint-order-6964.mjs` re-measures any page. */}
            {/* Game Start marker — solid line at commence_time */}
            {gameStartTime && filteredPeriodBoundaries.length === 0 && (
              <ReferenceLine
                x={gameStartTime}
                stroke="rgba(0,0,0,0.25)"
                strokeWidth={1.5}
                label={{
                  value: "Start",
                  position: "insideTopLeft",
                  style: { fontSize: 11, fill: "rgba(0,0,0,0.6)", fontWeight: 700 },
                }}
              />
            )}
            {/* Period boundary markers (#6882 stagger; #6964 paint order) */}
            {filteredPeriodBoundaries.map((b) => (
              <ReferenceLine
                key={`period-${b.label}-${b.timestamp}`}
                x={b.time}
                // #3348 — an ESTIMATE is drawn as one. The server places a
                // tier-4 marker by arithmetic on `commence_time`; it used to
                // reach this rule byte-identical to an observed transition.
                // Dotted and fainter, with a `~` on the chip, so a reader can
                // tell "we saw the 2nd half start here" from "halves usually
                // start about here". Observed markers render exactly as before.
                stroke={isEstimatedBoundary(b) ? "rgba(0,0,0,0.18)" : "rgba(0,0,0,0.25)"}
                strokeWidth={1.5}
                strokeDasharray={isEstimatedBoundary(b) ? "2 4" : "6 4"}
                label={{
                  value: periodBoundaryChipLabel(b),
                  // #6882: `dy` shifts the whole text block down from whatever
                  // `position` computed — recharts keeps `dy` through
                  // `filterProps` (it is an SVG text attribute) and `Text` adds it
                  // to y. Row 0 passes 0, so an unstaggered label is byte-identical
                  // to what it rendered before.
                  //
                  // #7940: and which FRAME it is anchored to now follows the
                  // series, so a home win no longer rules its own line through
                  // the `Q4` glyphs. `periodStripBand` is "top" for every chart
                  // whose series is not decisively pinned to one end.
                  ...periodLabelPlacement(b as { labelPosition?: string; labelRow?: number }, periodStripBand),
                  style: {
                    fontSize: 11,
                    fill: isEstimatedBoundary(b) ? "rgba(0,0,0,0.45)" : "rgba(0,0,0,0.65)",
                    fontWeight: isEstimatedBoundary(b) ? 500 : 700,
                  },
                }}
              />
            ))}
            {/* Final marker — exactly one, at the game-end snapshot (settled only).
                THE LINE, AND DELIBERATELY NO LABEL (#3541).

                It used to carry `value: "Final"` at `insideTopLeft`, and what
                reached every settled event page was a bare `F`. `finalMarkerTime`
                is the LAST chart category, which since the right-hand buffer was
                removed is the plot's right rule — and `insideTopLeft` anchors the
                text `start` there, so it grows out of the svg and is clipped to
                its first glyph. That is structural, not a breakpoint: the same
                orphan `F` is on the 1280px shot as on the 390px one, because the
                svg ends 10px past the rule at every width.

                Anchoring it inside instead is the expensive answer and buys
                nothing. `insideTopRight` grows the text LEFT out of the right
                rule, into the space UX-P022 above reserves for the last period
                boundary — and `minSpacing` (7% of the chart) is sized for labels
                that all grow the same way, while the Final marker is deduped only
                against final-LIKE boundaries, so a `Q4` or `T9` can sit right
                beside it. Making the spacing rule bidirectional would be real
                work to restore a word the page already says twice: the hero
                carries a FINAL chip, and the line's own position at the end of
                the timeline is the part that carries information. So the marker
                keeps its full stop and loses its caption.

                Guarded by `chartTextStaysInsideThePlot.test.tsx`, which pins BOTH
                halves — no text off the right edge, and this line still drawn. */}
            {finalMarkerTime && (
              <ReferenceLine
                x={finalMarkerTime}
                stroke="rgba(0,0,0,0.35)"
                strokeWidth={1.5}
              />
            )}
          </ComposedChart>
        </ResponsiveContainer>
        </div>
      </div>

      {/* Source legend.
          #11356 — in the full-size view the plot is the flex remainder, so a
          legend that wrapped onto a second row when Sources opened took that
          row's height out of the plot. There it stays one row and scrolls
          sideways instead; the card's plot has a fixed height and keeps its
          wrapping legend below it. */}
      <div
        className={
          fillContainer
            ? "flex flex-nowrap items-center justify-start gap-x-4 shrink-0 overflow-x-auto whitespace-nowrap"
            : "flex flex-wrap items-center justify-center gap-x-4 gap-y-1 shrink-0"
        }
        style={fillContainer ? { justifyContent: "safe center" } : undefined}
        data-testid="chart-source-legend"
      >
        {/* Ruling 211-A: three-line soccer legend (Home, Draw, Away) */}
        {hasSoccerThreeLines && (
          <div
            className="flex items-center gap-3"
            style={fillContainer ? { order: -2 } : undefined}
            data-testid="soccer-three-line-legend"
          >
            <div className="flex items-center gap-1.5">
              <svg width="18" height="4" className="shrink-0">
                <line x1="0" y1="2" x2="18" y2="2" stroke={soccerHomeLineHex} strokeWidth="2.75" />
              </svg>
              <span className="text-xs font-semibold" style={{ color: soccerHomeLineHex }}>
                {homeShort}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <svg width="18" height="4" className="shrink-0">
                <line x1="0" y1="2" x2="18" y2="2" stroke={soccerDrawLineHex} strokeWidth="2" />
              </svg>
              <span className="text-xs font-medium" style={{ color: soccerDrawLineHex }}>
                Draw
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <svg width="18" height="4" className="shrink-0">
                <line x1="0" y1="2" x2="18" y2="2" stroke={soccerAwayLineHex} strokeWidth="2.75" />
              </svg>
              <span className="text-xs font-semibold" style={{ color: soccerAwayLineHex }}>
                {awayShort}
              </span>
            </div>
          </div>
        )}

        {/* Multi-source mode: Bain Luck aggregated line first (always labeled).
            #1003: gated on showBlendLine, not isMultiSource — a legend entry for a
            line the chart did not draw is the same false claim as the line. */}
        {showBlendLine && (
          !hasSoccerThreeLines ? (
          <div className="flex items-center gap-1.5" style={fillContainer ? { order: -2 } : undefined}>
            <svg width="20" height="4" className="shrink-0">
              <line
                x1="0" y1="2" x2="20" y2="2"
                stroke={BAIN_LUCK_CONFIG.color}
                strokeWidth="3"
              />
            </svg>
            <span className="text-xs font-semibold" style={{ color: BAIN_LUCK_CONFIG.color }}>
              {BAIN_LUCK_CONFIG.displayName}
            </span>
          </div>
          ) : null
        )}

        {/* Multi-source: the individual source lines stay collapsed behind an
            expander so the blend dominates (L2-163 Item 1). Sportsbooks-only mode
            keeps its flat legend (there is no blend to dominate).

            #8066: the gate is `showBlendLine`, not `isMultiSource`. Collapsing
            exists to let the blend dominate, so with no blend drawn there is
            nothing for it to defer to — and the collapse was hiding the name of
            the ONLY line on the plot. A Kalshi-only match rendered a legend
            whose entire content was "+ 1 source" above a 319-point line nobody
            had labelled. #1003's fallback is a real measured source "labelled
            as itself"; that is the half this restores. */}
        {showBlendLine && resolvedSources.length > 0 && !legendExpanded && (
          <button
            type="button"
            onClick={() => setLegendExpanded(true)}
            className="flex items-center gap-1 text-xs text-text-muted hover:text-text-secondary transition-colors"
            aria-expanded={false}
          >
            + {resolvedSources.length} source{resolvedSources.length !== 1 ? "s" : ""}
            <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={3} className="shrink-0">
              <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
            </svg>
          </button>
        )}

        {/* Individual sources — always shown when no blend line dominates; in
            blend mode only once the reader expands the legend. */}
        {(!showBlendLine || legendExpanded) && resolvedSources.map((source) => {
          // #8066: the swatch is drawn at the weight the PLOT gives this
          // series, so the legend can never describe a line the chart did not
          // draw. `primarySeriesKey` is the same discriminator the lines
          // themselves use (MODE A above), which is what keeps the two in step
          // by construction rather than by two lists agreeing. Unchanged in
          // both old modes: with a blend drawn no source is primary, so every
          // swatch stays faint; in sportsbooks-only mode betting IS primary
          // (`dataKey: "homeDelta"`), so it keeps 2.5 at full opacity.
          const isPrimarySource = source.dataKey === primarySeriesKey;
          const inner = (
            <>
              <svg width="20" height="4" className="shrink-0">
                <line
                  x1="0" y1="2" x2="20" y2="2"
                  stroke={source.color}
                  strokeWidth={isPrimarySource ? "2.5" : "1"}
                  strokeDasharray={source.dashPattern ?? undefined}
                  strokeOpacity={isPrimarySource ? 1 : 0.4}
                />
              </svg>
              <span className={`text-xs ${isPrimarySource ? "text-text-secondary hover:text-text-primary" : "text-text-muted"}`}>
                {source.displayName}
              </span>
            </>
          );
          return eventId ? (
            <Link
              key={source.key}
              href={`/events/${eventId}/models`}
              className="flex items-center gap-1.5 hover:underline"
            >
              {inner}
            </Link>
          ) : (
            <div key={source.key} className="flex items-center gap-1.5">
              {inner}
            </div>
          );
        })}

        {/* Collapse control when expanded (multi-source only) */}
        {isMultiSource && legendExpanded && resolvedSources.length > 0 && (
          <button
            type="button"
            onClick={() => setLegendExpanded(false)}
            className="flex items-center gap-1 text-xs text-text-muted hover:text-text-secondary transition-colors"
            aria-expanded={true}
            // #11356 — on the full-size view's one-row legend, Hide sits next to
            // the blend's name, where the reader who opened Sources can reach it
            // without scrolling the row.
            style={fillContainer ? { order: -1 } : undefined}
          >
            Hide
            <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={3} className="shrink-0 rotate-180">
              <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
            </svg>
          </button>
        )}

        {/* Bookmaker legend (sportsbooks-only mode) */}
        {!isMultiSource && bookmakers.length > 0 && (
          <div className="flex items-center gap-1.5">
            <svg width="20" height="4" className="shrink-0">
              <line
                x1="0" y1="2" x2="20" y2="2"
                stroke="rgba(0,0,0,0.15)"
                strokeWidth="1"
              />
            </svg>
            {/* #2442: ONE name per supplier. This legend said "Individual
                sportsbooks" while the page footer said "Sportsbooks" and the
                line itself said "Betting Odds" — three names for one source on
                one screen. The registry decides the noun; the qualifier carries
                the only thing this legend adds, which is that these are the
                separate lines rather than their average.
                #3563: that qualifier used to be `Each {label.toLowerCase()}`,
                which composed with the registry's plural into the non-sentence
                "Each sportsbooks" on every sportsbooks-only page. The phrasing
                now agrees with no number at all — see `separateLinesLabel`. */}
            <span className="text-xs text-text-muted">
              {separateLinesLabel("betting")}
            </span>
          </div>
        )}



        {/* Odds-flip legend (only when the toggle is on) */}
        {showCrossings && crossingCount > 0 && (
          <div className="flex items-center gap-1.5">
            <svg width="10" height="10" className="shrink-0">
              <polygon points="5,1 9,5 5,9 1,5" fill="#fbbf24" />
            </svg>
            <span className="text-xs text-text-muted">
              Odds flipped ({crossingCount})
            </span>
          </div>
        )}
      </div>

      {/* #7878 — a line that ends before the chart does says how old its last
          reading is. Measured against the chart's own right edge (the live
          edge on a live game, the last drawn minute otherwise), never the
          wall clock, so the caption is a fact about the drawing rather than a
          claim that expires the moment it is rendered. "None since" is the
          whole claim: it does not say why. */}
      {!endedWithoutResult && staleTrailingEdges.length > 0 && (
        <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-0.5 shrink-0 mt-1" data-testid="chart-stale-edges">
          {staleTrailingEdges.map((edge) => (
            <span key={`stale-${edge.key}`} className="text-[11px] text-text-muted">
              <span style={{ color: edge.color }}>{edge.displayName}</span>
              {" "}last reading{" "}
              {withReaderZone(format(new Date(edge.interval.fromMs), labelFormat), new Date(edge.interval.fromMs))} · none in the{" "}
              {formatAge(edge.interval.toMs - edge.interval.fromMs)} since
            </span>
          ))}
        </div>
      )}

      {/* #2448: `Tap/hover for details` DELETED.
          Alex read it as body text under a chart, which is what it was — a
          caption whose entire content was an instruction about our own UI. It
          told a mouse user to hover and a phone user to tap, said nothing about
          the match, and sat in the same visual slot the page uses for facts. A
          tooltip that needs a caption announcing tooltips is not made
          discoverable by the caption; it is made noisy. Nothing replaces it. */}
    </div>
  );
}
