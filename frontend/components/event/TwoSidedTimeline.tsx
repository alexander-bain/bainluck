"use client";

// #999 L2-64 Event Concept Page — co-equal / two-sided variant (UFC-style). For
// primary.kind === "co_equal_list": two head-to-head competitors as a split
// probability bar plus a shared probability timeline on a fixed 0–100 axis. Built
// now; tennis/golf are winner_field, so this renders for co-equal domains (fights)
// once they route here. Probability-only, no source names, straight segments.

import { useState } from "react";
import useSWR from "swr";
import { fetchFuturesHistory } from "@/lib/api";
import { historyRangeOption, servedPartialHistory } from "@/lib/historyRange";
import { formatProbability } from "@/lib/api";
import { fieldOrder } from "@/lib/eventConceptDisplay";
import { renderedDuelPercents } from "@/lib/renderedPercent";
import { servedBoutPercents } from "@/lib/servedBoutPercents";
import type { EventConceptCompetitor, FuturesOutcomeHistory } from "@/lib/types";
import { isSettlementPoint } from "@/lib/chartSettlementPoints";
import { FuturesChart } from "@/components/FuturesChart";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import FighterAvatar from "./FighterAvatar";

interface TwoSidedTimelineProps {
  competitors: EventConceptCompetitor[];
  label: string;
  evolutionMarketId?: number | null;
  /** #11877: default range in hours (168 = 7d; 8760 = All when embedded in a collection). */
  defaultHours?: number;
  /** The contest is over, so an exact 0 or 1 is its result and prints plainly (#14703). */
  settled?: boolean;
}

const RANGES: { label: string; hours: number }[] = [
  { label: "24h", hours: 24 },
  { label: "7d", hours: 168 },
  { label: "All", hours: 8760 },
];

