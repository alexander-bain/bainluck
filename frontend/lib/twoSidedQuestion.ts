/**
 * The two sides of ONE question never print more than 100% together (#4189).
 *
 * On a match page `Additional Markets` printed `A wins Set 1 60%` over
 * `B wins Set 1 42%`, and a goalscorer market `No 90% / Yes 24%`. Each
 * row is that side's own quoted price, so the venue's margin (or one late quote) makes
 * the pair add up to 102 or 114. For three answers and more the server already brings
 * such a card down to 100 (#4724, `_squeeze_exclusive_field_markets`). It leaves pairs
 * alone, because this page recognises the match winner by a pair that adds up to one.
 * So the pair is brought down here, after that test, where the card is drawn.
 *
 * Two rows are one question only when their own words say so:
 *   - `Yes` and `No`, alone on one market's card;
 *   - the two sides of one named period (`A wins Set 1`, `B wins Set 1`).
 * Any other two rows (`Over 1.5` and `Over 2.5`, two players to score) can both come
 * true and keep their own numbers. So does a pair under 100: a half can be drawn, and
 * raising a price would claim a chance nobody quoted (#1627).
 */

import type { MergedOutcome } from "@/lib/otherMarketGroups";
import { renderedDuelPercents, renderedOutcomeRowPercents } from "@/lib/renderedPercent";

/** Past this total two prices do not describe one question (the server's `_FIELD_SUM_MAX`). */
const MOST_ONE_QUESTION_TOTALS = 1.6;

function areTwoSides(a: MergedOutcome, b: MergedOutcome, rowsOnCard: number): boolean {
  const labels = [a.label, b.label].map((label) => label.trim().toLowerCase()).sort();
  if (rowsOnCard === 2 && labels.join("/") === "no/yes") return true;
  const p = a.winnerParts;
  const q = b.winnerParts;
  if (!p || !q || labels[0] === labels[1]) return false;
  return p.scope === q.scope && p.first === q.first && p.second === q.second;
}

/** A row that still states a chance: priced, and neither answered nor graded. */
function statesAChance(o: MergedOutcome): o is MergedOutcome & { prob: number } {
  return o.prob !== null && !o.decided && !o.result && !o.resolutionSource;
}

export interface CardRows {
  outcomes: MergedOutcome[];
  /** The whole percent each row prints, or null to round the row on its own. */
  rendered: Array<number | null>;
}

/** One card's rows, with every pair that is one question brought down to 100%. */
export function shareTwoSidedQuestions(rows: MergedOutcome[]): CardRows {
  const outcomes = [...rows];
  const pair = renderedOutcomeRowPercents(rows.map((o) => o.prob));
  const rendered: Array<number | null> =
    pair.length === 2 && pair.every((p) => p !== null) ? pair : rows.map(() => null);

  rows.forEach((a, i) => {
    const j = rows.findIndex((b, at) => at > i && areTwoSides(a, b, rows.length));
    const b = rows[j];
    if (!b || !statesAChance(a) || !statesAChance(b)) return;
    const total = a.prob + b.prob;
    if (total <= 1 || total > MOST_ONE_QUESTION_TOTALS) return;
    outcomes[i] = { ...a, prob: a.prob / total };
    outcomes[j] = { ...b, prob: b.prob / total };
    [rendered[i], rendered[j]] = renderedDuelPercents(a.prob / total, b.prob / total);
  });
  return { outcomes, rendered };
}
