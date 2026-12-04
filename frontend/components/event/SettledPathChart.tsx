"use client";

// #999 L2-64 Event Concept Page — settled probability-path chart. For a resolved
// event: the full path each top contender's probability took to the outcome, on a
// fixed 0–100 axis. Step interpolation suits the sparse late-stage snapshots.
// Probability-only, no source names.
//
// #L2-137 chart-excellence Phase 0: the completed journey is the default (the
// "settled means settled — charts show the completed journey" ruling), but a
// months-long flatline compresses the resolution spike into an unreadable
// vertical edge. Time-range chips (All / 1M / 1W / 1D / Since start) let the
// reader zoom to the part that carries the story, and a static legend names the
// lines.

import { useMemo, useState } from "react";
import useSWR from "swr";
import { fetchFuturesHistory } from "@/lib/api";
import { fetchGolfTournamentHistoryWithFallback } from "@/lib/golfTournamentTimeline";
import { historyRangeOption, servedPartialHistory } from "@/lib/historyRange";
import type { FuturesHistoryResponse, FuturesOutcomeHistory } from "@/lib/types";
import { isSettlementPoint, splitSettlementPoints } from "@/lib/chartSettlementPoints";
import { FuturesChart } from "@/components/FuturesChart";
import ChartRangeChips from "@/components/event/ChartRangeChips";
import {
  availableRanges,
  windowOutcomeHistory,
  type ChartRangeKey,
} from "@/lib/chartWindow";
import { golfRoundMarkers } from "@/lib/golfRounds";

interface SettledPathChartProps {
  marketId?: number | null;
  domain?: string;
  /** Golf tournament slug — reads blended timeline first (#13426) with single-market fallback. */
  golfSlug?: string | null;
  /** L2-135: tournament start/end — golf's settled path gets R1..R4 markers. */
  startDate?: string | null;
  endDate?: string | null;
  /** L2-147 Item 3: the champion's name. When it matches an outcome, that line is
   *  drawn first (leader color) and guaranteed into the visible set — the settled
   *  journey highlights how the winner got there, not an arbitrary top-5. */
  championName?: string | null;
}

/** Last non-null probability of a series (its "current"/final value). #10955:
 *  a settlement point is the result, not a reading — skipped, so evidenced
 *  losers rank by their last real price instead of tying at 0. */
function lastProbOf(o: FuturesOutcomeHistory): number {
  for (let i = o.history.length - 1; i >= 0; i--) {
    const point = o.history[i];
    if (!point || isSettlementPoint(point)) continue;
    if (point.probability != null) return point.probability;
  }
  return -1;
}

