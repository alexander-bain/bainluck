"use client";

import { useState, useMemo, useCallback, useEffect } from "react";
import useSWR from "swr";
import { FuturesChart } from "@/components/FuturesChart";
import { EvolutionLeaderboard } from "@/components/EvolutionLeaderboard";
import { fetchFuturesHistory, fetchMultiMarketHistory, fetchFuturesMarket } from "@/lib/api";
import {
  fetchGolfTournamentHistoryWithFallback,
  UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
} from "@/lib/golfTournamentTimeline";
import { fieldIsOneQuestion } from "@/lib/combinedLinePolicy";
import { historyRangeDataAttributes, historyRangeOption, servedPartialHistory } from "@/lib/historyRange";
import { PartialHistoryCaption } from "@/components/PartialHistoryCaption";
import type { FuturesOutcomeHistory } from "@/lib/types";
import { isSettlementPoint, splitSettlementPoints } from "@/lib/chartSettlementPoints";
import { outcomesByLatestProb } from "@/lib/eventConceptDisplay";
import {
  SERIES_COLORS,
  ELIMINATED_SERIES_COLOR as ELIMINATED_COLOR,
  assignSeriesColors,
} from "@/lib/seriesColors";

type TimeRange = "full" | "tournament" | "7d" | "24h" | "today";

/** Canonical series palette from the shared registry (L2-157), shared with
 *  EvolutionLeaderboard so a chart line and its sidebar dot always match. L2-149:
 *  computed once here and handed to both FuturesChart (via outcomeColors) and the
 *  leaderboard. */
const EVOLUTION_COLORS = SERIES_COLORS;

/** Client-side time-range cutoff (epoch ms), mirroring the old EvolutionChart
 *  buildChartData cutoffs. 0 = no cutoff (full history). */
function timeRangeCutoff(timeRange: TimeRange, tournamentStart?: string | null): number {
  const now = Date.now();
  if (timeRange === "7d") return now - 7 * 86_400_000;
  if (timeRange === "24h") return now - 86_400_000;
  if (timeRange === "today") {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    return d.getTime();
  }
  if (timeRange === "tournament" && tournamentStart) {
    // #957: clamp to the tournament start so a pre-start buffer day never leaks in.
    const t = new Date(tournamentStart).getTime();
    return Number.isNaN(t) ? 0 : t;
  }
  return 0;
}

/** Drop history points older than the range cutoff, keeping every outcome row so
 *  color/selection stays stable. Outcomes left with <2 points simply don't draw
 *  a line (FuturesChart handles that), matching the old windowed behavior.
 *  #10955 (360): a settlement point is a result, not a reading, and its timestamp
 *  is never a market time — so it is never windowed BY TIME. Whether it stays
 *  depends on whether the chart can mark it truthfully on this range (below). */
function windowByTimeRange(
  outcomes: FuturesOutcomeHistory[],
  timeRange: TimeRange,
  tournamentStart?: string | null,
): FuturesOutcomeHistory[] {
  const cutoff = timeRangeCutoff(timeRange, tournamentStart);
  if (!cutoff) return outcomes;
  return outcomes.map((o) => {
    const inRange = (p: FuturesOutcomeHistory["history"][number]) =>
      !isSettlementPoint(p) && new Date(p.timestamp).getTime() >= cutoff;
    const hasReading = (p: FuturesOutcomeHistory["history"][number]) =>
      !isSettlementPoint(p) && p.probability != null;
    // The result is kept only where FuturesChart can mark it truthfully: on a
    // reading this range still draws, or — for a leg with no reading anywhere —
    // at the edge it reserves for exactly that. A leg whose readings all predate
    // the range draws nothing here, and its mark must not claim it had none.
    const keepResult =
      o.history.some((p) => inRange(p) && p.probability != null) || !o.history.some(hasReading);
    return {
      ...o,
      history: o.history.filter((p) => (isSettlementPoint(p) ? keepResult : inRange(p))),
    };
  });
}

export interface PositionOption {
  key: string;   // "win", "top_5", "top_10", "top_20"
  label: string;  // "Win", "Top 5", "Top 10", "Top 20"
  marketId: number;
  /** All market IDs for this stage (cross-source aggregation) */
  marketIds?: number[];
}

