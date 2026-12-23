import { describeMachineryOutcomeDisplay } from "@/lib/machineryOutcomeDisplay";

/** Above this a chance is not a long one, and "1 in 3" says less than a bar does. */
const LONGEST_CHANCE_PERCENT = 25;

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
 * N is the nearest whole number to 100 divided by the percent printed beside it. An exact
 * half goes to the even number (8% is "1 in 12"), as the server's `compute_one_in_n` does.
 */
export function oneInNRows(
  rows: readonly Parameters<typeof describeMachineryOutcomeDisplay>[0][],
): OneInN[] | null {
  const out: OneInN[] = [];
  for (const row of rows) {
    const { label } = describeMachineryOutcomeDisplay(row);
    const percent = /^\d+%$/.test(label) ? parseInt(label, 10) : NaN;
    if (!(percent >= 1 && percent <= LONGEST_CHANCE_PERCENT)) return null;
    const n = 100 / percent;
    out.push({ odds: `1 in ${n % 1 === 0.5 ? 2 * Math.round(n / 2) : Math.round(n)}`, percent: label });
  }
  return out.length > 0 ? out : null;
}
