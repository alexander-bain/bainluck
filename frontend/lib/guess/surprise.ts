// Which answers surprised a player enough to offer the card to a friend right there (#15273).
//
// The surprise is measured by the numbers the cards already carry.
//
// It never says how many other players missed a card. Right and wrong are stored only for finished
// fifteen-card games, which is too few people to say "most" about.

import { fullGuess, isTap, isValidGuess, missFor } from "./engine";
import type { FriendQuestion } from "./oneQuestion";
import type { GamePack, PackCard, TapCard } from "./types";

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

/** A miss by this many points is a shock: worth trying on a friend, whichever of the fifteen it is. */
export const SHOCK_POINTS = 25;
/** A chance under or over these is a bold one to have called. */
export const BOLD_LOW = 25;
export const BOLD_HIGH = 75;
/** How close a slider has to land for the bold call to count as made. */
export const BOLD_WITHIN = 8;

const isBold = (percent: number) => percent < BOLD_LOW || percent > BOLD_HIGH;

/**
 * Why this answer is worth daring a friend with: the player was shocked, or made a bold call and was
 * right. Null for everything else, and for the two kinds of card a link can't carry.
 */
export function dareMoment(card: PackCard, pick: number | null): "shock" | "nailed" | null {
  if (!isValidGuess(card, pick)) return null;
  if (isTap(card)) {
    if (pick !== fullGuess(card)) return tapGap(card, pick) >= SHOCK_POINTS ? "shock" : null;
    return card.kind === "four" && isBold(card.answer) ? "nailed" : null;
  }
  if (card.kind !== "chance") return null;
  const miss = missFor(card, pick);
  if (miss >= SHOCK_POINTS) return "shock";
  return isBold(pick) && miss <= BOLD_WITHIN ? "nailed" : null;
}

/** How far off an answer was, in points out of 100. 0 for a right one, and for a card a link can't carry. */
function pointsOff(card: PackCard, pick: number): number {
  if (isTap(card)) return pick === fullGuess(card) ? 0 : tapGap(card, pick);
  return card.kind === "chance" ? missFor(card, pick) : 0;
}

/**
 * The one card of the first `upTo` to dare a friend with: the biggest surprise, or else the first
 * bold call that came off. Null when nothing so far is worth sending.
 */
export function bestDare(pack: GamePack, guesses: readonly (number | null)[], upTo: number): FriendQuestion | null {
  let hardest: (FriendQuestion & { off: number }) | null = null;
  let nailed: FriendQuestion | null = null;
  for (const [index, card] of pack.cards.slice(0, upTo).entries()) {
    const pick = guesses[index] ?? null;
    if (!isValidGuess(card, pick)) continue;
    const off = pointsOff(card, pick);
    if (off >= SURPRISE_POINTS && off > (hardest?.off ?? 0)) hardest = { index, pick, off };
    if (nailed === null && dareMoment(card, pick) === "nailed") nailed = { index, pick };
  }
  return hardest ? { index: hardest.index, pick: hardest.pick } : nailed;
}
