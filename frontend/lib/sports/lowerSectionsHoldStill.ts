/**
 * Hold lower `/sports` sections (`Finished`, `Player Props & Progressions`,
 * `Top Markets`, summary counts, and pagination tail) until the deferred
 * finished-game lookup, grouped-props query, and capped-league hierarchy
 * (when needed) have settled.
 *
 * `Live Now` and `Upcoming` render immediately when page one (`feedData`)
 * arrives. Without waiting to mount the lower sections together, the deferred
 * `Finished` lookup inserts above `Props`, `Top Markets`, and summary stats
 * several seconds later, shoving those sections down by thousands of points.
 */
export function areSportsLowerSectionsSettled(input: {
  hasFeedData: boolean;
  finishedLookup: unknown;
  finishedLookupError: unknown;
  groupedData: unknown;
  groupedError: unknown;
  hierarchyNeeded: boolean;
  hierarchyData: unknown;
  hierarchyError: unknown;
}): boolean {
  if (!input.hasFeedData) return false;
  const finishedSettled =
    input.finishedLookup !== undefined || Boolean(input.finishedLookupError);
  const groupedSettled =
    input.groupedData !== undefined || Boolean(input.groupedError);
  const hierarchySettled =
    !input.hierarchyNeeded ||
    input.hierarchyData !== undefined ||
    Boolean(input.hierarchyError);
  return finishedSettled && groupedSettled && hierarchySettled;
}
