"use client";

import { useState, useMemo, useEffect } from "react";
import {
  ComposedChart,
  Line,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
} from "recharts";
import { format, parseISO } from "date-fns";
import {
  makeEnsurePoint,
  fillMinuteGaps,
  carryForward,
  zoneOnLastTick,
  CATEGORY_LABEL_FORMAT,
} from "@/lib/chartTimeline";
import { sourceLabel } from "@/lib/sourceColors";
import { drawnImpliedSpreadSources, stampImpliedSpreadSnapshot } from "@/lib/impliedSpreadAxis";
import { actualScoreSeriesDrawn, sportsbookProjectionDrawable } from "@/lib/scoreDifferentialHeading";
import { scoreDifferentialYTicks } from "@/lib/scoreDifferentialTicks";
import { sportVocab, playedCountAbsence, playedUnits, withUnit } from "@/lib/marketMapUtils";
import { teamShortNames } from "@/lib/teamShortName";
import { useAxisPoleFit } from "@/hooks/useAxisPoleFit";
import { axisPoleStyle, axisLabelStyle, axisCodePair } from "@/lib/axisPoleFit";
import { resolveMatchupTeamColors, teamTextColor } from "@/lib/teamColors";
import type { PlayedLinescore } from "@/lib/marketMapUtils";
import type {
  OddsHistoryPoint,
  BookmakerHistoryPoint,
  ScoreHistoryPoint,
  ESPNHistoryPoint,
} from "@/lib/types";
import type { PeriodBoundary } from "@/lib/periodMarkers";
import { withReaderZone } from "@/lib/readerClock";
import {
  collapseDuplicateTransitions,
  placePeriodLabels,
  anchorPeriodLabels,
  choosePeriodStripBand,
  periodLabelPlacement,
  isEstimatedBoundary,
  periodBoundaryChipLabel,
  PERIOD_LABEL_ROW_HEIGHT_PX,
} from "@/lib/periodMarkers";

interface ScoreDifferentialChartProps {
  history: OddsHistoryPoint[];
  homeTeam: string;
  awayTeam: string;
  commenceTime?: string;
  isLive?: boolean;
  bookmakerHistory?: Record<string, BookmakerHistoryPoint[]>;
  scoreHistory?: ScoreHistoryPoint[];
  /** ESPN history — dense score updates every 60s (supplements sparse ScoreSnapshot data) */
  espnHistory?: ESPNHistoryPoint[];
  currentHomeScore?: number | null;
  currentAwayScore?: number | null;
  eventStatus?: string;
  /** When true, chart fills its parent container height instead of using fixed h-40 */
  fillContainer?: boolean;
  /** Period boundaries for vertical divider annotations */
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
  /** Start timestamp (ISO) from the Win Probability chart — constrains domain to match OddsChart */
  chartStartTime?: string;
  chartEndTime?: string;
  sharedTicks?: string[];
  /** #3419: the format `sharedTicks` were built with. Categories and period
   *  markers must use the SAME string or a tick lands on the wrong column. */
  chartLabelFormat?: string;
  /** External time range from parent — syncs both charts' All/Since Start toggle */
  externalTimeRange?: "all" | "live";
  onTimeRangeChange?: (range: "all" | "live") => void;
  /**
   * The event's sport key (ux/1034 B5). Decides whether `home_score` counts the
   * thing the projection is quoted in — see `hasActualScoreData`. Omitted, the
   * chart behaves exactly as it always has (`sportVocab` answers `true` for a
   * sport it has not been told about; the field's own note says why that
   * default runs the opposite way from `hasDerivedSpread`'s).
   */
  sportKey?: string;
  /**
   * The event's per-set games line (live/073). The chart does not draw it — a
   * final line has no clock — but a page that HOLDS the games may not tell the
   * reader it did not record them, so the note reads off this.
   */
  linescore?: PlayedLinescore | null;
  /**
   * Whether a totals map is actually rendered further down this page (#3240).
   *
   * The note used to send the reader to "the games map below" on the strength
   * of HOLDING the games, which is a different fact from DRAWING them: the map
   * needs a game-total market to build a rail from, and a tennis page can hold
   * a fresh ESPN games line while its only linked markets are a duel and an
   * exact-score field. Three live US Open pages read that way on 2026-09-05.
   *
   * The caller answers this with `totalsMapRenders(gameMarkets)` — the same
   * selectors `MarketMapSection` builds the card from. It defaults to `false`
   * because the failure is one-directional: a note that states the count where
   * a map does exist is merely redundant, while a note pointing at a card that
   * does not is the bug.
   */
  totalsMapPresent?: boolean;
  /** Prediction market spread/total data from binary contracts */
  pmSpreadData?: {
    implied_spreads?: Record<string, { spread: number; home_margin?: number; confidence: number; contracts: { threshold: number; probability: number }[] }>;
    implied_totals?: Record<string, { total: number; confidence: number; contracts: { threshold: number; probability: number }[] }>;
    projected_final?: { home_score: number; away_score: number; spread_source: string; total_source: string } | null;
  } | null;
}

type TimeRange = "all" | "live";

const TIME_RANGE_OPTIONS: { value: TimeRange; label: string }[] = [
  { value: "all", label: "All" },
  { value: "live", label: "Since Start" },
];

interface ChartDataPoint {
  timestamp: string;
  time: string;
  projectedDiff: number | null;
  actualDiff: number | null;
  [key: string]: string | number | null | undefined;
}

/**
 * Combined chart showing projected score differential (spread) and actual score difference.
 * Y-axis centered at 0. Positive = home team leading, negative = away team leading.
 */
