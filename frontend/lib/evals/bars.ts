/**
 * Grading a live share against its bar (#14073, #14077).
 *
 * The verdict is worked out on the counts and the printed share follows it, so a
 * near miss can neither be rounded into a pass nor be printed as the bar itself.
 */

/** The right result first at least this percent of the time, each search weighted by how often it is typed. */
export const SEARCH_RIGHT_FIRST_BAR_PCT = 80;
/** People keep at least this many of 100 groups, as a new kind of group already must. */
export const GROUPS_KEPT_BAR_PCT = 80;

/** Is `part` of `whole` at least `barPct` of 100? Whole counts only, nothing rounded. */
export function reachesBar(part: number, whole: number, barPct: number): boolean {
  return whole > 0 && part * 100 >= barPct * whole;
}

/**
 * A share in percent, to one decimal. A miss that would round up to its own bar
 * gets as many decimals as it takes to show the gap: 399 of 499 against a bar of
 * 80 is 79.96, never 80.
 */
export function sharePct(part: number, whole: number, barPct = 0): number {
  const exact = (100 * part) / whole;
  const missed = !reachesBar(part, whole, barPct);
  let decimals = 1;
  while (missed && decimals < 10 && Number(exact.toFixed(decimals)) >= barPct) decimals += 1;
  return Number(exact.toFixed(decimals));
}
