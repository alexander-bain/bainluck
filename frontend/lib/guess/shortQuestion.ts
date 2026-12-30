import type { SideCard, VersusCard } from "./types";

/** The most words an ad visitor's short first question has, on the card or on each of its two answers. */
export const SHORT_QUESTION_WORDS = 8;

const wordCount = (text: string) => text.trim().split(/\s+/).filter(Boolean).length;

/**
 * True when the card's own short names can stand large above its full words: each has eight words at
 * most, and says it in fewer. A short name leaves out a date or a condition, so never show one alone.
 */
export function hasShortQuestion(card: SideCard | VersusCard): boolean {
  const pairs = card.kind === "side" ? [[card.short, card.prompt]] : card.options.map((option) => [option.short, option.label]);
  return pairs.every(([short, full]) => {
    const words = wordCount(short ?? "");
    return words > 0 && words <= SHORT_QUESTION_WORDS && words < wordCount(full);
  });
}
