/**
 * #14073: the instant answer, above the cards of /search.
 *
 * "stanford march madness" asks about Stanford in the tournament. Every board under
 * this strip says Stanford's number on its own card; the strip says the first few
 * side by side, each a link to its market. Probabilities only (D1). Light-mode
 * design tokens only.
 */

import Link from "next/link";

import type { FuturesMarket, SearchInstantAnswer } from "@/lib/types";
import { instantAnswerDisplay } from "@/lib/searchInstantAnswer";

export default function SearchInstantAnswerStrip({
  answer,
  markets,
  grouped,
  onRowClick,
}: {
  answer: SearchInstantAnswer | null | undefined;
  /** The markets the page draws on a card of their own, so a row prints its card's own number. */
  markets?: readonly FuturesMarket[];
  /** The markets the page draws as rows of a group, which reads whole percents served on both sides. */
  grouped?: readonly FuturesMarket[];
  onRowClick?: (marketId: number, position: number) => void;
}) {
  const shown = instantAnswerDisplay(answer, markets, grouped);
  if (!shown) return null;
  return (
    <section
      aria-label={`${shown.label}: the numbers`}
      className="mb-6 rounded-card border border-surface-border bg-surface-card p-4"
      data-testid="search-instant-answer"
    >
      <h2 className="break-words text-base font-semibold text-text-primary">{shown.label}</h2>
      <ul className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
        {shown.rows.map((row, position) => (
          <li key={row.marketId} className="min-w-0">
            <Link
              href={row.href}
              onClick={() => onRowClick?.(row.marketId, position)}
              className="flex min-h-[44px] items-center justify-between gap-3 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 transition-colors hover:border-accent-brand/30"
              data-testid={`search-instant-answer-row-${row.marketId}`}
            >
              <span className="min-w-0 break-words text-sm text-text-secondary">{row.label}</span>
              <span className="flex-shrink-0 font-mono text-base font-bold tabular-nums text-text-primary">
                {row.percentText}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
