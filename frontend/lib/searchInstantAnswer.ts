// #14073: what the strip above a results page prints.
//
// `stanford march madness` names a thing and what about it. The server reads that
// thing's number off the first cards of the page (`SearchResponse.instant_answer`)
// and this module turns it into the words of the strip. A row prints the number its
// own card prints: when the card is on the page its row is read, live prices and
// all, and worded by the rule of the surface that draws it, so the strip and the
// card under it can never disagree. The page draws a market one of two ways. Both
// print the whole percents the server sent, and without them decide a pair favourite
// first, as the market's own page does (#14071). Each has its reader here:
//
//   * on its own card (`FuturesCard`): `cardRowPercentText`. A served percent wins
//     row by row; without one, a market of two rows is decided as a pair and every
//     other row is rounded from its price.
//   * as a row of a group (`SearchFamilyCard`): `groupedRowPercentText`. A
//     two-sided row prints both sides as `twoOutcomePair` decides them, reading
//     the served whole percents when both are there. A leader on its own prints
//     the one served for it, or its price rounded when none was.
//
// Probabilities only (D1): no betting price is typed, read or printed.

import type { FuturesFamily, FuturesMarket, FuturesOutcome, SearchInstantAnswer } from "@/lib/types";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { cardRowPercentText, matchedOutcomeDisplay } from "@/lib/searchMatchedOutcome";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";
import { spreadSideLabels } from "@/lib/gamePropCardContext";
import { relatedGameListingText } from "@/lib/relatedGameListing";
import { openFieldLegIsOut } from "@/lib/openFieldLegOut";
import { leaderOutcome } from "@/components/searchFamilyDisplay";
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";

export const INSTANT_ANSWER_FEWEST_ROWS = 2;
export const INSTANT_ANSWER_MOST_ROWS = 4;

export interface InstantAnswerRowDisplay {
  marketId: number;
  /** The market's title. */
  label: string;
  /** As the card's own row prints it: `1%`, `<1%`, `27%`. */
  percentText: string;
  href: string;
}

export interface InstantAnswerDisplay {
  label: string;
  rows: InstantAnswerRowDisplay[];
}

function printable(probability: unknown): probability is number {
  return typeof probability === "number" && Number.isFinite(probability) && probability > 0 && probability <= 1;
}

/** A graded row is a result, not a price (#8640). */
function graded(row: FuturesOutcome): boolean {
  return row.is_winner === true || (row.resolution_source ?? null) !== null;
}