export default function SettledPathChart({
  marketId,
  domain,
  golfSlug,
  startDate,
  endDate,
  championName,
}: SettledPathChartProps) {
  const useGolfBlended = domain === "golf" && !!golfSlug;
  // Widest window — a settled event's path spans the whole run. #232: pass the
  // champion name so /history resolves the winner's line to 1.0 even when the
  // charted source (odds_api winner fields) never graded is_winner and fizzled.
  const { data, isLoading } = useSWR(
    useGolfBlended
      ? ["event-settled-path-golf", golfSlug, marketId ?? null, championName]
      : marketId != null
        ? ["event-settled-path", marketId, championName]
        : null,
    // #683: `range=full` also reaches recovered archive intervals older than
    // the 8760h window; an older server ignores it and serves exactly 8760h.
    () => {
      const fetchFallback = (): Promise<FuturesHistoryResponse> =>
        marketId != null
          ? fetchFuturesHistory(marketId, 8760, undefined, 8, championName ?? undefined, historyRangeOption("full"))
          : Promise.resolve({
              market_id: 0,
              market_name: "",
              hours: 8760,
              outcomes: [],
            });
      if (useGolfBlended && golfSlug) {
        return fetchGolfTournamentHistoryWithFallback({
          slug: golfSlug,
          top: 20,
          hours: 168,
          range: "full",
          fallback: fetchFallback,
        });
      }
      return fetchFallback();
    },
    { revalidateOnFocus: false, revalidateOnReconnect: false, shouldRetryOnError: false },
  );

  const [range, setRange] = useState<ChartRangeKey>("all");

  const outcomes: FuturesOutcomeHistory[] = useMemo(
    () => data?.outcomes ?? [],
    [data],
  );
  const hasHistory = outcomes.some(
    // #10955 (U1): a settlement point is the result, not a recorded reading,
    // so it never makes up the two readings a drawable history needs.
    (o) => o.history.filter((p) => p.probability != null && !isSettlementPoint(p)).length >= 2,
  );

  const startMs = startDate ? new Date(startDate).getTime() : null;
  const ranges = useMemo(
    () => availableRanges(outcomes, startMs != null),
    [outcomes, startMs],
  );
  const windowed = useMemo(
    () => windowOutcomeHistory(outcomes, range, startMs),
    [outcomes, range, startMs],
  );

  // L2-147 Item 3: reorder so the champion's line is FIRST (leader color) and
  // pick the visible set = champion + the next strongest lines. FuturesChart
  // filters by the selected ids preserving `plotted` order, so the winner leads
  // the legend and can never be pushed out by an arbitrary top-5 slice. When the
  // winner can't be named/matched and no served grade names one, plotted ===
  // windowed and the default applies.
  const { plotted, selected } = useMemo(() => {
    const target = championName?.trim().toLowerCase();
    const champ = target
      ? windowed.find((o) => (o.name ?? "").trim().toLowerCase() === target)
      : undefined;
    if (!champ) {
      // #10955 (350): no name matched, but the served grade can still name the
      // winner. The server appends the graded winner AFTER its top 8, so the
      // default first-5 could leave it off. Evidenced winners lead, then the
      // strongest real readings. The grade comes from the served legs (a range
      // choice never changes who won). No evidenced win: the default applies.
      const { results } = splitSettlementPoints(outcomes);
      const won = (o: FuturesOutcomeHistory) => results.get(o.outcome_id) === "won";
      const winners = windowed.filter(won);
      if (winners.length === 0) {
        return { plotted: windowed, selected: undefined as Set<number> | undefined };
      }
      const rest = windowed
        .filter((o) => !won(o))
        .sort((a, b) => lastProbOf(b) - lastProbOf(a));
      const plotted = [...winners, ...rest];
      return { plotted, selected: new Set(plotted.slice(0, 6).map((o) => o.outcome_id)) };
    }
    const rest = windowed
      .filter((o) => o.outcome_id !== champ.outcome_id)
      .sort((a, b) => lastProbOf(b) - lastProbOf(a));
    const plotted = [champ, ...rest];
    const selected = new Set(plotted.slice(0, 6).map((o) => o.outcome_id));
    return { plotted, selected };
  }, [outcomes, windowed, championName]);

  // #683: a full read that left older prices out still owes the reader that
  // sentence when too few remain to draw; the chart's sparse state carries it.
  const historyWithheld = servedPartialHistory(data);
  if (!isLoading && !hasHistory && !historyWithheld) return null;

  // For a settled event, cap markers at the event end (now-cap doesn't apply).
  const timeMarkers =
    domain === "golf" ? golfRoundMarkers(startDate, endDate, Date.now()) : undefined;

  return (
    <section id="path" className="bg-surface-card rounded-card shadow-card p-6">
      <div className="flex items-center justify-between gap-3 mb-4 flex-wrap">
        <h2 className="text-title-3 font-semibold text-text-primary">Path to resolution</h2>
        {!isLoading && hasHistory && (
          <ChartRangeChips ranges={ranges} selected={range} onSelect={setRange} />
        )}
      </div>
      {isLoading ? (
        <div className="h-48 flex items-center justify-center text-sm text-text-secondary">
          Loading resolution path…
        </div>
      ) : (
        <FuturesChart
          historyData={plotted}
          selectedOutcomes={selected}
          fixedYAxis
          fieldCeiling
          stepInterpolation
          showAxes
          showLegend
          height={260}
          greenTheme={domain === "golf"}
          timeMarkers={timeMarkers}
          // #1803: this component only ever renders a concluded event's path to
          // resolution, so the sparse-history footnote must never promise further
          // price updates. Settled by construction, not by a runtime check.
          settled
          historyWithheld={servedPartialHistory(data)}
        />
      )}
    </section>
  );
}