interface EvolutionViewProps {
  marketId: number;
  /** Use canonical current prices for defaults/labels; historical points remain intact. */
  requireCurrentPrices?: boolean;
  marketName?: string;
  defaultTopN?: number;
  hours?: number;
  className?: string;
  positionOptions?: PositionOption[];
  /** Label for sidebar — "Teams", "Players", etc. Defaults to "Players" */
  entityLabel?: string;
  /** Tournament start date (ISO) — enables "Tournament" range with day boundaries */
  tournamentStart?: string | null;
  /** Tournament end date (ISO) */
  tournamentEnd?: string | null;
  /** Golf tournament slug — uses blended `/probability-timeline` on Win stage (#13426). */
  golfTournamentSlug?: string | null;
  /** Settled golf tournaments preserve timelines older than 24h (#13963). */
  golfTournamentSettled?: boolean;
}

export function EvolutionView({
  marketId,
  marketName,
  defaultTopN = 8,
  requireCurrentPrices = false,
  hours = 168,
  className,
  positionOptions,
  entityLabel = "Players",
  tournamentStart,
  tournamentEnd,
  golfTournamentSlug,
  golfTournamentSettled = false,
}: EvolutionViewProps) {
  // Tournament mode: enabled once the event has started, useful during the
  // event when the 7-day view becomes cluttered. Replaces "7d" in the picker.
  const hasTournament = !!tournamentStart;
  const tournamentStarted = useMemo(() => {
    if (!tournamentStart) return false;
    try { return new Date(tournamentStart).getTime() <= Date.now(); }
    catch { return false; }
  }, [tournamentStart]);

  const [highlightedOutcomeId, setHighlightedOutcomeId] = useState<number | null>(null);
  const [selectedOutcomeIds, setSelectedOutcomeIds] = useState<Set<number> | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showCombinedProbability, setShowCombinedProbability] = useState(false);
  const [timeRange, setTimeRange] = useState<TimeRange>(
    tournamentStarted ? "tournament" : "7d"
  );

  // If tournamentStart arrives after initial render (async data), switch to tournament view
  useEffect(() => {
    if (tournamentStarted && timeRange === "7d") {
      setTimeRange("tournament");
    }
  }, [tournamentStarted]); // eslint-disable-line react-hooks/exhaustive-deps
  const [selectedPosition, setSelectedPosition] = useState<string>(
    positionOptions?.[positionOptions.length - 1]?.key || "win"
  );

  // Determine active market ID from position selection
  const activeMarketId = useMemo(() => {
    if (positionOptions) {
      const pos = positionOptions.find((p) => p.key === selectedPosition);
      if (pos) return pos.marketId;
    }
    return marketId;
  }, [positionOptions, selectedPosition, marketId]);

  // All source market IDs for the active position (cross-source aggregation).
  // Falls back to the single active market ID when a position has no explicit
  // marketIds array. Always non-empty so downstream .length / .join are safe.
  const activeMarketIds = useMemo(() => {
    if (positionOptions) {
      const pos = positionOptions.find((p) => p.key === selectedPosition);
      if (pos?.marketIds && pos.marketIds.length > 0) return pos.marketIds;
    }
    return [activeMarketId];
  }, [positionOptions, selectedPosition, activeMarketId]);

  // Reset selected outcomes when position changes
  useEffect(() => {
    setSelectedOutcomeIds(null);
  }, [activeMarketId]);

  // ESC to exit fullscreen
  useEffect(() => {
    if (!isFullscreen) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsFullscreen(false);
    };
    document.addEventListener("keydown", handler);
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", handler);
      document.body.style.overflow = "";
    };
  }, [isFullscreen]);

  // Map time range to fetch hours:
  // "full" = full season (~6 months), "tournament" covers the event window plus a
  // small lead-in, all shorter ranges share a 1-week fetch that's filtered
  // client-side via EvolutionChart's timeRange prop.
  const tournamentFetchHours = useMemo(() => {
    if (!tournamentStart) return 168;
    try {
      const startMs = new Date(tournamentStart).getTime();
      const leadInMs = 24 * 60 * 60 * 1000; // 1 day lead-in before start
      const elapsedHrs = Math.max(0, (Date.now() - startMs + leadInMs) / 3_600_000);
      // Cap at ~2 weeks so we don't pull excessive data for long stale events
      return Math.min(336, Math.max(168, Math.ceil(elapsedHrs)));
    } catch {
      return 168;
    }
  }, [tournamentStart]);

  // #683 (Root ruling B): "full" also sends `range=full`, so the server reads
  // every archive interval the question has, however old. Our own live captures
  // stay inside the 4320h window (the server never widens those under full);
  // that is the same reach Full had before, so nothing drawn today goes away.
  const fetchHours = timeRange === "full"
    ? 4320
    : timeRange === "tournament"
      ? tournamentFetchHours
      : Math.max(hours, 168);

  // Fetch history data. "tournament" gets its own cache key when it fetches a
  // different window than the shorter ranges.
  const fetchKey = timeRange === "full"
    ? "full"
    : timeRange === "tournament"
      ? `tournament-${tournamentFetchHours}`
      : "week";

  const fullRange = historyRangeOption(timeRange);

  const [blendedFailedSlug, setBlendedFailedSlug] = useState<string | null>(null);
  const [failedCacheKey, setFailedCacheKey] = useState<string | null>(null);

  const blendedStopped =
    !!golfTournamentSlug && blendedFailedSlug === golfTournamentSlug;
  const useGolfBlended =
    !!golfTournamentSlug &&
    !blendedStopped &&
    (!positionOptions || selectedPosition === "win");

  // Use multi-market aggregation when multiple source market IDs are available.
  // Cache key includes all IDs so switching positions invalidates correctly.
  const cacheKey = useGolfBlended
    ? `golf-tournament-evolution-${golfTournamentSlug}-${activeMarketIds.join(",")}-${fetchKey}`
    : activeMarketIds.length > 1
      ? `futures-evolution-multi-${activeMarketIds.join(",")}-${fetchKey}`
      : `futures-evolution-${activeMarketId}-${fetchKey}`;

  const { data: historyData, error, isLoading } = useSWR(
    cacheKey,
    () => {
      const fetchFallback = () =>
        activeMarketIds.length > 1
          ? fetchMultiMarketHistory(activeMarketIds, fetchHours, 50, fullRange)
          : fetchFuturesHistory(activeMarketId, fetchHours, undefined, 50, undefined, fullRange);
      if (useGolfBlended && golfTournamentSlug) {
        return fetchGolfTournamentHistoryWithFallback({
          slug: golfTournamentSlug,
          top: 20,
          hours: 168,
          range: "full",
          maxAgeMs: golfTournamentSettled ? undefined : UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
          onBlendedError: () => setBlendedFailedSlug(golfTournamentSlug),
          fallback: fetchFallback,
        });
      }
      return fetchFallback();
    },
    {
      refreshInterval: failedCacheKey === cacheKey ? 0 : 60_000,
      keepPreviousData: true,
      shouldRetryOnError: false,
      revalidateOnFocus: !useGolfBlended,
      revalidateOnReconnect: !useGolfBlended,
      onError: () => setFailedCacheKey(cacheKey),
    }
  );

  const checkCurrentPrices =
    requireCurrentPrices &&
    activeMarketIds.length === 1 &&
    !historyData?.blended_tournament_timeline;
  const { data: currentMarket, error: currentError, isLoading: currentLoading } = useSWR(
    checkCurrentPrices ? ["futures-market", activeMarketId] : null,
    () => fetchFuturesMarket(activeMarketId),
    { refreshInterval: 60_000, keepPreviousData: true, revalidateOnFocus: false },
  );
  // Current refusal says nothing about whether an earlier price was supported.
  // Annotate presentation only; never filter or rewrite the historical points.
  const data = useMemo(() => {
    if (!historyData || !checkCurrentPrices) return historyData;
    const current = currentMarket?.id === activeMarketId && !currentError
      ? new Map(currentMarket.outcomes.map((o) => [o.id, o.probability]))
      : new Map<number, number | null>();
    return {
      ...historyData,
      outcomes: historyData.outcomes.map((o) => ({
        ...o,
        current_price_available: current.has(o.outcome_id) && current.get(o.outcome_id) != null,
      })),
    };
  }, [historyData, checkCurrentPrices, currentMarket, currentError, activeMarketId]);
  const historyWithheld = servedPartialHistory(historyData);
  const emptyWithheld = historyWithheld && !!data && !error;

  // Derive day-boundary markers for the tournament range: start of each day
  // from tournament start through min(end, now). Uses UTC dates since the API
  // returns UTC timestamps (e.g., 2026-04-09T00:00:00+00:00).
  const tournamentDayBoundaries = useMemo(() => {
    if (!tournamentStart) return null;
    try {
      const start = new Date(tournamentStart);
      // Use UTC midnight to align with API dates
      start.setUTCHours(0, 0, 0, 0);
      const endMs = tournamentEnd
        ? Math.min(new Date(tournamentEnd).getTime() + 86_400_000, Date.now())
        : Date.now();
      const boundaries: { timestamp: string; label: string }[] = [];
      const dayMs = 86_400_000;
      let t = start.getTime();
      let dayIdx = 1;
      while (t <= endMs && dayIdx <= 5) {
        boundaries.push({
          timestamp: new Date(t).toISOString(),
          label: `R${dayIdx}`,
        });
        t += dayMs;
        dayIdx += 1;
      }
      return boundaries;
    } catch {
      return null;
    }
  }, [tournamentStart, tournamentEnd]);

  // Show tournament round markers on all time ranges when available
  const effectiveBoundaries = tournamentDayBoundaries
    ? tournamentDayBoundaries
    : data?.round_boundaries ?? null;

  // Auto-select top N outcomes on first load.
  // #10955 (360): ranked like every settled chart — an evidenced winner first,
  // then each leg by its last REAL reading. A settlement point is the result, not
  // a latest chance: the old raw last value let a loser's 0 and a winner's 1 rank
  // as prices. A winner is never left out because the current market no longer
  // quotes it; a leg graded lost is not thereby eliminated.
  const effectiveSelectedIds = useMemo(() => {
    if (selectedOutcomeIds !== null) return selectedOutcomeIds;
    if (!data?.outcomes) return new Set<number>();
    const { results } = splitSettlementPoints(data.outcomes);
    const sorted = outcomesByLatestProb(data.outcomes);
    const active = sorted.filter(
      (o) =>
        !o.eliminated &&
        (o.current_price_available !== false || results.get(o.outcome_id) === "won"),
    );
    const selected = active.slice(0, defaultTopN).map((o) => o.outcome_id);
    return new Set(selected);
  }, [data, selectedOutcomeIds, defaultTopN]);

  // L2-149: shared color map — rank the SELECTED outcomes (#10955: winner first,
  // then last real reading) and assign the evolution palette by that rank
  // (eliminated → grey). The same
  // map goes to FuturesChart (line colors) and EvolutionLeaderboard (dot colors),
  // so the two can never drift. Ranking uses the full (unwindowed) history so a
  // color stays put as the range switches.
  const outcomeColors = useMemo(() => {
    const m = new Map<number, string>();
    if (!data?.outcomes) return m;
    const sorted = outcomesByLatestProb(
      data.outcomes.filter((o) => effectiveSelectedIds.has(o.outcome_id)),
    );
    // #8095: a party line takes its party's colour, not its rank's.
    const colors = assignSeriesColors(sorted.map((o) => o.name), EVOLUTION_COLORS);
    sorted.forEach((o, i) => {
      m.set(o.outcome_id, o.eliminated ? ELIMINATED_COLOR : colors[i]);
    });
    return m;
  }, [data, effectiveSelectedIds]);

  // #8158: whether "Combined" is offered at all. Adding a board's outcomes up only
  // produces a probability when they are alternatives to ONE question; on a props
  // board of independent binaries it does not, and the chart's clamp turned that
  // meaningless total into a dead-flat, confident 100% line. Measured on production
  // 2026-09-22, `/sport/golf/pga` → "Golfers to compete in the Presidents Cup this
  // year": 20 near-certain independent binaries, served field 12.05, default five
  // rows summing 4.975, drawn as a flat 100%. The line is refused there, so the
  // control that asks for it is too — a checkbox that visibly does nothing is its
  // own defect.
  //
  // TWO CONDITIONS, AND THE FIRST IS THE ONE THAT IS EASY TO MISS.
  //
  // (1) SINGLE-MARKET PATH ONLY. `fieldIsOneQuestion` assumes its rows are one
  //     market's field. On the multi-market path `data.outcomes` is
  //     `/multi-history`'s cross-source UNION, where the same contender appears once
  //     per source — the NFL Stage default serves 44 rows for 32 teams ("Buffalo
  //     Bills" 0.118 AND "Buffalo" 0.115) and totals 1.502 on a question that is
  //     plainly exclusive. Judging there would strip the control off the NFL, NBA,
  //     MLB, NHL, NCAAF and MLS championship charts for a duplication defect that
  //     belongs to the payload, not to this line. The union keeps today's behaviour
  //     until `/multi-history` says which market a row came from.
  //
  // (2) Judged on `data.outcomes` — the SERVED field, before the time-range window
  //     and before the reader's selection. A card-level truth must not move because
  //     a reader narrowed the table, which is exactly what the old line did by
  //     summing whatever was on screen.
  // Read as: judge ONLY on the single-market path; on a union, decline to judge and
  // leave the control as it is today.
  const combinedLineOffered = useMemo(
    () => activeMarketIds.length > 1 || fieldIsOneQuestion(data?.outcomes ?? []),
    [activeMarketIds, data?.outcomes],
  );

  // L2-149: apply the range cutoff client-side (the old EvolutionChart did this
  // inside buildChartData). FuturesChart then plots the raw windowed points.
  const windowedOutcomes = useMemo(
    () => (data?.outcomes ? windowByTimeRange(data.outcomes, timeRange, tournamentStart) : []),
    [data, timeRange, tournamentStart],
  );

  // L2-149: round/day boundaries → FuturesChart's epoch-ms timeMarkers (R1..R5).
  // FuturesChart clips them to the visible window, so out-of-range markers drop.
  const timeMarkers = useMemo(
    () =>
      effectiveBoundaries?.map((b) => ({
        time: new Date(b.timestamp).getTime(),
        label: b.label,
      })),
    [effectiveBoundaries],
  );

  const handleToggleOutcome = useCallback(
    (outcomeId: number) => {
      setSelectedOutcomeIds((prev) => {
        const current = prev ?? new Set(effectiveSelectedIds);
        const next = new Set(current);
        next.delete(outcomeId);
        return next;
      });
    },
    [effectiveSelectedIds]
  );

  const handleAddOutcome = useCallback(
    (outcomeId: number) => {
      setSelectedOutcomeIds((prev) => {
        const current = prev ?? new Set(effectiveSelectedIds);
        const next = new Set(current);
        next.add(outcomeId);
        return next;
      });
    },
    [effectiveSelectedIds]
  );

  // Current position label for footer. #9371: only a chart with a position
  // picker has a position to name — without one, the old "Win" fallback was
  // appended to names that already say it ("… — Win Probability — Win").
  const activePositionLabel =
    positionOptions?.find((p) => p.key === selectedPosition)?.label ?? null;

  const cardClasses = isFullscreen
    ? "fixed inset-0 z-[9999] bg-surface-card flex flex-col"
    : "bg-surface-card border border-surface-border rounded-[10px] overflow-hidden";

  // Show the card shell immediately with a loading chart area inside,
  // so controls are visible and the layout doesn't jump.
  const chartContent = (isLoading || (checkCurrentPrices && currentLoading)) ? (
    <div className="flex-1 min-w-0 px-3 sm:px-4 pt-2 pb-1 flex items-center justify-center" style={{ minHeight: isFullscreen ? 600 : 300 }}>
      <div className="flex flex-col items-center gap-2 text-text-muted">
        <svg className="animate-spin h-5 w-5" viewBox="0 0 24 24" fill="none">
          <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
          <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
        <span className="text-xs">Loading odds history...</span>
      </div>
    </div>
  ) : (!data || error || data.outcomes.length === 0) ? (
    <div className={`flex-1 min-w-0 px-3 sm:px-4 pt-2 pb-1 flex ${emptyWithheld ? "flex-col gap-1.5 " : ""}items-center justify-center`} style={{ minHeight: 200 }}>
      <span className="text-sm text-text-muted">No history data available</span>
      {/* #683: a full read that served no lines but says it left older prices
          out — "no history" alone would deny the history the server holds. */}
      {emptyWithheld && <PartialHistoryCaption />}
    </div>
  ) : (
    <>
      <div
        className={`flex-1 min-w-0 px-3 sm:px-4 pt-2 pb-1 flex items-center ${isFullscreen ? "min-h-0" : ""}`}
        {...historyRangeDataAttributes(historyData)}
      >
        {/* L2-149: the field kernel is now FuturesChart (hand-rolled SVG, no
            smoothing, fixed 0–100 axis by default) — the recharts EvolutionChart
            engine is gone. Selection/hover/combined/round-markers are preserved;
            the shared outcomeColors map keeps lines and sidebar dots in lockstep.

            #4259 — `fieldCeiling`: this is THE field chart, and a full-field event
            cannot mathematically put a line above ~30% (a 60-golfer tournament's
            favourite is 8–15%). Measured on /categories/golf before this fix: the
            whole 8-player contender field occupied 9.57% of the plot height, leader
            at 12.22%, with the 25/50/75/100% gridlines labelling empty space — which
            is #2451's complaint word for word, on the one field chart that never got
            #2451's fix. The axis top now steps down the shared ladder; zero stays the
            floor and the labels state the top. See lib/chartCeiling.ts. */}
        <FuturesChart
          historyData={windowedOutcomes}
          selectedOutcomes={effectiveSelectedIds}
          outcomeColors={outcomeColors}
          highlightedOutcomeId={highlightedOutcomeId}
          onHoverOutcome={setHighlightedOutcomeId}
          timeMarkers={timeMarkers}
          showCombinedProbability={showCombinedProbability && combinedLineOffered}
          fieldCeiling
          showAxes
          showLegend={false}
          height={isFullscreen ? 600 : 300}
          className="w-full"
          historyWithheld={servedPartialHistory(historyData)}
        />
      </div>
      <div className="w-full sm:w-[180px] sm:flex-shrink-0 sm:border-l border-t sm:border-t-0 border-surface-border px-3 py-2 sm:overflow-y-auto">
        <EvolutionLeaderboard
          historyData={data.outcomes}
          selectedOutcomeIds={effectiveSelectedIds}
          onToggleOutcome={handleToggleOutcome}
          onAddOutcome={handleAddOutcome}
          highlightedOutcomeId={highlightedOutcomeId}
          onHoverOutcome={setHighlightedOutcomeId}
          leaderboard={data.leaderboard}
          entityLabel={entityLabel}
          outcomeColors={outcomeColors}
        />
      </div>
    </>
  );

  return (
    <div className={className}>
      <div className={cardClasses}>
        {/* ── Header: controls + expand ── */}
        <div className="px-3 sm:px-4 py-2.5 border-b border-surface-border flex items-center justify-between flex-wrap gap-2">
          <div className="flex items-center gap-3 flex-wrap">
            {/* Time Range control group */}
            <span className="text-[10px] font-semibold uppercase tracking-wider text-text-muted">
              Time Range
            </span>
            <div className="flex border border-surface-border rounded-md overflow-hidden">
              {(() => {
                // Tournament mode (#1138): once the event has started, lead with
                // "LIVE" (event-start -> now, the default) followed by 1D / 1W / ALL
                // zoom-in selectors. For completed tournaments, drop 1D (it'd show
                // nothing useful). Non-tournament charts keep Season / 7 Days / etc.
                const tournamentEnded = tournamentEnd
                  ? new Date(tournamentEnd).getTime() + 86_400_000 < Date.now()
                  : false;
                const inTournamentMode = hasTournament && tournamentStarted;
                const ranges: TimeRange[] = inTournamentMode
                  ? tournamentEnded
                    ? ["tournament", "7d", "full"]
                    : ["tournament", "24h", "7d", "full"]
                  : ["full", "7d", "24h", "today"];
                const labelFor = (range: TimeRange): string => {
                  if (inTournamentMode) {
                    return range === "tournament"
                      ? "LIVE"
                      : range === "24h"
                        ? "1D"
                        : range === "7d"
                          ? "1W"
                          : range === "full"
                            ? "ALL"
                            : "Today";
                  }
                  return range === "full"
                    ? "Season"
                    : range === "7d"
                      ? "7 Days"
                      : range === "24h"
                        ? "24 Hours"
                        : "Today";
                };
                return ranges.map((range) => (
                  <button
                    key={range}
                    onClick={() => setTimeRange(range)}
                    className={`px-3 py-1 text-[11.5px] font-medium border-r border-surface-border last:border-r-0 transition-colors ${
                      timeRange === range
                        ? "bg-text-primary text-white font-semibold"
                        : "text-text-secondary hover:bg-surface-secondary"
                    }`}
                  >
                    {labelFor(range)}
                  </button>
                ));
              })()}
            </div>

            {/* Position control group — only when multiple markets available */}
            {positionOptions && positionOptions.length > 1 && (
              <>
                <span className="text-[10px] font-semibold uppercase tracking-wider text-text-muted">
                  Stage
                </span>
                <div className="flex border border-surface-border rounded-md overflow-hidden">
                  {positionOptions.map((pos) => (
                    <button
                      key={pos.key}
                      onClick={() => setSelectedPosition(pos.key)}
                      className={`px-3 py-1 text-[11.5px] font-medium border-r border-surface-border last:border-r-0 transition-colors ${
                        selectedPosition === pos.key
                          ? "bg-text-primary text-white font-semibold"
                          : "text-text-secondary hover:bg-surface-secondary"
                      }`}
                    >
                      {pos.label}
                    </button>
                  ))}
                </div>
              </>
            )}

            {/* #8158: absent on a field that is not one question's alternatives.
                Nothing takes its place — D102/notice 34: the reader gets the
                numbers, not a paragraph explaining why a control they never saw
                is missing. */}
            {combinedLineOffered && (
              <label className="flex h-7 items-center gap-1.5 rounded-md border border-surface-border px-2 text-[11.5px] font-medium text-text-secondary hover:bg-surface-secondary">
                <input
                  type="checkbox"
                  checked={showCombinedProbability}
                  onChange={(e) => setShowCombinedProbability(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-surface-border accent-text-primary"
                />
                <span className="whitespace-nowrap">Combined</span>
              </label>
            )}
          </div>

          {/* Expand/collapse button */}
          <button
            onClick={() => setIsFullscreen((f) => !f)}
            className="w-8 h-8 rounded-md border border-surface-border bg-surface-card hover:bg-surface-secondary hover:border-text-muted flex items-center justify-center transition-colors flex-shrink-0"
            title={isFullscreen ? "Exit fullscreen" : "Expand"}
          >
            {isFullscreen ? (
              <svg className="w-4 h-4 text-text-secondary" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
                <path d="M4 14h6v6m10-10h-6V4m0 16l6-6M14 4l-6 6" />
              </svg>
            ) : (
              <svg className="w-4 h-4 text-text-secondary" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
                <path d="M8 3H5a2 2 0 00-2 2v3m18 0V5a2 2 0 00-2-2h-3m0 18h3a2 2 0 002-2v-3M3 16v3a2 2 0 002 2h3" />
              </svg>
            )}
          </button>
        </div>

        {/* ── Main: chart + sidebar ── */}
        <div className={`flex flex-col sm:flex-row ${isFullscreen ? "flex-1 min-h-0" : ""}`}>
          {chartContent}
        </div>

        {/* ── Footer ── */}
        <div className="px-3 sm:px-4 py-1.5 border-t border-surface-border bg-surface-secondary/80 flex justify-between gap-3 text-[11px] text-text-muted">
          <span className="min-w-0">
            {marketName || "Win Probability"}
            {activePositionLabel ? ` — ${activePositionLabel}` : null}
          </span>
          <span className="shrink-0 whitespace-nowrap">
            {effectiveSelectedIds.size} of {data?.outcomes.length ?? 0}
            {selectedOutcomeIds !== null && (
              <button
                onClick={() => setSelectedOutcomeIds(null)}
                className="ml-2 text-text-muted hover:text-blue-600 transition-colors"
              >
                Reset
              </button>
            )}
          </span>
        </div>
      </div>
    </div>
  );
}
