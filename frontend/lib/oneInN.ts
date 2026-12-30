import { describeMachineryOutcomeDisplay } from "@/lib/machineryOutcomeDisplay";
import { probabilityValue } from "@/lib/probabilityDisplay";

/** Above this a chance is not a long one, and "1 in 3" says less than a bar does. */
const LONGEST_CHANCE_PERCENT = 25;
/** Read from the chance itself: 0.5% already prints "1%", and "1 in 100" would double it. */
const SMALLEST_CHANCE = 0.01;

export interface OneInN {
  /** "1 in 8" */
  odds: string;
  /** "12%", always printed beside it and never replaced by it. */
  percent: string;
}

/**
 * #13551: "1 in 8" for every row of a long-chance set, or null when the card has to
 * keep its bars. One row above 25%, under 1%, decided, or without a number sends the
 * whole card back: a card never mixes the two looks.
 *
 * N is the nearest whole number to 100 divided by the percent printed beside it, never to
 * the chance before rounding, so the two are one number said twice. From the chance, 9.5%
 * would say "1 in 11" beside "10%", and two rows that both print "5%" could say "1 in 20"
 * and "1 in 22". An exact half goes to the even number (8% is "1 in 12"), as the server's
 * `compute_one_in_n` does.
 */
export function oneInNRows(
  rows: readonly Parameters<typeof describeMachineryOutcomeDisplay>[0][],
): OneInN[] | null {
  const out: OneInN[] = [];
  for (const row of rows) {
    const { label } = describeMachineryOutcomeDisplay(row);
    const percent = /^\d+%$/.test(label) ? parseInt(label, 10) : NaN;
    const chance = probabilityValue(row.probability as number | string | null | undefined);
    if (!(chance >= SMALLEST_CHANCE && percent >= 1 && percent <= LONGEST_CHANCE_PERCENT)) return null;
    const n = 100 / percent;
    out.push({ odds: `1 in ${n % 1 === 0.5 ? 2 * Math.round(n / 2) : Math.round(n)}`, percent: label });
  }
  return out.length > 0 ? out : null;
}
