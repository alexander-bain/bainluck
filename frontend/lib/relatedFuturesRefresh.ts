/**
 * Shared SWR refresh options for the `["related-futures", eventId]` key (#16814).
 *
 * Keeps `events/[id]/page.tsx` and `RelatedFutures.tsx` aligned so an open
 * game page refreshes across `scheduled -> live -> halftime -> delayed -> final`
 * and stops polling once settled.
 */
const SETTLED_EVENT_STATUSES = new Set([
  "completed",
  "final",
  "resolved",
  "closed",
  "settled",
]);

export function isSettledEventStatus(eventStatus?: string | null): boolean {
  if (!eventStatus) return false;
  return SETTLED_EVENT_STATUSES.has(eventStatus.trim().toLowerCase());
}

export function relatedFuturesSwrOptions(eventStatus?: string | null): {
  revalidateOnFocus: boolean;
  dedupingInterval: number;
  refreshInterval: number;
} {
  if (isSettledEventStatus(eventStatus)) {
    return {
      revalidateOnFocus: false,
      dedupingInterval: 300000,
      refreshInterval: 0,
    };
  }
  return {
    revalidateOnFocus: true,
    dedupingInterval: 15000,
    refreshInterval: 60000,
  };
}
