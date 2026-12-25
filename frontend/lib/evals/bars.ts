/**
 * Printing a live share, and grading it once the owner has set its bar (#14073, #14077).
 *
 * The owner's page and /evals both print what `gradeShare` returns, so the two can
 * not disagree. A verdict is worked out on the counts and the printed share follows
 * it: a near miss is never rounded into a pass or printed as the bar.
 */

/**
 * What counts as good enough is the owner's to say, and he has not yet ("Done when" 2
 * of #14073 and #14077). Until then both pages print the share with no verdict. A
 * number of 100 here, and both say Met or Missed.
 */
/** The right result first this often, each search weighted by how often it is typed. */
export const SEARCH_RIGHT_FIRST_BAR_PCT: number | null = null;
/** People keep this many of 100 groups we show them. */
export const GROUPS_KEPT_BAR_PCT: number | null = null;

export interface BarGrade {
  /** The share as both pages print it, such as "79.6%". */
  share: string;
  status: "met" | "missed" | "no_bar";
  verdict: "Met" | "Missed" | "No bar set";
}

/**
 * `part` of `whole` against `barPct` of 100, if there is one. One decimal, or as many
 * as it takes for a miss to print below its bar: 399 of 499 against 80 is 79.96%.
 */
export function gradeShare(part: number, whole: number, barPct: number | null = null): BarGrade {
  const exact = (100 * part) / whole;
  const printed = (decimals: number) => Number(exact.toFixed(decimals));
  if (barPct === null) return { share: `${printed(1)}%`, status: "no_bar", verdict: "No bar set" };
  if (part * 100 >= barPct * whole) return { share: `${printed(1)}%`, status: "met", verdict: "Met" };
  let decimals = 1;
  while (decimals < 10 && printed(decimals) >= barPct) decimals += 1;
  return { share: `${printed(decimals)}%`, status: "missed", verdict: "Missed" };
}
