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
 * Who is named, how far they moved and the percentage that took them to are one
 * decision, `pickBiggestMoves`, and null draws nothing.
 */
export function FuturesMoverSpotlight({
  moves,
  marketName,
}: {
  moves: BiggestMoves | null;
  marketName: string;
}) {
  if (!moves) return null;

  return (
    <div data-testid="futures-biggest-move" className="mb-4 rounded-lg bg-surface-elevated px-4 py-3">
      <h3 className="text-xs font-medium text-text-secondary-strong">
        {moves.movers.length > 1 ? "Biggest moves" : "Biggest move"} {WINDOW_WORDS[moves.window]}
      </h3>
      <ul className="mt-1 space-y-1 text-sm text-text-primary">
        {moves.movers.map(({ id, name, probability, percent, points }) => (
          <li key={id}>
            <span className="font-semibold">{boardOutcomeLabel(name, marketName)}</span>{" "}
            {points > 0 ? "up" : "down"} {Math.abs(points)} pts to{" "}
            {formatProbabilityPercent(probability, { rendered: percent })}
          </li>
        ))}
      </ul>
    </div>
  );
}
