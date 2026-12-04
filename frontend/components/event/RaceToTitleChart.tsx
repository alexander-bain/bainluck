"use client";

// #999 L2-64/L2-71 Event Concept Page — "Race to the title" full-width chart.
// Plots the top contenders' BLENDED probability lines over time on a labeled,
// zero-anchored axis with STRAIGHT segments (no smoothing) — the D1 bind. A
// range switcher (24h / 7d / All) and a top-N switcher control the view. L2-71:
// the series come FROM the envelope (competitor.history) — no separate fetch; the
// range switcher filters those points client-side. Honest-empty when no
// per-competitor history exists yet — never invent a line.
//
// #4259: the axis was a flat 0–100. "Race to the title" is a contender FIELD, and a
// field cannot put a line near 100% by construction, so every contender drew in the
// bottom tenth — the complaint Alex filed as #2451 against the tournament chart
// ("fix the scale, do not smooth the line"), reproduced here because #2451's ladder
// shipped only in `contenderChart.ts`. `fieldCeiling` steps the TOP down the shared
// rungs (10/25/50/75/100%); zero is still the floor and the labels still state the
// top, so nothing is amplified — see `lib/chartCeiling.ts`. A leader above 87% lands
// back on 1.0, so a runaway favourite still reads as one.
// (The old header credited this axis to "#883"; #883 is the futures page redesign
// and carries no axis rule. The rule is P4 of docs/chart-design-spec.md.)

import { useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import type { EventConceptCompetitor, FuturesOutcomeHistory } from "@/lib/types";
import { fetchGolfTournamentProbabilityTimeline } from "@/lib/api";
import { competitorsToOutcomeHistory } from "@/lib/eventConceptDisplay";
import {
  filterOutcomeHistoryByHours,
  hasDrawableTimelineOutcomes,
  isTimelineFreshEnough,
  normalizeGolferNameKey,
  timelineResponseToOutcomeHistory,
  UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
} from "@/lib/golfTournamentTimeline";
import { FuturesChart } from "@/components/FuturesChart";
import { golfRoundMarkers } from "@/lib/golfRounds";

interface RaceToTitleChartProps {
  /** Envelope competitors carrying per-competitor `history` (L2-71). */
  competitors: EventConceptCompetitor[];
  /** Golf tints the leader gold; other domains use the default palette. */
  domain?: string;
  /** Golf tournament slug — reads blended `/probability-timeline` first (#13426). */
  golfSlug?: string | null;
  /** Hide section once loading settles with no drawable lines (#8372). */
  hideWhenEmpty?: boolean;
  /** Report whether the chart currently has a drawable series (for nav pill sync). */
  onHasHistoryChange?: (hasHistory: boolean) => void;
  /** L2-135: tournament start/end — golf gets R1..R4 round markers on the axis. */
  startDate?: string | null;
  endDate?: string | null;
}

// live/059: the range switch is the reader's half of the layered series. The
// envelope now carries ONE variable-resolution line per contender — 1-minute for
// the last day, hourly for the last month, 12-hourly back to the market's
// listing — so each switch is a client-side filter over the same points and each
// one lands on the resolution it is named for. The backend allocates its point
// budget against exactly these bands (`futures_chart_series.RANGE_BANDS`), so
// adding a switch here without a band there gets a range nobody budgeted for.
//
// "1M" is new, and "All" now means it: before this the envelope only carried a
// 7-day window, so "All" and "7d" drew the same line. Measured on the US Open
// men's title, 2026-09-04: All reaches 2026-01-03, the market's listing.
const RANGES: { label: string; hours: number }[] = [
  { label: "1D", hours: 24 },
  { label: "1W", hours: 168 },
  { label: "1M", hours: 720 },
  { label: "All", hours: 0 }, // 0 = no time filter
];
// L2-138 (Alex's corrected ruling): default line set = genuine contenders
// (Top 5), with the full field togglable via this same picker — no spaghetti by
// default, nothing removed. n=0 is the "Full field" sentinel (select every
// competitor). The legend is suppressed in full-field mode (a 100-golfer key is
// its own clutter); it names the lines in the Top-5/Top-10 default views.
const TOPS: { label: string; n: number }[] = [
  { label: "Top 5", n: 5 },
  { label: "Top 10", n: 10 },
  { label: "Full field", n: 0 },
];
/** #8372: the rank tabs that change what is drawn for a field of `size`. A Top-N
 *  tab exists only when it leaves someone out (N < size); "Full field" exists only
 *  beside at least one of them. A field of five or fewer offers no picker at all —
 *  on the Presidents Cup's two teams, Top 5 / Top 10 / Full field were three names
 *  for one chart, and rank tabs mean nothing in team match play. */
export function raceRankTabs(size: number): { label: string; n: number }[] {
  const tops = TOPS.filter((t) => t.n > 0 && t.n < size);
  return tops.length > 0 ? [...tops, TOPS[TOPS.length - 1]] : [];
}
/** A legend stays legible up to ~12 lines; beyond that it's clutter. */
const MAX_LEGEND_LINES = 12;

/** The last non-null point of an outcome's series. */
function lastProb(o: FuturesOutcomeHistory): number {
  for (let i = o.history.length - 1; i >= 0; i--) {
    const p = o.history[i]?.probability;
    if (p != null) return p;
  }
  return -1;
}

/** #9391: the served current price, or null when the competitor has none. */
function currentPrice(c: EventConceptCompetitor): number | null {
  const p = c.probability;
  return typeof p === "number" && Number.isFinite(p) && p > 0 ? p : null;
}

/** #9391: which lines a Top-N view draws. The Top N are the N competitors with
 *  the highest served CURRENT price, the same ranking as the Winner table below
 *  the chart. It used to rank by each golfer's last point of HISTORY in the range,
 *  and that went wrong on the Dunhill Links: Aberg (11.8%), Gerard and Hovland
 *  carried no history, so they dropped out, while Ko (current price 0, one stale
 *  4.9% point) and Schott (0.7%) were promoted into "Top 5". Now a top contender
 *  with no history simply draws no line, and nobody from further down the field
 *  takes the slot. A competitor with no current price is never auto-picked.
 *  topN=0 ("Full field") draws every series. If the envelope carries no current
 *  prices at all, it falls back to the history ranking so the chart still draws.
 *  The chart only mounts before a tournament is settled (the page shows
 *  SettledPathChart after), so settled losers' 0% prices never reach this. */
export function raceTopSelection(
  competitors: EventConceptCompetitor[],
  outcomes: FuturesOutcomeHistory[],
  topN: number,
): Set<number> {
  if (topN === 0) return new Set(outcomes.map((o) => o.outcome_id));
  const drawable = new Set(outcomes.map((o) => o.outcome_id));
  const outcomeIdByName = new Map<string, number>();
  for (const o of outcomes) {
    const k = normalizeGolferNameKey(o.name);
    if (k && !outcomeIdByName.has(k)) outcomeIdByName.set(k, o.outcome_id);
  }
  const priced = competitors
    .map((c) => {
      const p = currentPrice(c);
      if (p == null) return null;
      const directId =
        typeof c.outcome_id === "number" && drawable.has(c.outcome_id)
          ? c.outcome_id
          : undefined;
      const resolvedId = directId ?? outcomeIdByName.get(normalizeGolferNameKey(c.name));
      return { id: resolvedId, p };
    })
    .filter((r): r is { id: number | undefined; p: number } => r !== null);
  if (priced.length === 0) {
    const ranked = [...outcomes].sort((a, b) => lastProb(b) - lastProb(a));
    return new Set(ranked.slice(0, topN).map((o) => o.outcome_id));
  }
  const top = priced.sort((a, b) => b.p - a.p).slice(0, topN);
  return new Set(
    top
      .map((r) => r.id)
      .filter((id): id is number => typeof id === "number" && drawable.has(id)),
  );
}

export default function RaceToTitleChart({
  competitors,
  domain,
  golfSlug,
  hideWhenEmpty = false,
  onHasHistoryChange,
  startDate,
  endDate,
}: RaceToTitleChartProps) {
  const [hours, setHours] = useState(168);
  const [topN, setTopN] = useState(5);
  const rankTabs = raceRankTabs(competitors.length);
  // #8795: golf's green theme is a leader-vs-field palette — Augusta green for the
  // frontrunner, a second green, then greys. A two-team match (Presidents Cup,
  // Ryder Cup) is a head-to-head, so its two lines were exactly the two greens, and
  // when they crossed at R3 a reader couldn't tell which team was which. Two sides
  // take the default palette's blue and red.
  const greenTheme = domain === "golf" && competitors.length !== 2;

  // L2-135: golf round markers (R1..R4) give the axis a real sense of time.
  const timeMarkers = useMemo(
    () => (domain === "golf" ? golfRoundMarkers(startDate, endDate) : undefined),
    [domain, startDate, endDate],
  );

  const useGolfBlended = domain === "golf" && !!golfSlug;
  const [blendedFailedSlug, setBlendedFailedSlug] = useState<string | null>(null);
  const blendedStopped = !!golfSlug && blendedFailedSlug === golfSlug;

  const {
    data: blendedTimeline,
    error: blendedError,
    isLoading: blendedLoading,
  } = useSWR(
    useGolfBlended ? ["golf-tournament-timeline", golfSlug] : null,
    () =>
      fetchGolfTournamentProbabilityTimeline(golfSlug!, {
        top: 20,
        hours: 168,
        range: "full",
      }),
    {
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      shouldRetryOnError: false,
      refreshInterval: blendedStopped ? 0 : 60_000,
      onError: () => {
        if (golfSlug) setBlendedFailedSlug(golfSlug);
      },
    },
  );

  useEffect(() => {
    if (blendedError && golfSlug) {
      setBlendedFailedSlug(golfSlug);
    }
  }, [blendedError, golfSlug]);

  const unwindowedBlended = useMemo(
    () =>
      useGolfBlended && !blendedError && blendedTimeline
        ? timelineResponseToOutcomeHistory(blendedTimeline, competitors)
        : [],
    [useGolfBlended, blendedError, blendedTimeline, competitors],
  );
  const hasBlended =
    hasDrawableTimelineOutcomes(unwindowedBlended) &&
    isTimelineFreshEnough(unwindowedBlended, UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS);

  // Built from the envelope's per-competitor history; the range switch filters
  // points client-side (no refetch). Used for non-golf concepts and as fallback
  // when `/api/golf/tournaments/{slug}/probability-timeline` errors, is empty, or is stale.
  const fallbackOutcomes: FuturesOutcomeHistory[] = useMemo(
    () => competitorsToOutcomeHistory(competitors, hours),
    [competitors, hours],
  );
  const hasFallback = hasDrawableTimelineOutcomes(fallbackOutcomes);

  const outcomes: FuturesOutcomeHistory[] = useMemo(
    () =>
      hasBlended
        ? filterOutcomeHistoryByHours(unwindowedBlended, hours)
        : fallbackOutcomes,
    [hasBlended, unwindowedBlended, hours, fallbackOutcomes],
  );

  // Pick the current top-N contenders (by served current price, #9391) and hand
  // their ids to FuturesChart as the selected set so it plots exactly those lines.
  // topN=0 ("Full field") selects every competitor — the togglable full view.
  const selected = useMemo(
    () => raceTopSelection(competitors, outcomes, topN),
    [competitors, outcomes, topN],
  );

  // Name the lines with a legend in the default (contender) views; suppress it
  // in full-field mode where a 100-name key would be its own clutter.
  const showLegend = topN !== 0 && selected.size <= MAX_LEGEND_LINES;

  const hasHistory = outcomes.some(
    (o) => o.history.filter((p) => p.probability != null).length >= 2,
  );
  const isLoading = useGolfBlended && blendedLoading && !hasBlended && !hasFallback;

  useEffect(() => {
    onHasHistoryChange?.(hasHistory);
  }, [hasHistory, onHasHistoryChange]);

  if (hideWhenEmpty && !hasHistory) return null;

  return (
    <section id="race" className="bg-surface-card rounded-card shadow-card p-6">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <h2 className="text-title-3 font-semibold text-text-primary">Race to the title</h2>
        <div className="flex items-center gap-3">
          {rankTabs.length > 0 && (
            <div className="flex rounded-full bg-surface-elevated p-0.5">
              {rankTabs.map((t) => (
                <button
                  key={t.n}
                  onClick={() => setTopN(t.n)}
                  className={`text-xs px-2.5 py-1 rounded-full transition-colors ${
                    topN === t.n
                      ? "bg-surface-card text-text-primary shadow-card font-semibold"
                      : "text-text-secondary hover:text-text-primary"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
          )}
          <div className="flex rounded-full bg-surface-elevated p-0.5">
            {RANGES.map((r) => (
              <button
                key={r.hours}
                onClick={() => setHours(r.hours)}
                className={`text-xs px-2.5 py-1 rounded-full transition-colors ${
                  hours === r.hours
                    ? "bg-surface-card text-text-primary shadow-card font-semibold"
                    : "text-text-secondary hover:text-text-primary"
                }`}
              >
                {r.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="h-56 flex items-center justify-center text-sm text-text-secondary">
          Loading probability history…
        </div>
      ) : hasHistory ? (
        <FuturesChart
          historyData={outcomes}
          selectedOutcomes={selected}
          fixedYAxis
          fieldCeiling
          showAxes
          showLegend={showLegend}
          height={280}
          greenTheme={greenTheme}
          timeMarkers={timeMarkers}
        />
      ) : (
        <div className="h-40 flex flex-col items-center justify-center gap-1 text-sm text-text-secondary">
          <span>Probability history isn&apos;t available for this event yet.</span>
          <span className="text-xs text-text-muted">
            The race chart appears once enough snapshots are recorded.
          </span>
        </div>
      )}
    </section>
  );
}
