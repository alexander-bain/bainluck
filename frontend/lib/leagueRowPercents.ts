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
 * Re-priced answers with the whole percents of the newest live answer, `sent`: the numbers the
 * market's page prints now. A live answer prices the likeliest three, and its percents are
 * shares of one hundred over the whole field. When it leaves out one answer, and the prices
 * now on the card add up to one, that answer has what is left of one hundred. Any other one
 * left out is rounded from its price, as every answer is when no percents came. (An answer
 * nobody bids on has no share: with one on the card, the prices do not add up.)
 */
export function withLivePercents(answers: readonly LeagueAnswer[], sent: readonly (number | null)[]): LeagueAnswer[] {
  const total = answers.reduce((sum, answer) => sum + (answer.probability ?? 0), 0);
  const one = sent.filter((percent) => percent === null).length === 1 && Math.abs(total - 1) < 0.0025;
  const rest = one ? 100 - sent.reduce<number>((sum, percent) => sum + (percent ?? 0), 0) : null;
  return withoutSentPercents(answers).map((answer, i) => {
    const percent = sent[i] ?? rest;
    return percent === null ? answer : { ...answer, rendered_percent: percent };
  });
}

/**
 * The same answers without the percents shared out of the old prices, for a price that is only
 * previewed: it has no percent yet, so every answer is rounded from the price it now shows.
 */
export function withoutSentPercents(answers: readonly LeagueAnswer[]): LeagueMarketOutcome[] {
  return answers.map((answer) => {
    const bare = { ...answer };
    delete bare.rendered_percent;
    return bare;
  });
}