function isId(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

/**
 * What a group's row (`SearchFamilyCard`) prints for one of its market's options.
 *
 * The row draws a two-sided market as both sides, decided by `twoOutcomePair` from
 * the rows it was shipped, its own leader first. This asks that same function the
 * same question, with the same gates (not beside a result or a game's listing), and
 * reads off the side for `id`. An option the search names, and the leader beside
 * it, are printed by the card's rule. A leader on its own prints the whole percent
 * served for it, or its price rounded when none was, so that is the answer here too.
 *
 * Kept equal to the component by `searchInstantAnswer14073.test.tsx`, which draws
 * the strip and the group together across every complementary price.
 */
export function groupedRowPercentText(market: FuturesMarket, id: number): string | null {
  const leader = leaderOutcome(market);
  const listing = relatedGameListingText(market.related_game_listing);
  const graded = leader ? outcomeRowVerdict(leader, market.status === "resolved") : null;
  const verdict = graded ?? (leader && openFieldLegIsOut(market, leader) ? "out" : null);
  if (verdict === null && !listing && leader && leader.probability != null) {
    const shipped = market.top_outcomes ?? [];
    const sideLabels = spreadSideLabels(market.name, shipped.map((o) => o.name));
    const sides = shipped.map((o, at) => ({
      id: o.id,
      name: sideLabels?.[at] || o.name,
      probability: o.probability,
      rendered_percent: o.rendered_percent,
    }));
    const leaderAt = shipped.indexOf(leader);
    const pair = twoOutcomePair(sides, leaderAt >= 0 ? sides[leaderAt] : null, {
      outcomeCount: market.outcome_count ?? market.outcomes?.length ?? null,
      mutuallyExclusive: market.mutually_exclusive,
    });
    const side = pair?.find((one) => one.id === id);
    if (side) return side.percentText;
    if (leader.id === id && !matchedOutcomeDisplay(market)) {
      return formatProbabilityPercent(leader.probability, { rendered: leader.rendered_percent });
    }
  }
  return cardRowPercentText(market, id);
}

/**
 * The page's markets as it draws them, from `marketResults`' own answer: the ones
 * on a card of their own, and the ones drawn as rows of a group (a group's headline
 * and members). A market is drawn once, so it is in one list.
 */
export function drawnSearchMarkets(
  results: Record<string, readonly { market: FuturesMarket; family?: FuturesFamily }[]>,
): { flat: FuturesMarket[]; grouped: FuturesMarket[] } {
  const flat: FuturesMarket[] = [];
  const grouped: FuturesMarket[] = [];
  for (const rows of Object.values(results)) {
    for (const { market, family } of rows) {
      if (family) grouped.push(family.headline, ...family.members);
      else flat.push(market);
    }
  }
  return { flat, grouped };
}

/**
 * The strip, or null when there is nothing honest to print: the field is absent or
 * malformed, or fewer than two rows are left once each is checked against its card.
 *
 * `markets` are the markets the page draws on a card of their own, and `grouped` the
 * ones it draws as rows of a group, both re-priced live (`drawnSearchMarkets`). A row
 * whose card has since closed, or whose option has been graded or lost its price, is
 * dropped.
 */
export function instantAnswerDisplay(
  answer: SearchInstantAnswer | null | undefined,
  markets: readonly FuturesMarket[] = [],
  grouped: readonly FuturesMarket[] = [],
): InstantAnswerDisplay | null {
  if (!answer || typeof answer !== "object") return null;
  const label = typeof answer.label === "string" ? answer.label.trim() : "";
  if (!label || !Array.isArray(answer.rows)) return null;

  const byId = new Map<number, FuturesMarket>();
  for (const market of markets) if (market && !byId.has(market.id)) byId.set(market.id, market);
  const inGroup = new Map<number, FuturesMarket>();
  for (const market of grouped) {
    if (market && !inGroup.has(market.id)) inGroup.set(market.id, market);
  }

  const rows: InstantAnswerRowDisplay[] = [];
  const seen = new Set<number>();
  for (const row of answer.rows) {
    if (rows.length === INSTANT_ANSWER_MOST_ROWS) break;
    if (!row || typeof row !== "object" || !isId(row.market_id) || seen.has(row.market_id)) continue;
    const title = typeof row.label === "string" ? row.label.trim() : "";
    if (!title) continue;

    const groupCard = inGroup.get(row.market_id);
    const card = groupCard ?? byId.get(row.market_id);
    let percentText: string | null = null;
    if (card) {
      if (card.status === "resolved" || card.status === "closed") continue;
      // The rows the card takes: `top_outcomes`, else `outcomes`.
      const held = (card.top_outcomes || card.outcomes || []).find((o) => o.id === row.outcome_id);
      if (held) {
        if (graded(held) || !printable(held.probability)) continue;
        percentText = groupCard ? groupedRowPercentText(card, held.id) : cardRowPercentText(card, held.id);
      }
    }
    if (percentText === null) {
      if (!printable(row.probability)) continue;
      percentText = formatProbabilityPercent(row.probability);
    }
    seen.add(row.market_id);
    rows.push({ marketId: row.market_id, label: title, percentText, href: `/futures/${row.market_id}` });
  }
  return rows.length >= INSTANT_ANSWER_FEWEST_ROWS ? { label, rows } : null;
}
