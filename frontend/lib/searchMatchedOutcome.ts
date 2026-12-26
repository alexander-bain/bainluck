// #14073: what a Search card prints for the option the search names.
//
// `stanford march madness` reaches a champion board of seventy schools. The
// server says which option the reader meant (`FuturesMarket.matched_outcome`)
// and this module turns that into the words on the card, once, for the family
// row and the line above a market card. Probabilities only (D1): the field
// carries no betting price and none is read here.

import type { FuturesMarket, FuturesOutcome } from "@/lib/types";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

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

function percentOf(row: Pick<FuturesOutcome, "probability" | "rendered_percent">): string {
  const rendered = row.rendered_percent;
  return formatProbabilityPercent(
    row.probability as number,
    typeof rendered === "number" && Number.isFinite(rendered) ? { rendered } : undefined,
  );
}

/** A graded row is a result, not a price to set beside another (#8640). */
function graded(row: FuturesOutcome): boolean {
  return row.is_winner === true || (row.resolution_source ?? null) !== null;
}

export function matchedOutcomeDisplay(market: FuturesMarket): MatchedOutcomeDisplay | null {
  const matched = market.matched_outcome;
  if (!matched || typeof matched.id !== "number" || !matched.name) return null;
  if (market.status === "resolved") return null;
  const rows = market.top_outcomes ?? [];
  // The row is what a live price stream patches, so its number wins; the field's
  // own number stands in for a payload whose rows do not hold the option.
  const row = rows.find((o) => o.id === matched.id);
  if (row && graded(row)) return null;
  const priced = row && printable(row.probability)
    ? row
    : { probability: matched.probability, rendered_percent: undefined };
  if (!printable(priced.probability)) return null;

  const total = market.outcome_count;
  const rank = matched.rank;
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
  const ahead = leader !== null && (leader.probability as number) > priced.probability;

  return {
    id: matched.id,
    name: row?.name || matched.name,
    percentText: percentOf(priced),
    placeText: placed ? `#${rank} of ${total}` : null,
    leader: ahead && leader ? { name: leader.name, percentText: percentOf(leader) } : null,
  };
}