export function TwoSidedHistoryTimeline({
  marketId,
  defaultHours = 168,
  height = 240,
}: {
  marketId?: number | null;
  defaultHours?: number;
  height?: number;
}) {
  const [hours, setHours] = useState(defaultHours);
  const { data, error, mutate } = useSWR(
    marketId ? ["event-twosided", marketId, hours] : null,
    // #683: the "All" rung also asks for every recovered archive interval.
    () => fetchFuturesHistory(
      marketId as number, hours, undefined, 4, undefined,
      historyRangeOption(hours === 8760 ? "all" : null),
    ),
    { revalidateOnFocus: false },
  );

  const outcomes: FuturesOutcomeHistory[] = Array.isArray(data?.outcomes) ? data.outcomes : [];
  const hasHistory = outcomes.some(
    // #10955 (U1): a settlement point is the result, not a recorded reading,
    // so it never makes up the two readings a drawable history needs.
    (o) => Array.isArray(o.history) && o.history.filter((p) => p.probability != null && !isSettlementPoint(p)).length >= 2,
  );
  // #683: the All rung's full read can leave older prices out and too few to
  // draw; the timeline (and its rung chips, the way back) still shows, and the
  // chart's sparse state says what was withheld.
  const historyWithheld = servedPartialHistory(data);

  if (error && !data && !historyWithheld) {
    return (
      <div className="mt-5" data-testid="two-sided-history-timeline" data-hours={hours}>
        <FailedReadNotice
          compact
          heading="Probability timeline"
          message="Couldn't load."
          onRetry={() => void mutate()}
        />
      </div>
    );
  }

  if (!hasHistory && !historyWithheld) return null;

  return (
    <div className="mt-5" data-testid="two-sided-history-timeline" data-hours={hours}>
      <div className="flex justify-end mb-2">
        <div className="flex rounded-full bg-surface-elevated p-0.5">
          {RANGES.map((r) => (
            <button
              key={r.hours}
              type="button"
              aria-pressed={hours === r.hours}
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
      <FuturesChart
        historyData={outcomes}
        fixedYAxis
        showAxes
        showLegend={false}
        height={height}
        historyWithheld={servedPartialHistory(data)}
      />
    </div>
  );
}

export default function TwoSidedTimeline({
  competitors,
  label,
  evolutionMarketId,
  defaultHours = 168,
  settled = false,
}: TwoSidedTimelineProps) {
  const pair = fieldOrder(competitors).slice(0, 2);

  if (pair.length < 2) return null;

  const [a, b] = pair;
  // #6761 — A PRICE WE DO NOT HAVE USED TO DRAW AS AN EVEN BOUT. This fell back to
  // 50 on a null probability, so the split bar rendered a clean 50/50 for a bout we
  // hold no price for at all — pixel-identical to a genuinely even priced one, while
  // the numbers directly above it printed an honest "-" (`formatProbability`). Two
  // surfaces describing one state, one of them inventing it.
  //
  // Rare today; #2602 (venue-listed fight cards) makes it the common case — discover
  // measured 11 of 11 bouts on UFC Fight Night 26 Sep and 4 of 5 on Dana White's
  // Contender Series. Routed by discover/156; the line predates #2602.
  //
  // `null` means "no split can be placed", and the bar is then not drawn at all
  // (notice 34: leave the space empty rather than explain the emptiness).
  //
  // 🪤 THE ONE-SIDED CASE NEEDS NO BRANCH HERE, and the first version of this fix
  // grew a dead one. `fieldOrder` sorts on `probability ?? -1` descending, so a
  // priced competitor always sorts AHEAD of an unpriced one: whenever exactly one
  // side has a price, that side IS `a`. So `a.probability == null` already implies
  // both are unpriced, and a `100 - b` fallback is unreachable. A test written for
  // it passed only because the sort had quietly swapped the pair.
  const aPct = a.probability != null ? Math.round(a.probability * 100) : null;
  /* #6844 — THE TWO NUMBERS OVER THIS BAR WERE ROUNDED SEPARATELY, SO THEY SUMMED
     TO 101. Production 2026-09-18 02:35Z, `/event/ufc/power-slap-23-26sep18powerslap23`
     at 390px: `Brandon Wilson 68%` / `Brian Ellis 33%`. The payload is exact
     complements — `0.675` and `0.325`, summing to 1.000 — so the 101 is entirely
     ours: each side went through `formatProbability` on its own and JS rounds a
     half away from zero on BOTH, which is every `.5/.5` split on this surface.

     `renderedDuelPercents` is the product's standing answer (#2060/UX-P114) and is
     already the rule on `GamePlayCard`, `/politics` (#6778), `/entertainment`
     (#6233) and `discover/EventCard`. This hero is the surface that never adopted
     it, not a new rule.

     Passed as the `rendered` OPTION rather than printed directly, which is what
     keeps the three things `formatProbability` already decides: `-` for a price we
     do not have, and the `<1%` / `>99%` boundary rules, which run on the
     PROBABILITY and must not be re-derived from the integer.

     When #6844 shipped there was no served `*_rendered_percent` on an event
     competitor, so this local pairing was the answer rather than a fallback.
     #6816 added one for a bout the builder can PROVE is one question, so it is
     now the fallback for everything else — which is still most of this surface.
     Amended here by discover/169 rather than left standing, because a comment
     that says a field does not exist outlives the day it stopped being true.

     🪤 DELIBERATELY NOT `aPct`: the split bar above draws the split, it does not
     print it, so pairing its width would move a pixel to fix a word (#6778's
     lesson). And this must sit AFTER the `pair.length < 2` return — `renderedDuelPercents`
     is a claim about two sides of ONE question, and a one-sided card has none.

     🔴 #6991 — AND ONLY WHEN THE FIELD *IS* THE PAIR. Pairing is not a rounding
     tidy-up, it is an arithmetic claim that these two are the two sides of ONE
     question, and `pair` is the top two of a field that may be much longer.
     `co_equal_list` is emitted by three adapters, not just combat: `event_awards`
     ("a bout only when the category came down to two nominees") and
     `event_election` (races) both serve long fields, and the page renders this
     hero on `isCoEqual` alone — `pair.length < 2` stops a field of one, never a
     field of twenty-five.

     Production 2026-09-18, `/event/awards/tonys-2026`: **Best Musical, five
     nominees**, printing `Schmigadoon! >99%` over a quote of exactly `0.99`. The
     top two summed to `0.99 + 0.0` — inside the band BY COINCIDENCE, because the
     other three are `0.0` — so the pair was normalized by its true total,
     `renderedPercent(0.99 / 0.99)` returned 100, and `probabilityParts` printed
     the `>99%` boundary off an integer no quote supports. The missing point
     belongs to the FIELD; normalizing hands it to the leader and manufactures a
     certainty out of it (the failure `eventConceptShareMeta` documents and fences
     on the unfurl, from its own `US_OPEN` counter-example).

     So both arms now share ONE predicate. `servedBoutPercents` was already fenced
     on it by #6816 — this is that fence reaching the arm that predates it, not a
     new rule. `[null, null]` is the same "no claim" both arms speak: passed to
     `formatProbability` it falls through to `renderedPercent` per value, which is
     what a longer field's rows have always deserved. Every genuine bout has
     exactly two competitors and is untouched. */
  const fieldIsThePair = (competitors || []).length === 2;
  const [aRendered, bRendered] = fieldIsThePair
    ? renderedDuelPercents(a.probability, b.probability)
    : [null, null];
  /* #6816, ON TOP OF #6844 AND NOT INSTEAD OF IT. The builder now DECIDES the pair
     for a bout whose venue settlement contract it has on record
     (`event_combat.with_bout_display_percents`) and serves it as `rendered_percent`
     on each row. That decision is better evidenced than a local pairing — a client
     cannot know a family's published draw / no-contest rule — so it WINS when it is
     there. Both or neither, via `servedBoutPercents`, and only when these two ARE
     the whole field rather than the top two of a longer one.

     When the server makes no claim (`null`) #6844's pairing above stands exactly as
     it merged: a payload built before this shipped, or a pair the builder refuses,
     prints what this hero printed yesterday. Nothing here removes a number #6844
     put on the screen, and the rail (`MatchupsRail`) is the surface where the
     served value is the only pairing there has ever been. */
      const [aServed, bServed] = fieldIsThePair ? servedBoutPercents(pair) : [null, null];

  return (
    <section id="head-to-head" className="bg-surface-card rounded-card shadow-card p-6">
      <h2 className="text-title-3 font-semibold text-text-primary mb-4">{label || "Head to head"}</h2>

      {/* Two-sided split bar. L2-113: fighter avatars flank the head-to-head so the
          marquee bout reads as two people, not two text labels. */}
      <div className="flex items-center justify-between text-sm mb-2">
        <div className="flex items-center gap-2 min-w-0 mr-2">
          <FighterAvatar name={a.name} size={40} />
          <span className="text-text-primary font-medium truncate">{a.name}</span>
        </div>
        <div className="flex items-center gap-2 min-w-0 ml-2 justify-end">
          <span className="text-text-primary font-medium truncate text-right">{b.name}</span>
          <FighterAvatar name={b.name} size={40} />
        </div>
      </div>
      <div className="flex items-center justify-between font-mono text-lg font-semibold tabular-nums mb-1.5">
        <span className="text-accent-brand">
          {formatProbability(a.probability, { rendered: aServed ?? aRendered, open: !settled })}
        </span>
        <span className="text-text-secondary">
          {formatProbability(b.probability, { rendered: bServed ?? bRendered, open: !settled })}
        </span>
      </div>
      {aPct != null && (
        <div
          data-testid="two-sided-split-bar"
          className="flex h-2.5 rounded-full overflow-hidden bg-surface-elevated"
        >
          <div className="h-full bg-accent-brand" style={{ width: `${aPct}%` }} />
          <div className="h-full bg-text-muted/50" style={{ width: `${100 - aPct}%` }} />
        </div>
      )}

      {/* Shared timeline */}
      <TwoSidedHistoryTimeline marketId={evolutionMarketId} defaultHours={defaultHours} />
    </section>
  );
}
