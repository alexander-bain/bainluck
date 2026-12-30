import Link from "next/link";

import { formatDeclaredOrInstantDate } from "@/lib/gameTimeLabel";
import type { FuturesMarketDetailResponse } from "@/lib/types";

/**
 * #15292 — the one line that tells a reader a second board for the same player
 * exists. Search shows one row per player when two venues each list a next-team
 * board, so without this line the other board is hidden.
 *
 * No second number, because the two boards are different markets and are never
 * blended, and no venue name. A board with no closing date gets the line without
 * the date.
 */
export function RelatedBoardLine({
  board,
}: {
  board: FuturesMarketDetailResponse["related_board"];
}) {
  if (!board?.id) return null;
  const closes = formatDeclaredOrInstantDate(board.closes, undefined, []);

  return (
    <Link
      href={`/futures/${board.id}`}
      className="flex min-h-[44px] items-center text-sm text-text-primary underline decoration-surface-border underline-offset-4 hover:decoration-text-primary"
      data-testid="related-board-link"
    >
      {closes
        ? `Related: a second board for this player, closing ${closes}.`
        : "Related: a second board for this player."}
    </Link>
  );
}
