// Which of the five cards on an ad visitor's score screen to offer a friend (#15273).
//
// The surprise is measured by the numbers the cards already carry: the card this player missed by
// the most. With no misses it is the closest call, the one a friend is likeliest to get wrong.
//
// It never says how many other players missed a card. Right and wrong are stored only for finished
// fifteen-card games, which is too few people to say "most" about.

import { fullGuess, isTap, isValidGuess } from "./engine";
import type { GamePack, PackCard, TapCard } from "./types";

export interface CardToSend {
  index: number;
  why: "miss" | "close";
}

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

/** The card to put on the button, from the first step. The earlier card wins a tie. */
export function cardToSend(pack: GamePack, guesses: readonly (number | null)[]): CardToSend | null {
  let miss: { index: number; gap: number } | null = null;
  let close: { index: number; gap: number } | null = null;
  for (let index = 0; index < pack.perRound; index += 1) {
    const card = pack.cards[index];
    const pick = guesses[index] ?? null;
    if (!card || !isTap(card) || !isValidGuess(card, pick)) continue;
    const gap = tapGap(card, pick);
    if (pick !== fullGuess(card)) {
      if (miss === null || gap > miss.gap) miss = { index, gap };
    } else if (close === null || gap < close.gap) {
      close = { index, gap };
    }
  }
  if (miss !== null) return { index: miss.index, why: "miss" };
  return close === null ? null : { index: close.index, why: "close" };
}
