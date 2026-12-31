// Which answers surprised a player enough to offer the card to a friend right there (#15273).
//
// The surprise is measured by the numbers the cards already carry.
//
// It never says how many other players missed a card. Right and wrong are stored only for finished
// fifteen-card games, which is too few people to say "most" about.

import { fullGuess, isTap, isValidGuess } from "./engine";
import type { PackCard, TapCard } from "./types";

/** How far apart the answer tapped and the next best (or the right) one are, in points out of 100. */
export function tapGap(card: TapCard, pick: number): number {
  if (card.kind === "side") return Math.abs(card.answer - 50);
  const right = fullGuess(card);
  const numbers = card.options.map((option) => (typeof option === "number" ? option : option.percent));
  if (pick !== right) return Math.abs(numbers[right] - numbers[pick]);
  return Math.min(...numbers.filter((_, i) => i !== right).map((n) => Math.abs(numbers[right] - n)));
}

/** A miss by fewer points than this is a close call, not a surprise. */
export const SURPRISE_POINTS = 10;

/** Whether the answer just shown surprised this player: they tapped the other one, and not by a little. */
export function isSurprise(card: PackCard, pick: number | null): boolean {
  return isTap(card) && isValidGuess(card, pick) && pick !== fullGuess(card) && tapGap(card, pick) >= SURPRISE_POINTS;
}
