// #14073: what a Search card prints for the option the search names.
//
// `stanford march madness` reaches a champion board of seventy schools. The
// server says which option the reader meant (`FuturesMarket.matched_outcome`)
// and this module turns that into the words on the card, once, for the family
// row and the line above a market card. Probabilities only (D1): the field
// carries no betting price and none is read here.

import type { FuturesMarket, FuturesOutcome } from "@/lib/types";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";

export interface MatchedOutcomeDisplay {
  id: number;
  name: string;
  /** As the card's own row prints it: `1%`, `<1%`, `27%`. */
  percentText: string;
  /** `#31 of 74`: its place on the board by price. Null when the place is not
   *  known or says nothing (a tie for first). */
  placeText: string | null;
  /** The board's leader, to print beside it. Null when there is none to name. */
  leader: { name: string; percentText: string } | null;
}

function printable(probability: unknown): probability is number {
  return typeof probability === "number" && Number.isFinite(probability) && probability > 0;
}

/**
 * The whole percent the market card decides for each of its rows, by option id.
 *
 * The line this module words is drawn directly above a `FuturesCard`, which prints
 * the same option in one of its rows, so the two must print one number. This is
 * the card's own rule, over the rows the card takes (`top_outcomes`, else
 * `outcomes`), and the market's page follows it too (#14071): the whole percent the
 * server sent with a row wins. Without one, a market of exactly two rows is decided
 * as a pair (`renderedOutcomeRowPercents`), and every other row is rounded from its
 * price by the one formatter. A line reading "2%" over a row reading "1%" is the
 * fault this replaced.
 */
function cardRowPercents(market: FuturesMarket): Map<number, number | null> {
  const rows = market.top_outcomes || market.outcomes || [];
  const decided = renderedOutcomeRowPercents(rows.map((o) => o.probability));
  return new Map(rows.map((o, i) => [o.id, o.rendered_percent ?? decided[i] ?? null]));
}

/** As `FuturesCard` prints a row: the same formatter, handed the same override. */
function percentOf(probability: number, rendered: number | null | undefined): string {
  return formatProbabilityPercent(probability, { rendered: rendered ?? null });
}

/**
 * What the market card prints for one of its rows, by option id: the words of the
 * percent, or null when the card takes no such row or the row has no price.
 *
 * For anything drawn beside a `FuturesCard` that states a row's number again: the
 * line this module words, and the instant answer's strip above the cards.
 */
export function cardRowPercentText(market: FuturesMarket, id: number): string | null {
  const held = (market.top_outcomes || market.outcomes || []).find((o) => o.id === id);
  if (!held || !printable(held.probability)) return null;
  return percentOf(held.probability, cardRowPercents(market).get(id));
}

/** A graded row is a result, not a price to set beside another (#8640). */
function graded(row: FuturesOutcome): boolean {
  return row.is_winner === true || (row.resolution_source ?? null) !== null;
}

/**
 * Every option of the board, when the card holds them all; null when it holds
 * only some. Only then can the option's place be counted here.
 */
function wholeBoard(market: FuturesMarket): FuturesOutcome[] | null {
  const total = market.outcome_count;
  if (typeof total !== "number" || !Number.isInteger(total) || total < 1) return null;
  for (const rows of [market.outcomes, market.top_outcomes]) {
    if (rows && new Set(rows.map((o) => o.id)).size === total) return rows;
  }
  return null;
}

/** The server's rule for `matched_rank`: one more than the options priced
 *  strictly above it. An option with no price is above nothing. */
function placeAmong(rows: FuturesOutcome[], probability: number): number {
  let ahead = 0;
  for (const o of rows) {
    if (printable(o.probability) && o.probability > probability) ahead += 1;
  }
  return 1 + ahead;
}

/** The card's row for an option, wherever the card holds it. */
function rowOf(market: FuturesMarket, id: number): FuturesOutcome | undefined {
  return (market.top_outcomes ?? []).find((o) => o.id === id) ??
    (market.outcomes ?? []).find((o) => o.id === id);
}

