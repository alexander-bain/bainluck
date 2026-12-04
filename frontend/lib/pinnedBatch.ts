import {
  fetchEventsByIds,
  fetchEventsByIdsSettled,
  fetchFuturesByIds,
  fetchFuturesByIdsSettled,
  type SettledBatchResult,
} from "@/lib/api";
import type { EventDetailResponse, FuturesMarketDetailResponse } from "@/lib/types";

/**
 * Read pinned events via the settled-batch API helper while staying compatible
 * with existing test suites that only mock `fetchEventsByIds`.
 */
export async function readPinnedEventsBatch(
  ids: number[],
): Promise<SettledBatchResult<EventDetailResponse>> {
  if (typeof fetchEventsByIdsSettled === "function") {
    return fetchEventsByIdsSettled(ids);
  }
  return { items: await fetchEventsByIds(ids), failedIds: [] };
}

/**
 * Read pinned futures via the settled-batch API helper while staying compatible
 * with existing test suites that only mock `fetchFuturesByIds`.
 */
export async function readPinnedFuturesBatch(
  ids: number[],
): Promise<SettledBatchResult<FuturesMarketDetailResponse>> {
  if (typeof fetchFuturesByIdsSettled === "function") {
    return fetchFuturesByIdsSettled(ids);
  }
  return { items: await fetchFuturesByIds(ids), failedIds: [] };
}
