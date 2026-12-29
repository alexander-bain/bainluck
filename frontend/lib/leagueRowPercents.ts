/**
 * #14071: the whole percents that a market's card prints on a league page or a hub.
 *
 * They are the ones on the market's own page (`app/futures/[id]`). The server shares one
 * hundred out over a market with one winner and sends each answer its whole percent
 * (`_serialize_outcomes` in `league_futures.py`). A card that rounds the price again
 * gives the same answer a second number.
 */
import type { LeagueMarketOutcome } from "@/lib/api";
import { renderedOutcomeRowPercents } from "@/lib/renderedPercent";

/** An answer as the server sends it. The percent is absent where one hundred was not shared out. */
export type LeagueAnswer = LeagueMarketOutcome & { rendered_percent?: number | null };

/**
 * One entry per answer, in the order given: the percent that was sent; else, in a market of
 * exactly two, its share of one hundred; else null, and the formatter rounds the price.
 * Give it every answer that came, not the ones a card has room for: two rows cut from a
 * longer market do not share one hundred.
 */
export function leagueRowPercents(answers: readonly LeagueAnswer[]): Array<number | null> {
  const pair = renderedOutcomeRowPercents(answers.map((answer) => answer.probability));
  return answers.map((answer, i) => answer.rendered_percent ?? pair[i] ?? null);
}

/**
 * The same answers after a live price that came without a percent of its own: the percents
 * shared out of the old prices go. All of them, because one card does not print a number it
 * worked out beside one that was sent (#2279).
 */
export function withoutSentPercents(answers: readonly LeagueAnswer[]): LeagueMarketOutcome[] {
  return answers.map((answer) => {
    const bare = { ...answer };
    delete bare.rendered_percent;
    return bare;
  });
}