function pricesById(market: FuturesMarket): Map<number, number | null> {
  const prices = new Map<number, number | null>();
  for (const rows of [market.outcomes, market.top_outcomes]) {
    for (const o of rows ?? []) prices.set(o.id, o.probability ?? null);
  }
  return prices;
}

/** How many of the rows on hand are priced strictly above `probability`. */
function rowsAhead(prices: Map<number, number | null>, probability: number): number {
  let ahead = 0;
  for (const price of prices.values()) {
    if (printable(price) && price > probability) ahead += 1;
  }
  return ahead;
}

/** How many options the card does not list are now priced strictly above
 *  `probability`, by the live price book (`FuturesMarket.live_unlisted_prices`). */
export function unlistedAhead(market: FuturesMarket, probability: number): number {
  let ahead = 0;
  for (const price of market.live_unlisted_prices ?? []) {
    if (printable(price) && price > probability) ahead += 1;
  }
  return ahead;
}

/**
 * The option's place after a live re-price turned `before` into `after` (the same
 * card, some rows at newer prices), or null when it can no longer be known.
 *
 * With the whole board on the card it is counted afresh. With part of it, an
 * option the card does not list has not moved unless the live book says so
 * (`live_unlisted_prices`), and that leaves the place exact in these cases:
 *
 *   - every option that was ahead of it is on the card (as many rows ahead as
 *     its served place says there are) and its own price has not fallen: the
 *     options the card does not list were all at or below its old price, so the
 *     only ones above it now are the listed rows above it and the unlisted ones
 *     the book prices above it. The place is one more than those.
 *   - there were unseen options ahead of it, its own price stands, and the book
 *     holds no unlisted option: the served place is corrected by the rows seen
 *     to cross it.
 *
 * Otherwise it is not known. A price that fell may have dropped past rows the card
 * does not hold; a price that rose with unseen options ahead may have passed some
 * of them; an unlisted option the book has re-priced may or may not have been
 * one of the unseen options ahead, so it can neither be counted nor left out.
 *
 * And whatever the card holds, an option known to have moved to a price that was
 * not sent (`live_place_unknown`) could be anywhere: an unlisted one, or a row of
 * the card still showing the price it left with. No place is counted over it, on
 * a whole board either.
 */
function placeAfterReprice(before: FuturesMarket, after: FuturesMarket, id: number): number | null {
  const now = pricesById(after);
  const served = after.matched_outcome;
  const own = now.has(id) ? now.get(id) : served?.probability;
  if (!printable(own)) return null;
  // An option has moved to a price nobody sent: it may be above or below.
  if (after.live_place_unknown) return null;
  const whole = wholeBoard(after);
  if (whole) return whole.some((o) => o.id === id) ? placeAmong(whole, own) : null;
  const rank = before.matched_outcome?.rank;
  if (typeof rank !== "number" || !Number.isInteger(rank) || rank < 1) return null;
  const was = pricesById(before);
  const ownBefore = was.has(id) ? was.get(id) : before.matched_outcome?.probability;
  if (!printable(ownBefore)) return null;
  if (own < ownBefore) return null;
  const everyOptionAheadListed = rowsAhead(was, ownBefore) === rank - 1;
  if (everyOptionAheadListed) return 1 + rowsAhead(now, own) + unlistedAhead(after, own);
  if (own > ownBefore || (after.live_unlisted_prices ?? []).length > 0) return null;
  let place = rank;
  for (const [other, price] of now) {
    if (other === id) continue;
    const priceBefore = was.get(other);
    if (priceBefore === price) continue;
    const aheadBefore = printable(priceBefore) && priceBefore > own;
    const aheadNow = printable(price) && price > own;
    if (aheadNow && !aheadBefore) place += 1;
    if (aheadBefore && !aheadNow) place -= 1;
  }
  return place >= 1 ? place : null;
}

