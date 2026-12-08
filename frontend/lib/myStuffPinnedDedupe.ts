import type { FuturesMarketDetailResponse } from "@/lib/types";

/**
 * #15187 — Collapse a pinned `container_member` future when its parent board
 * (`parent_ladder?.id` or matching `group_id`) is also present in the same
 * pinned list so My Stuff renders one row instead of two.
 */
export function dedupePinnedFuturesByParentBoard<
  T extends Pick<FuturesMarketDetailResponse, "id" | "market_type" | "group_id" | "parent_ladder">,
>(items: readonly T[]): T[] {
  const boardIds = new Set<number>();
  const boardGroupIds = new Set<string>();
  for (const item of items) {
    if (item.market_type === "container_member") continue;
    boardIds.add(item.id);
    if (item.group_id) {
      boardGroupIds.add(item.group_id);
    }
  }
  if (boardIds.size === 0 && boardGroupIds.size === 0) {
    return [...items];
  }
  return items.filter((item) => {
    if (item.market_type !== "container_member") return true;
    const parentId = item.parent_ladder?.id;
    if (typeof parentId === "number" && boardIds.has(parentId)) {
      return false;
    }
    if (item.group_id && boardGroupIds.has(item.group_id)) {
      return false;
    }
    return true;
  });
}
