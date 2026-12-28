/**
 * #14073: the option the search names, above a market card on /search.
 *
 * The card below lists a board leader-first, so on a field of seventy the option
 * the reader asked about sits in its last row or under the cut. This line says its
 * number first. Probabilities only (D1). Light-mode design tokens only.
 */

import type { FuturesMarket } from "@/lib/types";
import { matchedOutcomeDisplay } from "@/lib/searchMatchedOutcome";

export default function SearchMatchedOutcomeLine({ market }: { market: FuturesMarket }) {
  const matched = matchedOutcomeDisplay(market);
  if (!matched) return null;
  return (
    <div
      className="mb-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm"
      data-testid={`search-matched-outcome-${market.id}`}
    >
      <span className="min-w-0 break-words font-medium text-text-primary">{matched.name}</span>
      <span aria-hidden="true" className="text-text-muted">
        ·
      </span>
      <span className="font-mono font-bold tabular-nums text-text-primary">
        {matched.percentText}
      </span>
      {matched.placeText && (
        <span className="text-xs text-text-muted">{matched.placeText}</span>
      )}
    </div>
  );
}
