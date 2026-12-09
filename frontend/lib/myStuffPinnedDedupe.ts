import type { FuturesMarketDetailResponse } from "@/lib/types";

/**
 * #15187 — Collapse a pinned `container_member` future when its parent board
 * (`parent_ladder?.id`) is also present in the same pinned list so My Stuff
 * renders one row instead of two.
 */
export function dedupePinnedFuturesByParentBoard<
  T extends Pick<FuturesMarketDetailResponse, "id" | "market_type" | "parent_ladder">,
>(items: readonly T[]): T[] {
  const boardIds = new Set<number>();
  for (const item of items) {
    if (item.market_type === "container_member") continue;
    boardIds.add(item.id);
  }
  if (boardIds.size === 0) {
    return [...items];
  }
  return items.filter((item) => {
    if (item.market_type !== "container_member") return true;
    const parentId = item.parent_ladder?.id;
    if (typeof parentId === "number" && boardIds.has(parentId)) {
      return false;
    }
    return true;
  });
}