/**
 * `after` with what the server stamped for the named option brought in step with
 * its re-priced rows: `matched_outcome.probability` is its row's number,
 * `matched_outcome.rank` its place now (null when that cannot be known), and the
 * row's own `matched_rank`, the digit `FuturesCard` badges the row with, is the
 * same place or the same null. A row left holding the served digit beside a moved
 * neighbour is how one card came to show two fourth places. Returns `after` itself
 * when the card names no option. Called by every live patch of a Search card
 * (`lib/searchFuturesStream`), which is where those stamps would go stale.
 */
export function matchedOutcomeRepriced(before: FuturesMarket, after: FuturesMarket): FuturesMarket {
  const matched = after.matched_outcome;
  if (!matched || typeof matched.id !== "number") return after;
  const id = matched.id;
  const row = rowOf(after, id);
  const probability = row ? row.probability ?? null : matched.probability;
  const rank = placeAfterReprice(before, after, id);
  const stamp = (rows: FuturesMarket["outcomes"]) => {
    if (!rows) return rows;
    let changed = false;
    const next = rows.map((o) => {
      if (o.id !== id || !o.query_match || o.matched_rank === rank) return o;
      changed = true;
      return { ...o, matched_rank: rank };
    });
    return changed ? next : rows;
  };
  const top = stamp(after.top_outcomes);
  const all = stamp(after.outcomes);
  if (
    matched.probability === probability && matched.rank === rank &&
    top === after.top_outcomes && all === after.outcomes
  ) {
    return after;
  }
  return {
    ...after,
    top_outcomes: top,
    outcomes: all,
    matched_outcome: { ...matched, probability, rank },
  };
}

export function matchedOutcomeDisplay(market: FuturesMarket): MatchedOutcomeDisplay | null {
  const matched = market.matched_outcome;
  if (!matched || typeof matched.id !== "number" || !matched.name) return null;
  if (market.status === "resolved") return null;
  const rows = market.top_outcomes ?? [];
  // The row is what a live price stream patches, so the row speaks for the option
  // whenever the card holds it: its number is the one printed, and a row with no
  // number to print (withheld, or a zero) means the line says nothing. The field's
  // own number is an earlier reading of the same option. It stands in only for a
  // card whose rows do not hold the option at all, never for a row that is there
  // and has gone quiet.
  const row = rowOf(market, matched.id);
  if (row && graded(row)) return null;
  const probability = row ? row.probability : matched.probability;
  if (!printable(probability)) return null;
  const decided = cardRowPercents(market);

  // Its place is counted from the rows when they are the whole board, so it moves
  // with them. With part of the board the served place is all there is: the live
  // patch (`matchedOutcomeRepriced`) keeps it true or nulls it.
  const total = market.outcome_count;
  const whole = wholeBoard(market);
  const rank = market.live_place_unknown
    ? null
    : whole
      ? (row && whole.some((o) => o.id === matched.id) ? placeAmong(whole, probability) : null)
      : matched.rank;
  const placed =
    typeof rank === "number" && Number.isInteger(rank) && rank >= 2 &&
    typeof total === "number" && total >= rank;

  let leader: FuturesOutcome | null = null;
  for (const o of rows) {
    if (!printable(o.probability) || graded(o)) continue;
    if (leader === null || o.probability > (leader.probability as number)) leader = o;
  }
  // Named only when it really is ahead: beside an option tied with it, "leads"
  // would be untrue. (So the option's own row can never be the one named.)
  // And only when it really leads the BOARD: the highest listed row does not
  // lead once the live book prices an unlisted option above it, or knows an
  // option (unlisted, or a row still showing the price it left with) has moved
  // to a price it was not sent. Nobody is named then: the book holds no name for
  // an unlisted option, and a price of an earlier moment leads nothing.
  const ahead =
    leader !== null && (leader.probability as number) > probability &&
    !market.live_place_unknown && unlistedAhead(market, leader.probability as number) === 0;

  return {
    id: matched.id,
    name: row?.name || matched.name,
    percentText: percentOf(probability, decided.get(matched.id)),
    placeText: placed ? `#${rank} of ${total}` : null,
    leader:
      ahead && leader
        ? { name: leader.name, percentText: percentOf(leader.probability as number, decided.get(leader.id)) }
        : null,
  };
}
