import Link from "next/link";

import { boardOutcomeLabel } from "@/lib/futuresDetailDisplay";
import { formatDeclaredOrInstantDate } from "@/lib/gameTimeLabel";
import type { FuturesMarketDetailResponse, FuturesOutcome, RelatedBoard } from "@/lib/types";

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

/** How many shared contenders a row names before it counts the others. */
const CONTENDERS_NAMED = 3;

/**
 * The other open markets about this one's top contenders, most closely related
 * first. The server picks and orders them (`_related_boards`). Each row says who
 * the two markets share, and prints no number, because its numbers are another
 * market's.
 */
export function RelatedMarkets({
  boards,
  outcomes,
  marketName,
}: {
  boards: RelatedBoard[] | undefined;
  /** This page's rows, so a contender has the name its own row prints. */
  outcomes: Pick<FuturesOutcome, "id" | "name">[];
  marketName: string;
}) {
  if (!boards?.length) return null;
  const rowNames = new Map(outcomes.map(({ id, name }) => [id, name]));

  return (
    <div className="bg-surface-card rounded-card shadow-card p-6" data-testid="related-markets">
      <h2 className="text-title-3 font-semibold text-text-primary mb-1">Related Markets</h2>
      <p className="text-sm text-text-secondary mb-4">
        Open markets with the same top contenders. The most closely related come first.
      </p>
      <ul className="space-y-2">
        {boards.map(({ id, name, shared }) => {
          const names = shared.map((row) =>
            boardOutcomeLabel(rowNames.get(row.outcome_id) ?? row.name, marketName),
          );
          const more = names.length - CONTENDERS_NAMED;
          return (
            <li key={id}>
              <Link
                href={`/futures/${id}`}
                className="block rounded-lg bg-charcoal/5 p-3 transition-colors hover:bg-charcoal/10"
              >
                <span className="block text-sm font-medium text-text-primary">{name}</span>
                <span className="mt-0.5 block text-xs text-text-secondary-strong">
                  {names.slice(0, CONTENDERS_NAMED).join(", ")}
                  {more > 0 && ` and ${more} more`}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
