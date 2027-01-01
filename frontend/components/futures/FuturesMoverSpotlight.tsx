import { boardOutcomeLabel } from "@/lib/futuresDetailDisplay";
import type { BiggestMoves, MoveWindow } from "@/lib/futuresPageRanking";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

const WINDOW_WORDS: Record<MoveWindow, string> = {
  day: "in the last 24 hours",
  week: "in the last 7 days",
};

/**
 * The strip above the standings that names the one or two contenders that moved
 * most. The standings stay in probability order, so without it a sixth choice
 * that jumped 14 points reads like any other sixth choice.
 *
 * Who is named is `pickBiggestMoves`' decision, and null draws nothing. The
 * percentage is the one the contender's own row prints.
 */
export function FuturesMoverSpotlight({
  moves,
  marketName,
  renderedPercent,
}: {
  moves: BiggestMoves | null;
  marketName: string;
  /** The whole percentage a row of the standings prints, by outcome id. */
  renderedPercent: (outcomeId: number) => number | null;
}) {
  if (!moves) return null;

  return (
    <div data-testid="futures-biggest-move" className="mb-4 rounded-lg bg-surface-elevated px-4 py-3">
      <h3 className="text-xs font-medium text-text-secondary-strong">
        {moves.movers.length > 1 ? "Biggest moves" : "Biggest move"} {WINDOW_WORDS[moves.window]}
      </h3>
      <ul className="mt-1 space-y-1 text-sm text-text-primary">
        {moves.movers.map(({ id, name, probability, change }) => (
          <li key={id}>
            <span className="font-semibold">{boardOutcomeLabel(name, marketName)}</span>{" "}
            {change > 0 ? "up" : "down"} {Math.round(Math.abs(change) * 100)} pts to{" "}
            {formatProbabilityPercent(probability, { rendered: renderedPercent(id) })}
          </li>
        ))}
      </ul>
    </div>
  );
}
