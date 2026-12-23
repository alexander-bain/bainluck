/**
 * Grading a live share against its bar (#14073, #14077).
 *
 * The owner's page and /evals both print what `gradeShare` returns, so the two can
 * not disagree. The verdict is worked out on the counts and the printed share
 * follows it: a near miss is never rounded into a pass or printed as the bar.
 */

/** The right result first at least this percent of the time, each search weighted by how often it is typed. */
export const SEARCH_RIGHT_FIRST_BAR_PCT = 80;
/** People keep at least this many of 100 groups, as a new kind of group already must. */
export const GROUPS_KEPT_BAR_PCT = 80;

export interface BarGrade {
  /** The share as both pages print it, such as "79.6%". */
  share: string;
  met: boolean;
  verdict: "Met" | "Missed";
}

/**
 * `part` of `whole` against `barPct` of 100. One decimal, or as many as it takes
 * for a miss to print below its bar: 399 of 499 against 80 is 79.96%, never 80%.
 */
export function gradeShare(part: number, whole: number, barPct = 0): BarGrade {
  const met = part * 100 >= barPct * whole;
  const exact = (100 * part) / whole;
  let decimals = 1;
  while (!met && decimals < 10 && Number(exact.toFixed(decimals)) >= barPct) decimals += 1;
  return { share: `${Number(exact.toFixed(decimals))}%`, met, verdict: met ? "Met" : "Missed" };
}