export default function ScoreDifferentialChart({
  history,
  homeTeam,
  awayTeam,
  commenceTime,
  isLive = false,
  bookmakerHistory,
  scoreHistory,
  espnHistory,
  currentHomeScore,
  currentAwayScore,
  eventStatus,
  fillContainer = false,
  periodBoundaries,
  homeTeamColor,
  awayTeamColor,
  awayTeamSecondaryColor,
  homeTeamLogo,
  awayTeamLogo,
  homeTeamAbbrev,
  awayTeamAbbrev,
  chartStartTime,
  chartEndTime,
  sharedTicks,
  chartLabelFormat,
  externalTimeRange,
  onTimeRangeChange,
  sportKey,
  linescore,
  totalsMapPresent = false,
  pmSpreadData,
}: ScoreDifferentialChartProps) {
  // #3419: must match the spelling the parent used for `sharedTicks`.
  const labelFormat = chartLabelFormat ?? CATEGORY_LABEL_FORMAT;
  const isClosed = eventStatus === "closed" || eventStatus === "completed";

  /**
   * #6142. The implied-spread snapshot sources this chart draws — computed
   * once here and read by all three draw sites below (the data build, the
   * legend payload, the lines themselves), so a source cannot be painted into
   * the data by one of them and withheld by another.
   *
   * `isClosed` is the same predicate the producer uses for the sibling half of
   * this rule (#5078, `routes/events.py`), which is why the withholding is
   * stated in `impliedSpreadAxis` rather than inline: the two halves read one
   * definition of "final".
   */
  const impliedSpreadSources = useMemo(
    () => drawnImpliedSpreadSources(pmSpreadData?.implied_spreads, isClosed),
    [pmSpreadData, isClosed]
  );

  // #4887 (D123, Alex): the venues' implied margins feed the picture, they do
  // not compete with it — hidden by default behind the same "+ N sources"
  // press the win-probability chart uses, shown on the reader's ask.
  const [impliedSourcesShown, setImpliedSourcesShown] = useState(false);
  const shownImpliedSpreadSources = impliedSourcesShown ? impliedSpreadSources : [];

  const hasPostStartData = useMemo(() => {
    if (!commenceTime) return false;
    const cutoffTime = parseISO(commenceTime);
    // Check any data source for post-start data
    if (history?.some((point) => parseISO(point.timestamp) >= cutoffTime)) return true;
    if (scoreHistory?.some((point) => parseISO(point.timestamp) >= cutoffTime)) return true;
    if (espnHistory?.some((point) => parseISO(point.timestamp) >= cutoffTime)) return true;
    return false;
  }, [history, scoreHistory, espnHistory, commenceTime]);

  const defaultTimeRange: TimeRange =
    (isClosed || isLive) && hasPostStartData ? "live" : "all";
  const [internalTimeRange, setInternalTimeRange] = useState<TimeRange>(defaultTimeRange);

  const timeRange = externalTimeRange ?? internalTimeRange;
  const handleTimeRangeChange = (range: TimeRange) => {
    if (onTimeRangeChange) onTimeRangeChange(range);
    else setInternalTimeRange(range);
  };

  // Sync timeRange when data loads asynchronously
  const [hasUserOverridden, setHasUserOverridden] = useState(false);
  useEffect(() => {
    if (!hasUserOverridden && !externalTimeRange && defaultTimeRange === "live") {
      setInternalTimeRange("live");
    }
  }, [defaultTimeRange, hasUserOverridden]);

  // #8617: baseball's sportsbook "projection" is the ±1.5 run line solved
  // against the total, not a margin. Where that is so, no sportsbook
  // projection is drawn — neither the aggregate line nor the gray per-book
  // lines. The played-score line and implied spreads are untouched.
  const projectionDrawable = sportsbookProjectionDrawable(sportKey);

  // Filter projected history based on time range
  // Use commenceTime directly — no "smart" start skipping (see OddsChart for rationale)
  const filteredHistory = useMemo(() => {
    if (!history || history.length === 0) return [];
    if (timeRange === "all") return history;
    const cutoffTime = commenceTime ? parseISO(commenceTime) : new Date();
    return history.filter((point) => parseISO(point.timestamp) >= cutoffTime);
  }, [history, timeRange, commenceTime]);

  // Filter bookmaker history based on time range
  const filteredBookmakerHistory = useMemo(() => {
    if (!projectionDrawable) return {};
    if (!bookmakerHistory || Object.keys(bookmakerHistory).length === 0)
      return {};
    const entries = Object.entries(bookmakerHistory);
    if (timeRange === "all") {
      const filtered: Record<string, BookmakerHistoryPoint[]> = {};
      for (const [bookmaker, points] of entries) {
        const withScores = points.filter(
          (point) =>
            point.projected_home_score !== null &&
            point.projected_home_score !== undefined
        );
        if (withScores.length > 0) filtered[bookmaker] = withScores;
      }
      return filtered;
    }
    const cutoffTime = commenceTime ? parseISO(commenceTime) : new Date();
    const filtered: Record<string, BookmakerHistoryPoint[]> = {};
    for (const [bookmaker, points] of entries) {
      const withScores = points.filter((point) => {
        const hasScores =
          point.projected_home_score !== null &&
          point.projected_home_score !== undefined;
        if (!hasScores) return false;
        return parseISO(point.timestamp) >= cutoffTime;
      });
      if (withScores.length > 0) filtered[bookmaker] = withScores;
    }
    return filtered;
  }, [bookmakerHistory, timeRange, commenceTime, projectionDrawable]);

  // Filter score history based on time range
  const filteredScoreHistory = useMemo(() => {
    if (!scoreHistory || scoreHistory.length === 0) return [];
    if (timeRange === "all") return scoreHistory;
    const cutoffTime = commenceTime ? parseISO(commenceTime) : new Date();
    return scoreHistory.filter(
      (point) => parseISO(point.timestamp) >= cutoffTime
    );
  }, [scoreHistory, timeRange, commenceTime]);

  // Filter ESPN history based on time range (dense score updates every 60s)
  const filteredEspnHistory = useMemo(() => {
    if (!espnHistory || espnHistory.length === 0) return [];
    if (timeRange === "all") return espnHistory;
    const cutoffTime = commenceTime ? parseISO(commenceTime) : new Date();
    return espnHistory.filter(
      (point) => parseISO(point.timestamp) >= cutoffTime
    );
  }, [espnHistory, timeRange, commenceTime]);

  const bookmakers = useMemo(
    () => Object.keys(filteredBookmakerHistory),
    [filteredBookmakerHistory]
  );

  const hasProjectedScoreData = useMemo(() => {
    if (!projectionDrawable) return false;
    if (!history || history.length === 0) return false;
    return history.some(
      (point) =>
        point.projected_home_score !== null &&
        point.projected_away_score !== null
    );
  }, [history, projectionDrawable]);

  /**
   * ═══ ux/1034 B5: THE FLAT LINE WAS A UNIT ERROR ═══
   *
   * Alex, on `/events/15293830` (Marozsan–Zheng): *"Score Differential is in
   * GAMES (the green projection is the books' game spread); the bug is 'Actual
   * Score Diff' is fed the SET score so it sits flat."*
   *
   * Exactly right. `score_history` for that match is four points — `0-0`,
   * `0-1`, `0-2`, `0-3` — and those are SETS, while `projected_home_score`
   * 15.1 / `projected_away_score` 19.7 are GAMES. The orange line was a
   * three-unit step function drawn under a ±5 game axis, and next to a
   * fluid win-probability chart it reads as a broken widget rather than as
   * the category error it is.
   *
   * **The fix Alex asked for needs data we do not hold.** "Actual = cumulative
   * games differential from ESPN's linescore" is the right answer and the
   * linescore is not in any payload this page fetches: `/api/events/{id}`
   * carries `home_score`/`away_score` as sets and nothing per-set, and
   * `espn_history` is EMPTY for tennis (0 of 798 snapshots on this event).
   * Capturing it is a backend change and is on the bus.
   *
   * ⚠️ **THAT BACKEND CHANGE SHIPPED (live/073) AND THE PARAGRAPH ABOVE IS NOW
   * HISTORY.** `/api/events/{id}` carries `linescore` — the per-set games in
   * our home/away order — for every anchored tennis row. What it does NOT
   * carry is those games AGAINST A CLOCK: the line is a final (or
   * as-of-now) state, and `score_history`'s four stamps are set boundaries,
   * so an actual line drawn here would have one point per set and not one per
   * game. That is a chart-shape decision with its own design, deliberately not
   * taken by the ship that made it possible. What live/073 changes here is only
   * the SENTENCE — a page holding the games may not tell a reader it does not
   * hold them.
   *
   * What ships here is the half that does not need it: the widget keeps its
   * projection, and STOPS DRAWING A LINE IN THE WRONG UNIT. A number in the
   * wrong unit is worse than an absent one — it looks sourced.
   *
   * `sportVocab` decides, not a `startsWith("tennis")` here: the same question
   * is asked by the two market maps on this page, and two answers to it is how
   * one of them comes to disagree with the other.
   */
  const scoreboardCountsTheUnit = sportVocab(sportKey).scoreboardCountsTheUnit;

  /* #6144: the rule above is now STATED in `lib/scoreDifferentialHeading` and
     called from here, because the card's heading is gated on the same question
     — a card headed "Score Differential" that draws no score is #6144 — and
     two spellings of one predicate is how the heading and the series come to
     disagree. The inputs are this component's FILTERED ones, the page's are
     unfiltered; see the helper's note on why that is the right asymmetry. */
  const hasActualScoreData = actualScoreSeriesDrawn({
    sportKey,
    scoreHistory: filteredScoreHistory,
    espnHistory: filteredEspnHistory,
  });

  /**
   * The sentence the chart owes a reader whose actual line is missing.
   *
   * #3136: the claim itself comes from `playedCountAbsence` — shared with the
   * Games map's subtitle a few hundred pixels down the same page, because the
   * two are missing the same number for the same reason and a reader who is
   * told "not captured YET" here and "did not record" there learns to trust
   * neither. Only the wrapping sentence is this widget's own.
   */
  // Short team names, for the axis labels and for the unit note below.
  //
  // #4285 — the same two lines as `OddsChart.tsx`, and this file feeds them to
  // four reader-visible places rather than one: the two axis labels, the goal
  // margin map's PROJECTION (`leader`, below), and a whole SENTENCE in the unit
  // note — which is how a page came to read "FC by 1.5+" and could read "FC won
  // 2 to FC's 1". See OddsChart for the census and for why this is the PAIR
  // form; the reasoning is identical and is not repeated here.
  const { home: homeShort, away: awayShort } = teamShortNames(
    { name: homeTeam, abbreviation: homeTeamAbbrev },
    { name: awayTeam, abbreviation: awayTeamAbbrev },
    sportKey,
  );
  // #8392 — the axis gutter gives each name the room the other does not need.
  // #10156 — and when a name would still be cut, both poles print the served
  // codes instead ("TLSA / UNT", not "GOLDEN … / MEAN G…").
  const {
    gutterRef: axisGutterRef,
    caps: axisPoleCaps,
    labels: axisPoleLabels,
  } = useAxisPoleFit(homeShort, awayShort, axisCodePair(homeTeamAbbrev, awayTeamAbbrev));
  const axisShowsCodes = axisPoleLabels.home !== homeShort || axisPoleLabels.away !== awayShort;

  const unitMismatchNote = (() => {
    if (scoreboardCountsTheUnit) return null;
    const vocab = sportVocab(sportKey);
    if (!vocab.scoreboardUnit) return null;
    // live/073: the page holds the games now. It may still not draw them here —
    // a final line has no clock — but the claim has to change with the fact, and
    // the reader is told where the number IS rather than that there is none.
    const played = playedUnits(vocab, { home: null, away: null }, linescore);
    if (played) {
      const lead = `The scoreboard reports ${vocab.scoreboardUnit}, so the line below is the sportsbooks' projected ${vocab.unitSingular} margin.`;
      // #3240: holding the number and drawing the map are two facts, and the
      // pointer may only be printed on the second. Where there is no card to
      // point at, the note carries the count itself — that page knew the games
      // and printed them nowhere.
      //
      // NAMED, not `17-15`. The settled hero prints the line WINNER-FIRST
      // (`eventOutcome.ts`, reversed when the winner is away) while a games
      // count is held in home/away order, so a bare pair sits under a line
      // running the other way and half the readers will take it backwards —
      // the hazard `formatLinescore`'s own note is about. Naming the sides
      // makes the order unreadable-wrong instead of silently-wrong.
      //
      // Tense tracks the match, like the absence clause below it (#3136): a
      // finished match did not go on winning games after it ended.
      const won = isClosed ? "won" : "has won";
      return totalsMapPresent
        ? `${lead} The ${vocab.unit} played are on the ${vocab.totalTitle.toLowerCase()} below.`
        : `${lead} ${homeShort} ${won} ${withUnit(played.home, vocab)} to ${awayShort}'s ${played.away}.`;
    }
    return `The scoreboard reports ${vocab.scoreboardUnit}, so ${playedCountAbsence(vocab.unit, isClosed)}. The line below is the sportsbooks' projected ${vocab.unitSingular} margin.`;
  })();

  // Build chart data by merging projected and actual score data on timeline.
  // Bucket by minute so each category label is unique (see `labelFormat`,
  // #3419) — required for
  // ReferenceLine period markers to match categorical XAxis values.
  const chartBuild = useMemo(() => {
    const dataMap = new Map<string, ChartDataPoint>();

    const ensurePoint = makeEnsurePoint<ChartDataPoint>(dataMap, () => ({
      projectedDiff: null,
      actualDiff: null,
    }), labelFormat);

    // Seed ALL filtered history timestamps so x-axis matches the Win Probability chart.
    // Without this, points lacking projected_home_score would be skipped and the
    // chart would start later than the Win Probability chart.
    for (const point of filteredHistory) {
      ensurePoint(point.timestamp);
    }

    // Add projected score differentials where available (#8617: and drawable —
    // otherwise the values would still reach the domain and the strip band).
    for (const point of hasProjectedScoreData ? filteredHistory : []) {
      if (
        point.projected_home_score === null ||
        point.projected_away_score === null
      )
        continue;

      const diff = point.projected_home_score - point.projected_away_score;
      const dp = ensurePoint(point.timestamp);
      dp.projectedDiff = Math.round(diff * 10) / 10;

      // Expand valid_until for flat-line rendering
      if (point.valid_until) {
        const endTime = parseISO(point.valid_until);
        const startTime = parseISO(point.timestamp);
        if (endTime.getTime() - startTime.getTime() > 60000) {
          const endDp = ensurePoint(point.valid_until);
          if (endDp.projectedDiff === null) endDp.projectedDiff = Math.round(diff * 10) / 10;
        }
      }
    }

    // Add bookmaker differential lines
    for (const [bookmaker, points] of Object.entries(
      filteredBookmakerHistory
    )) {
      for (const point of points) {
        if (
          point.projected_home_score === null ||
          point.projected_home_score === undefined
        )
          continue;
        const awayScore = point.projected_away_score ?? 0;
        const diff =
          Math.round((point.projected_home_score - awayScore) * 10) / 10;

        const dp = ensurePoint(point.timestamp);
        dp[`${bookmaker}_diff`] = diff;

        // Expand valid_until
        if (point.valid_until) {
          const endTime = parseISO(point.valid_until);
          const startTime = parseISO(point.timestamp);
          if (endTime.getTime() - startTime.getTime() > 60000) {
            const endDp = ensurePoint(point.valid_until);
            if (endDp[`${bookmaker}_diff`] === undefined) {
              endDp[`${bookmaker}_diff`] = diff;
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
        if (point[`${bookmaker}_diff`] === undefined) {
          point[`${bookmaker}_diff`] = null;
        }
      }
    }

    // Add actual score differences from ScoreSnapshot (authoritative when available)
    for (const point of filteredScoreHistory) {
      const diff = point.home_score - point.away_score;
      const dp = ensurePoint(point.timestamp);
      dp.actualDiff = diff;
    }

    // Supplement with ESPN history scores (dense 60s updates, fills gaps between sparse ScoreSnapshots)
    for (const point of filteredEspnHistory) {
      if (point.home_score == null || point.away_score == null) continue;
      const dp = ensurePoint(point.timestamp);
      // Only set if ScoreSnapshot hasn't already set this minute's value
      if (dp.actualDiff === null) {
        dp.actualDiff = point.home_score - point.away_score;
      }
    }

    // Fill missing minutes for uniform x-axis spacing.
    // Both charts use categorical XAxis where each category gets equal pixel width.
    // Without filling gaps, this chart has fewer categories than OddsChart,
    // causing different pixel-per-minute spacing and visible x-axis misalignment.
    // Determine chart domain from authoritative game timeline, not from
    // whatever data happens to exist. commenceTime is the game start;
    // the last ESPN/score/odds timestamp is the game end (or current time if live).
    const allTimestamps = Array.from(dataMap.keys()).sort();
    if (allTimestamps.length >= 2 || commenceTime) {
      let first = allTimestamps.length >= 2
        ? parseISO(allTimestamps[0])
        : parseISO(commenceTime!);
      let last = allTimestamps.length >= 2
        ? parseISO(allTimestamps[allTimestamps.length - 1])
        : first;

      // Sync domain with OddsChart so both charts have identical x-axis
      if (chartStartTime) {
        const startFromParent = parseISO(chartStartTime);
        startFromParent.setSeconds(0, 0);
        first = startFromParent;
      } else if (timeRange === "live" && commenceTime) {
        // Fallback: "Since Start" mode starts at commenceTime
        const gameStart = parseISO(commenceTime);
        gameStart.setSeconds(0, 0);
        if (gameStart < first) first = gameStart;
      }

      if (chartEndTime) {
        const endFromParent = parseISO(chartEndTime);
        endFromParent.setSeconds(0, 0);
        last = endFromParent;  // Match exactly, don't just extend
      }

      fillMinuteGaps(first, last, ensurePoint);
    }

    // Ensure period boundary timestamps have matching chart categories
    if (periodBoundaries && periodBoundaries.length > 0) {
      for (const b of periodBoundaries) {
        ensurePoint(b.timestamp);
      }
    }

    // Prune points outside the shared domain so category count matches OddsChart exactly
    const domainStart = chartStartTime ? parseISO(chartStartTime).getTime() : -Infinity;
    const domainEnd = chartEndTime ? parseISO(chartEndTime).getTime() : Infinity;
    for (const [key, pt] of dataMap) {
      const t = parseISO(pt.timestamp).getTime();
      if (t < domainStart || t > domainEnd) dataMap.delete(key);
    }

    const points = Array.from(dataMap.values()).sort(
      (a, b) =>
        parseISO(a.timestamp).getTime() - parseISO(b.timestamp).getTime()
    );

    // The venues' implied margins are a snapshot, not a series: one reading,
    // on the last point only (#4887 — it used to be painted onto every point
    // as a flat line across the game). Which sources is `impliedSpreadSources`
    // (#6142: none on a finished game; #7660: none the producer distrusts).
    stampImpliedSpreadSnapshot(points, pmSpreadData?.implied_spreads, impliedSpreadSources);

    // ── #7211: THE SCORE DOES NOT STOP BEING TRUE WHEN IT STOPS CHANGING ──
    //
    // `score_history` is a CHANGE LOG, and that is the right shape for it: a
    // 0-1 game is two points, the second stamped at the goal. The line is
    // `stepAfter`, so those two draw flat-0-then-step correctly. What they
    // cannot draw is the stretch from the goal to the right edge, because the
    // series simply has no point there — and the comment a hundred lines up
    // says so outright ("this chart has no forward-fill").
    //
    // Measured on production 2026-09-19 12:26Z, Tottenham 0-1 Aston Villa,
    // live at halftime: the orange actual line was painted over plot columns
    // 224-2222 while the green projection beside it ran to 2459 — the line
    // describing the score vanished for the last 237 columns (10.6% of the
    // chart, six minutes) at exactly the moment the only goal of the match was
    // scored. On a FINISHED game the hole is every minute between the last
    // goal and the whistle, which is most of the panel.
    //
    // Carrying the last reading forward states a fact; it does not invent one.
    // FORWARD ONLY, never backward: a minute before the first reading has no
    // score to state, and back-filling would paint 0-0 across a pre-game
    // domain this chart knows nothing about. That asymmetry is the whole rule.
    //
    // This runs AFTER the shared-domain prune and before the ink span below,
    // deliberately: the carried minutes are real drawn ink, so `scoreSpan` must
    // count them or the heading chip goes back to being bounded by a point that
    // is no longer the last one drawn — CERT-1995's finding, one level on.
    //
    // Tennis is untouched: `actualDiff` is written there and deliberately never
    // drawn (SETS against a projection quoted in GAMES), and both the `<Line>`
    // and `drawnScoreKeys` gate on `hasActualScoreData`, so filling more of a
    // series nobody renders changes nothing on that sport.
    // How far short of the right edge the actual line STOPPED before the carry
    // — measured here, while the readings are still distinguishable from the
    // minutes about to be filled. This is the defect's own size: 6 on the
    // specimen (goal at 12:20:30Z, edge at 12:26Z), 0 on a chart whose last
    // reading is its last minute.
    //
    // It has to be the TAIL and not the total carry. The total is dominated by
    // the minutes BETWEEN readings that `fillMinuteGaps` seeds — 55 of 57
    // categories on both of the guard's fixtures — so it reads the same number
    // whether the line reaches the edge or not, and a guard built on it cannot
    // tell the ship from the defect. The battery is what said so.
    let lastReading = -1;
    let actualReadings = 0;
    for (let i = 0; i < points.length; i += 1) {
      if (typeof points[i].actualDiff === "number") {
        lastReading = i;
        actualReadings += 1;
      }
    }
    const actualTailCarried =
      lastReading < 0 ? 0 : points.length - 1 - lastReading;

    carryForward(points, "actualDiff");

    // Whether the actual line now reaches the last category. Post-carry this is
    // always true, so it is USELESS against a hardcoded answer — that is what
    // `actualTailCarried` above is for. It earns its place the other way round:
    // the tail number is measured BEFORE the carry, so deleting the carry
    // entirely leaves it reading 6 and every assertion on it still green. This
    // is the only thing in the render that witnesses the mechanism actually
    // running. The two are a pair; neither is sufficient.
    const actualReachesEdge =
      lastReading < 0
        ? null
        : typeof points[points.length - 1]?.actualDiff === "number";

    // #8997: the category of the series' ONLY observed reading, or null when
    // it has none or several. Counted here, BEFORE the carry, because the carry
    // is what hid it: on the page the shared domain ends a minute or two after
    // the final, so a lone final is carried across those minutes and draws as
    // a 1px step at the edge (production 9/30, Dubai 78–77 Real Madrid,
    // 15292394: `score_history` one row, path `M378.96,118.75L380,118.75`). A
    // count taken after the carry read "line" there and the first cut of this
    // fix shipped inert. The dot marks the reading; the carry still draws.
    const loneReadingIndex = actualReadings === 1 ? lastReading : null;

    // ── WHERE THIS CHART ACTUALLY HAS INK (CERT-1989, corrected by CERT-1995) ──
    //
    // Computed HERE — last, after the shared-domain prune above — because a
    // point outside the domain is deleted and never drawn, so a span taken
    // earlier could be bounded by a category that does not exist by the time
    // anything renders. That was CERT-1995's second finding.
    //
    // And only over the series THIS RENDER ENABLES, which was its first and
    // sharper one. `actualDiff` is written for tennis and then deliberately not
    // drawn: `home_score` counts SETS while the projection is quoted in GAMES,
    // so ux/1034 B5 suppresses the line rather than plot a wrong-unit series.
    // Counting those values put a chip over blank visible space on exactly the
    // sport this whole queue is about. A value in the data is not a line on the
    // screen — the same mistake as bounding by timestamps, one level in.
    //
    // The remaining keys are safe against the synthesis above without needing to
    // run before it: `fillMinuteGaps` and the marker categories both insert
    // points whose score values stay null (this chart has no forward-fill), and
    // `pm_*_spread` — a snapshot on the last point only (#4887), and hidden
    // until the reader asks for it — is excluded by name. Bookmaker lines are always
    // rendered, so they always count.
    const drawnScoreKeys = [
      ...(hasProjectedScoreData ? ["projectedDiff"] : []),
      ...(hasActualScoreData ? ["actualDiff"] : []),
      ...allBookmakers.map((b) => `${b}_diff`),
    ];
    let scoreFrom: number | null = null;
    let scoreTo: number | null = null;
    for (const pt of points) {
      if (!drawnScoreKeys.some((k) => typeof pt[k] === "number")) continue;
      const t = parseISO(pt.timestamp).getTime();
      if (scoreFrom === null || t < scoreFrom) scoreFrom = t;
      if (scoreTo === null || t > scoreTo) scoreTo = t;
    }
    const scoreSpan =
      scoreFrom === null ? null : { from: scoreFrom, to: scoreTo as number };

    return { points, scoreSpan, actualTailCarried, actualReachesEdge, loneReadingIndex };
  }, [filteredHistory, filteredBookmakerHistory, filteredScoreHistory, filteredEspnHistory, chartStartTime, chartEndTime, pmSpreadData, impliedSpreadSources, periodBoundaries, hasProjectedScoreData, hasActualScoreData, labelFormat]);

  const chartData = chartBuild.points;
  /** Where this chart's score lines actually start and end — see the build. */
  const scoreSpan = chartBuild.scoreSpan;

  /**
   * How many minutes of the actual score line are CARRIED from an earlier
   * reading rather than observed at that minute (#7211).
   *
   * This defect was found by measuring painted pixels — orange stopped at plot
   * column 2222 against a projection running to 2459 — because nothing said how
   * far the score series reached. That is the wrong instrument for a thing the
   * component already knows, so it says it here, for the same reason as the
   * attributes below: recharts draws no `<Line>` inside `ResponsiveContainer`
   * without a viewport, so neither a guard nor the capture rig can measure the
   * series from a server render.
   *
   * Deliberately the size of the TAIL the carry covers, and neither of the two
   * neighbouring numbers that look like it. "Does the line reach the edge" is 0
   * on every chart once this ships, and the TOTAL carry is 55 of 57 categories
   * on both guard fixtures because `fillMinuteGaps` seeds every minute — both
   * are constants, and a constant cannot witness its own mechanism. A mutant
   * hardcoding one of them passed the whole band. This number moves with the
   * data (6 on the specimen, 0 when the last reading is the last minute), so
   * two pinned values leave a hardcoded answer nowhere to stand.
   */
  const actualTailCarried = chartBuild.actualTailCarried;
  const actualReachesEdge = chartBuild.actualReachesEdge;
  /** #8997: one captured score (typically only the final) is marked with a
   *  dot at the minute it was observed; two or more readings draw the step
   *  line alone. The journey we did not capture is not invented. Mirrors
   *  native #9005. */
  const loneReadingIndex = hasActualScoreData ? chartBuild.loneReadingIndex : null;

  // Filter period boundaries, deduplicate close markers, alternate label positions
  const filteredPeriodBoundaries = useMemo(() => {
    if (!periodBoundaries || periodBoundaries.length === 0 || chartData.length === 0) return [];

    // A MARKER NEEDS A SCORE LINE UNDER IT, NOT A CATEGORY (CERT-1989).
    // `scoreSpan` is the extent of the drawn score series, measured before this
    // component inserted the marker timestamps themselves. No score line means
    // no marker: a chip cannot mark a period on a chart with nothing plotted.
    if (!scoreSpan) return [];
    const chartStart = scoreSpan.from;
    const chartEnd = scoreSpan.to;

    // Label spacing is a PIXEL problem, so it is measured on the x-axis — the
    // full category extent — and not on the drawn subset above.
    const chartDuration =
      parseISO(chartData[chartData.length - 1].timestamp).getTime() -
      parseISO(chartData[0].timestamp).getTime();
    const filtered = periodBoundaries
      .filter((b) => {
        const t = parseISO(b.timestamp).getTime();
        return t >= chartStart && t <= chartEnd;
      })
      .sort((a, b) => parseISO(a.timestamp).getTime() - parseISO(b.timestamp).getTime());

    // #7876, first of two passes: drop markers that name one moment twice
    // ("end of the 2nd" then "Top 3rd"). Span-independent, because whether two
    // markers mean the same thing is a fact about the game, not the chart.
    const distinct = collapseDuplicateTransitions(filtered);

    // UX-P022's spacing rule and #6882's stagger, now one pass and shared with
    // the win-probability chart above rather than copied. This chart used to run
    // `max(duration * 5%, 3 minutes)` — the hybrid pixel/time form UX-P022
    // removed — and the 12-label modulo cap below it, which decimated by INDEX
    // and so dropped markers without reference to whether they were actually
    // close together.
    //
    // It is shared because it is the same pixel problem on the same page at the
    // same width: this chart measured 5.5px of clear space between `HT` and `Q3`
    // where the one above measured 3.4px. A private copy is how `TB2`/`T5T6`
    // happened; there is exactly one implementation and both charts call it.
    const rowed = placePeriodLabels(
      distinct,
      chartDuration,
      // The axis the labels are actually painted on. Spacing measured in time
      // instead of categories smeared `T8`/`T9` by 8px at 390px (#7876).
      chartData.map((d) => d.timestamp),
    );

    // #7371's flip, shared with the win-probability chart for the second time in
    // this pipeline (place, anchor): a marker on the LAST CATEGORY
    // has nowhere to grow a left-anchored label but out of the svg, which is how
    // a live `T10` reached the page as a bare `T` on the chart above. This chart
    // uses the same anchor at the same width, so it clips the same way; the rule
    // lives once and both call it. The right rule is the last category, not
    // `scoreSpan` — a categorical axis places a marker by index.
    const anchored = anchorPeriodLabels(
      rowed,
      chartDuration,
      parseISO(chartData[chartData.length - 1].timestamp).getTime(),
    );

    return anchored.map((b) => ({
      ...b,
      time: format(parseISO(b.timestamp), labelFormat),
    }));
  }, [periodBoundaries, chartData, scoreSpan, labelFormat]);

  // Early returns — show chart if we have ANY data (projected or actual scores)
  if ((!history || history.length === 0) && !hasActualScoreData) return null;
  if (!hasProjectedScoreData && !hasActualScoreData) {
    return (
      <div className="text-center py-4 text-sm text-text-muted">
        Score data is not available for this event.
      </div>
    );
  }
  if (chartData.length === 0) return null;

  // Calculate Y-axis domain symmetrically around 0
  const allDiffValues = chartData
    .flatMap((d) => {
      const values: number[] = [];
      if (d.projectedDiff !== null) values.push(d.projectedDiff);
      if (d.actualDiff !== null) values.push(d.actualDiff);
      return values;
    })
    .filter((v): v is number => v !== null);

  const maxAbs =
    allDiffValues.length > 0
      ? Math.max(...allDiffValues.map(Math.abs)) + 1
      : 5;
  // Make symmetric around 0, rounding up to nearest 2 for a tighter fit
  const domainMax = Math.max(2, Math.ceil(maxAbs / 2) * 2);

  /**
   * #7940 — which end of the plot the period-label strip is painted at. Twin of
   * `OddsChart`'s; the decision itself lives in `choosePeriodStripBand` so the
   * two strips cannot drift apart.
   *
   * Every key this chart actually draws, not just the two the domain is sized
   * on: the collision is with whichever line is nearest the frame, and a
   * bookmaker's spread line can be the topmost one. A plain `const` rather than
   * a `useMemo` because this sits below the `chartData.length === 0` early
   * return, where a hook would be conditional.
   *
   * 🪤 This chart is TWO-SIDED — its domain straddles 0 — which is the case
   * #7940 flagged as "the bottom band need not be free". It is asked, not
   * assumed: a game whose differential runs negative keeps its strip at the top,
   * because that is where the air is.
   */
  const stripSeriesKeys = [
    "projectedDiff",
    "actualDiff",
    "pm_kalshi_spread",
    "pm_polymarket_spread",
    ...bookmakers.map((b) => `${b}_diff`),
  ];
  const periodStripBand = choosePeriodStripBand(
    chartData.map((d) =>
      stripSeriesKeys.map((k) => (d as Record<string, unknown>)[k] as number | null | undefined),
    ),
    [Math.min(0, -domainMax), Math.max(0, domainMax)],
    {
      // Twin of OddsChart's window — the labels' own x span, off the same rowed
      // list the `<ReferenceLine>`s below are drawn from.
      categoryTimestamps: chartData.map((d) => (d as Record<string, unknown>).timestamp as string),
      boundaries: filteredPeriodBoundaries,
    },
  );

  // #3240: `homeShort`/`awayShort` are derived above the unit note, which also
  // names the two sides. One definition, so the axis and the sentence under it
  // cannot end up calling the same player two different things.

  // Custom tooltip
  const CustomTooltip = ({
    active,
    payload,
    label,
  }: {
    active?: boolean;
    payload?: Array<{
      value: number;
      name: string;
      color: string;
      dataKey: string;
    }>;
    label?: string;
  }) => {
    if (active && payload && payload.length) {
      const projectedEntry = payload.find(
        (e) => e.dataKey === "projectedDiff" && e.value !== null
      );
      const actualEntry = payload.find(
        (e) => e.dataKey === "actualDiff" && e.value !== null
      );
      const bookmakerEntries = payload.filter(
        (e) =>
          e.dataKey !== "projectedDiff" &&
          e.dataKey !== "actualDiff" &&
          e.value !== null
      );

      const at = chartData.find((d) => d.time === label)?.timestamp;
      const clockLabel = label && at ? withReaderZone(label, parseISO(at)) : label;

      const formatDiff = (val: number) => {
        if (val === 0) return "Even";
        const leader = val > 0 ? homeShort : awayShort;
        return `${leader} +${Math.abs(val).toFixed(1)}`;
      };

      return (
        <div className="bg-surface-card p-3 rounded-lg shadow-lg border border-white/10 max-w-xs">
          <p className="text-xs text-text-muted mb-2">{clockLabel}</p>
          {projectedEntry && (
            <p className="text-sm font-semibold text-emerald-600">
              Projected: {formatDiff(projectedEntry.value)}
            </p>
          )}
          {actualEntry && (
            <p className="text-sm font-semibold text-orange-600">
              Actual: {formatDiff(actualEntry.value)}
            </p>
          )}
          {payload?.find(e => e.dataKey === "pm_kalshi_spread" && e.value !== null) && (
            <p className="text-sm font-semibold" style={{ color: "#7c3aed" }}>
              Kalshi: {formatDiff(payload!.find(e => e.dataKey === "pm_kalshi_spread")!.value)}
            </p>
          )}
          {payload?.find(e => e.dataKey === "pm_polymarket_spread" && e.value !== null) && (
            <p className="text-sm font-semibold" style={{ color: "#db2777" }}>
              Polymarket: {formatDiff(payload!.find(e => e.dataKey === "pm_polymarket_spread")!.value)}
            </p>
          )}
          {bookmakerEntries.length > 0 && (
            <div className="mt-2 pt-2 border-t border-white/10">
              <p className="text-xs text-text-muted mb-1">By sportsbook:</p>
              {bookmakerEntries.map((entry) => {
                const bookmaker = entry.dataKey.replace("_diff", "");
                return (
                  <p key={bookmaker} className="text-xs text-text-muted">
                    {bookmaker}: {formatDiff(entry.value)}
                  </p>
                );
              })}
            </div>
          )}
        </div>
      );
    }
    return null;
  };

  const resolvedTeamColors = resolveMatchupTeamColors({
    homePrimary: homeTeamColor,
    awayPrimary: awayTeamColor,
    awaySecondary: awayTeamSecondaryColor,
  });
  const effectiveHomeTeamColor = resolvedTeamColors.home ?? homeTeamColor;
  const effectiveAwayTeamColor = resolvedTeamColors.away ?? awayTeamColor;

  return (
    <div
      className={fillContainer ? "flex flex-col h-full gap-1" : "space-y-3"}
      /* ux/1034 B5: WHICH SERIES THIS CHART WILL DRAW, on the wrapper.
         recharts renders nothing inside `ResponsiveContainer` without a
         viewport, so a server render — which is all a guard or the capture rig
         can see — cannot observe a `<Line>` or a legend entry. Without this the
         suppression would be untestable except through the sentence beside it,
         and a sentence is not the claim: the claim is that no set count is
         plotted on a games axis. It is also true in a browser, which is where
         somebody debugging this will look first. */
      data-actual-series={hasActualScoreData ? "true" : "false"}
      /* #7211: how many minutes at the END of the chart are carried from the
         last reading rather than observed. The score does not stop being true
         when it stops changing; before this shipped, those minutes had no line
         at all. Absent when no actual series is drawn. */
      data-actual-tail-carried={
        hasActualScoreData ? String(actualTailCarried) : undefined
      }
      /* #7211, the other half: the tail number above is measured BEFORE the
         carry, so it cannot notice the carry being deleted. This can. */
      data-actual-reaches-edge={
        hasActualScoreData && actualReachesEdge !== null
          ? String(actualReachesEdge)
          : undefined
      }
      /* #8997: how the actual series is drawn — "dot" for a lone captured
         score, "line" for two or more. Absent when no actual series is drawn. */
      data-actual-drawn-as={
        hasActualScoreData ? (loneReadingIndex !== null ? "dot" : "line") : undefined
      }
      data-projected-series={hasProjectedScoreData ? "true" : "false"}
      /* #6142, and the same reason verbatim: the implied-spread snapshot is a
         `<Line>` inside `ResponsiveContainer`, so its absence on a finished
         game is invisible to a server render. This is the list the legend and
         the lines are both built from, so it cannot report a suppression the
         chart did not perform. */
      data-implied-spread-series={impliedSpreadSources.join(",") || "none"}
      /* #4887: of those, which are on the plot NOW. The attribute above is
         the set the "+ N sources" press can reveal; this is what is drawn,
         and it reads "none" until the reader asks. */
      data-implied-spread-drawn={shownImpliedSpreadSources.join(",") || "none"}
      /* How many period chips this chart will draw, for the same reason as the
         two attributes above and as OddsChart's (CERT-1989): recharts renders
         no `<ReferenceLine>` inside `ResponsiveContainer` without a viewport,
         so a guard hunting the label in server markup passes on both arms. */
      data-period-boundaries={filteredPeriodBoundaries.length}
      /* #6882: which row each surviving label lands on, in x order —
         "0,0,1,0" is the NFL shape. recharts draws no <ReferenceLine> in a
         server render (no viewport), so the stagger is unobservable in the
         markup; this is the same channel CERT-1984 opened for the count. */
      data-period-label-rows={filteredPeriodBoundaries.map((b) => (b as { labelRow?: number }).labelRow ?? 0).join(",")}
      /* #7940: WHICH END the strip is anchored to — "top" or "bottom". Twin of
         OddsChart's channel; the two charts decide independently off their own
         series, so reading only one would miss the case the issue measured,
         where a game collides on the win-prob chart and not on this one. */
      data-period-strip-band={periodStripBand}
      /* #7876: WHICH labels survive, in x order — "Q2,HT,Q3,Q4,OT". The count
         and the rows above cannot answer the question that issue was filed
         about: a chart that drew `Q2 Q3 Q4 OT` reported four boundaries on two
         rows and looked healthy, and the only way to see that the missing one
         was HALFTIME is to read the names. */
      data-period-labels={filteredPeriodBoundaries.map((b) => b.label).join(",")}
      /* #7901: WHEN each surviving label is drawn, in x order, as epoch ms —
         the same channel as OddsChart's, opened for the same reason and kept in
         step with it deliberately. Both charts consume ONE `periodBoundaries`
         prop (`page.tsx` derives it once), so a misplaced first marker appears
         on both; a channel on only one of them would make half the defect
         invisible, which is the trap #6658/latency-467 recorded for the spacing
         rule. Measured on 15316297: both charts drew `T1` at commence. */
      data-period-times={filteredPeriodBoundaries.map((b) => parseISO(b.timestamp).getTime()).join(",")}
    >
      {/* Time range selector */}
      <div className="flex flex-wrap items-center gap-1 shrink-0">
        {TIME_RANGE_OPTIONS.map((option) => (
          <button
            key={option.value}
            onClick={() => { handleTimeRangeChange(option.value); setHasUserOverridden(true); }}
            className={`font-medium rounded-full transition-colors ${
              fillContainer
                ? `px-[0.4vw] py-[0.1vh] text-[0.9vh] ${
                    timeRange === option.value
                      ? "bg-surface-card/10 text-white/40"
                      : "text-white/15 hover:text-white/25"
                  }`
                : `px-3 py-1.5 text-xs ${
                    timeRange === option.value
                      ? "bg-text-primary text-surface-deep"
                      : "bg-surface-elevated text-text-secondary hover:bg-surface-border"
                  }`
            }`}
          >
            {option.label}
          </button>
        ))}
      </div>

      {/* ux/1034 B5: WHY THERE IS NO ACTUAL LINE. A widget that quietly drops
          half of itself reads as a widget that failed to load, and the reader
          has no way to tell that from "we are refusing to draw a set count on a
          games axis". Suppressed in `fillContainer` (the fullscreen modal),
          which has no room for a sentence and no chrome to hang it on. */}
      {unitMismatchNote && !fillContainer && (
        <p
          className="shrink-0 text-[11.5px] leading-snug text-text-muted"
          data-testid="score-diff-unit-note"
        >
          {unitMismatchNote}
        </p>
      )}

      {/* Chart with vertical team labels */}
      <div className={`flex ${fillContainer ? "flex-1 min-h-0" : "h-48"}`}>
        {/* Vertical team labels on left side — matches OddsChart layout */}
        <div ref={axisGutterRef} className="flex flex-col items-center justify-between py-3 shrink-0" style={{ width: 28 }}>
          <div
            className="flex items-center gap-1"
            style={axisPoleStyle(axisPoleCaps.home)}
            data-testid="score-diff-axis-pole"
            data-pole="home"
            data-capped={axisPoleCaps.home !== null ? "true" : undefined}
            title={axisPoleCaps.home !== null || axisShowsCodes ? homeShort : undefined}
          >
            {homeTeamLogo && (
              <img src={homeTeamLogo} alt="" width={12} height={12} className="object-contain shrink-0" style={{ transform: "rotate(90deg)" }} />
            )}
            <span
              data-axis-label
              className="text-[11px] font-bold uppercase tracking-wider"
              style={{
                color:
                  teamTextColor(
                    resolveMatchupTeamColors({
                      homePrimary: homeTeamColor,
                      awayPrimary: awayTeamColor,
                      awaySecondary: awayTeamSecondaryColor,
                    }).home ?? homeTeamColor
                  ) || "#16a34a",
                ...axisLabelStyle(axisPoleCaps.home),
              }}
            >
              {axisPoleLabels.home}
            </span>
          </div>
          <div
            className="flex items-center gap-1"
            style={axisPoleStyle(axisPoleCaps.away)}
            data-testid="score-diff-axis-pole"
            data-pole="away"
            data-capped={axisPoleCaps.away !== null ? "true" : undefined}
            title={axisPoleCaps.away !== null || axisShowsCodes ? awayShort : undefined}
          >
            {awayTeamLogo && (
              <img src={awayTeamLogo} alt="" width={12} height={12} className="object-contain shrink-0" style={{ transform: "rotate(90deg)" }} />
            )}
            <span
              data-axis-label
              className="text-[11px] font-bold uppercase tracking-wider"
              style={{
                color:
                  teamTextColor(
                    resolveMatchupTeamColors({
                      homePrimary: homeTeamColor,
                      awayPrimary: awayTeamColor,
                      awaySecondary: awayTeamSecondaryColor,
                    }).away ?? awayTeamColor
                  ) || "#2563eb",
                ...axisLabelStyle(axisPoleCaps.away),
              }}
            >
              {axisPoleLabels.away}
            </span>
          </div>
        </div>

        {/* Chart area */}
        <div className="flex-1 min-w-0">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={chartData}
            margin={{ top: 5, right: 10, left: fillContainer ? 5 : 0, bottom: 5 }}
          >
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
              domain={[Math.min(0, -domainMax), Math.max(0, domainMax)]}
              // #7920 — symmetric, zero-inclusive, evenly spaced. The old
              // inline generator missed zero whenever 3 did not divide
              // `domainMax` and bolted it back on beside a neighbour 2.9px away.
              ticks={scoreDifferentialYTicks(domainMax)}
              // Draw every rung we hand over. Safe ONLY because the ladder above
              // is correct: its tightest gap is `domainMax / 3`, so there is no
              // near-duplicate pair left for the heuristic to save us from. With
              // the old ladder this line would have painted `0` and `+1` on top
              // of each other on 25 of 40 domain sizes.
              interval={0}
              width={44}
              tick={{ fontSize: 10, fill: "#9ca3af" }}
              tickLine={false}
              axisLine={{ stroke: "rgba(0,0,0,0.1)" }}
              tickFormatter={(value: number) => {
                if (value === 0) return "0";
                return value > 0 ? `+${value}` : `${value}`;
              }}
            />
            {/* The tie line, DELIBERATELY WITHOUT ITS OWN CAPTION (#7371, found
                by that issue's own guard while it was aimed at the period
                markers above).

                It carried `value: "0"` at `position: "right"`, which is #3525's
                shape exactly — the shape that shipped a stray `5` off the right
                edge of the win-probability chart. Measured here at 390px:
                `x=385 anchor=start` against a plot rule at 380 and an svg that
                ends at 390, so the glyph was drawn half outside the chart.
                It read as a single stray digit because "0" IS one glyph; the
                same label one character longer would have been the bare `F`
                again.

                Deleting rather than re-anchoring, for #3541's reason: the
                y-axis already prints `0` on this exact row (its tick formatter
                has a branch for it), so the caption was a second copy of a
                number the reader can already see, hanging off the edge. The
                rule itself is what carries the meaning and it stays. */}
            <ReferenceLine y={0} stroke="rgba(0,0,0,0.2)" strokeWidth={2} />
            <Tooltip content={<CustomTooltip />} />
            <Legend
              wrapperStyle={{ fontSize: "12px" }}
              iconType="circle"
              payload={[
                ...(hasProjectedScoreData
                  ? [
                      {
                        value: "Projected margin" as string,
                        type: "circle" as const,
                        color: "#10b981",
                      },
                    ]
                  : []),
                ...(hasActualScoreData
                  ? [
                      {
                        value: "Actual Score Diff" as string,
                        type: "circle" as const,
                        color: "#f97316",
                      },
                    ]
                  : []),
                ...(shownImpliedSpreadSources.includes("kalshi")
                  ? [{ value: "Kalshi Implied" as string, type: "circle" as const, color: "#7c3aed" }]
                  : []),
                ...(shownImpliedSpreadSources.includes("polymarket")
                  ? [{ value: "Polymarket Implied" as string, type: "circle" as const, color: "#db2777" }]
                  : []),
              ]}
            />

            {/* Individual bookmaker spread lines (subtle gray) */}
            {bookmakers.map((bookmaker) => (
              <Line
                key={`${bookmaker}_diff`}
                type="linear"
                dataKey={`${bookmaker}_diff`}
                stroke="rgba(0,0,0,0.12)"
                strokeWidth={1}
                dot={false}
                activeDot={false}
                connectNulls
                legendType="none"
              />
            ))}

            {/* Projected score differential (spread) */}
            {hasProjectedScoreData && (
              <Line
                type="linear"
                dataKey="projectedDiff"
                name="Projected margin"
                stroke="#10b981"
                strokeWidth={2.5}
                dot={false}
                activeDot={{ r: 5 }}
                connectNulls
              />
            )}

            {/* Actual score difference */}
            {hasActualScoreData && (
              <Line
                type="stepAfter"
                dataKey="actualDiff"
                name="Actual Score Diff"
                stroke="#f97316"
                strokeWidth={3}
                dot={
                  loneReadingIndex !== null
                    ? (props: { cx?: number; cy?: number; index?: number }) =>
                        props.index === loneReadingIndex &&
                        typeof props.cx === "number" &&
                        typeof props.cy === "number" ? (
                          <circle
                            key="lone-reading"
                            className="recharts-dot recharts-line-dot"
                            cx={props.cx}
                            cy={props.cy}
                            r={4}
                            fill="#f97316"
                            stroke="#f97316"
                          />
                        ) : (
                          <g key={`no-dot-${props.index}`} />
                        )
                    : false
                }
                activeDot={{ r: 5 }}
                connectNulls
              />
            )}

            {/* Prediction market implied spreads (#6142: never on a finished
                game — see `impliedSpreadSources`). #4887: one current reading
                each, so ONE marker at the right edge — the data build stamps
                only the last point — and only once the reader asks. */}
            {shownImpliedSpreadSources.includes("kalshi") && (
              <Line
                type="linear"
                dataKey="pm_kalshi_spread"
                name="Kalshi Implied"
                stroke="#7c3aed"
                strokeWidth={2}
                dot={{ r: 4, fill: "#7c3aed", stroke: "#7c3aed" }}
                activeDot={{ r: 5, fill: "#7c3aed" }}
              />
            )}
            {shownImpliedSpreadSources.includes("polymarket") && (
              <Line
                type="linear"
                dataKey="pm_polymarket_spread"
                name="Polymarket Implied"
                stroke="#db2777"
                strokeWidth={2}
                dot={{ r: 4, fill: "#db2777", stroke: "#db2777" }}
                activeDot={{ r: 5, fill: "#db2777" }}
              />
            )}

            {/* Period boundary markers — LAST CHILD ON PURPOSE (#6964).
                See the identical block in OddsChart for the full finding. In
                short: SVG has no z-index, recharts' `renderByOrder` emits
                children in JSX order, and `isFront` — which this block used to
                pass — is a dead prop in recharts 2.15.4, declared and typed and
                defaulted but never read anywhere in the library. So these
                markers painted UNDER every series, and the `Actual Score Diff`
                step line erased the `Q` of `Q3` on Bills–Lions. Their position
                in this list IS the fix; there is no prop that does it. */}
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
                  // #6882 — see the twin in OddsChart. Row 0 passes 0.
                  // #7940 — and the band follows the series, so the `Actual
                  // Score Diff` step line no longer rules through the glyphs.
                  ...periodLabelPlacement(b as { labelPosition?: string; labelRow?: number }, periodStripBand),
                  style: {
                    fontSize: 10,
                    fill: isEstimatedBoundary(b) ? "rgba(0,0,0,0.45)" : "rgba(0,0,0,0.5)",
                    fontWeight: isEstimatedBoundary(b) ? 500 : 600,
                  },
                }}
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
        </div>
      </div>

      {/* #4887: the press that reveals the venues' current implied margins.
          Same control, same words as the win-probability chart's legend. */}
      {impliedSpreadSources.length > 0 && (
        <div className="flex justify-center shrink-0">
          <button
            type="button"
            onClick={() => setImpliedSourcesShown((v) => !v)}
            className="flex items-center gap-1 text-xs text-text-muted hover:text-text-secondary transition-colors"
            aria-expanded={impliedSourcesShown}
          >
            {impliedSourcesShown
              ? "Hide sources"
              : `+ ${impliedSpreadSources.length} source${impliedSpreadSources.length !== 1 ? "s" : ""}`}
            <svg
              width="9"
              height="9"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={3}
              className={`shrink-0${impliedSourcesShown ? " rotate-180" : ""}`}
            >
              <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
            </svg>
          </button>
        </div>
      )}

      {bookmakers.length > 0 && (
        <p className="text-xs text-text-muted text-center shrink-0">
          {/* #2442, CERT-642's first finding: this was the THIRD spelling of
              one supplier on the same screen and my sweep never reached it,
              because the guard rendered `MarketMapSection` and `OddsChart` and
              never this component. Through the registry like the other two. */}
          {/* #3635. "show each" + the registry's label read "Gray lines show
              each sportsbooks" on every screen it ever drew. The registry is a
              LEGEND vocabulary, so `betting` is the PLURAL "Sportsbooks" and has
              to stay that way; the determiner was what was wrong. The sentence
              is rebuilt so the plural is the thing being counted rather than the
              thing being determined — and it deliberately avoids the literal
              `individual sportsbooks`, which is the pre-registry hardcode
              CERT-642 removed and `eventPriceFormats` still bans by name. */}
          Each gray line is one of the {sourceLabel("betting").toLowerCase()}
        </p>
      )}
    </div>
  );
}
