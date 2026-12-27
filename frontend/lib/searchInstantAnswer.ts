// #14073: what the strip above a results page prints.
//
// `stanford march madness` names a thing and what about it. The server reads that
// thing's number off the first cards of the page (`SearchResponse.instant_answer`)
// and this module turns it into the words of the strip. A row prints the number its
// own card prints: when the card is on the page its row is read, live prices and
// all, and worded by the card's own rule (`cardRowPercentText`: a market of two
// rows is decided as a pair, every other row is rounded from its price, and a
// served whole percent the card does not read is not read here either), so the
// strip and the card under it can never disagree. Probabilities only (D1): no
// betting price is typed, read or printed.

import type { FuturesMarket, FuturesOutcome, SearchInstantAnswer } from "@/lib/types";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { cardRowPercentText } from "@/lib/searchMatchedOutcome";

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
 * The strip, or null when there is nothing honest to print: the field is absent or
 * malformed, or fewer than two rows are left once each is checked against its card.
 *
 * `markets` are the page's cards as it draws them (re-priced live). A row whose card
 * has since closed, or whose option has been graded or lost its price, is dropped.
 */
export function instantAnswerDisplay(
  answer: SearchInstantAnswer | null | undefined,
  markets: readonly FuturesMarket[] = [],
): InstantAnswerDisplay | null {
  if (!answer || typeof answer !== "object") return null;
  const label = typeof answer.label === "string" ? answer.label.trim() : "";
  if (!label || !Array.isArray(answer.rows)) return null;

  const byId = new Map<number, FuturesMarket>();
  for (const market of markets) if (market && !byId.has(market.id)) byId.set(market.id, market);

  const rows: InstantAnswerRowDisplay[] = [];
  const seen = new Set<number>();
  for (const row of answer.rows) {
    if (rows.length === INSTANT_ANSWER_MOST_ROWS) break;
    if (!row || typeof row !== "object" || !isId(row.market_id) || seen.has(row.market_id)) continue;
    const title = typeof row.label === "string" ? row.label.trim() : "";
    if (!title) continue;

    const card = byId.get(row.market_id);
    let percentText: string | null = null;
    if (card) {
      if (card.status === "resolved" || card.status === "closed") continue;
      // The rows the card takes: `top_outcomes`, else `outcomes`.
      const held = (card.top_outcomes || card.outcomes || []).find((o) => o.id === row.outcome_id);
      if (held) {
        if (graded(held) || !printable(held.probability)) continue;
        percentText = cardRowPercentText(card, held.id);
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
