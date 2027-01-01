"use client";

// Which of the first five cards went right, as five small marks.

import type { GamePack } from "@/lib/guess/types";

import { cardMarkOutcome } from "./CardProgressMarks";

export function FiveCardMarks({
  pack,
  guesses,
  small = false,
}: {
  pack: GamePack;
  guesses: readonly (number | null)[];
  small?: boolean;
}) {
  return (
    <ul className={`flex ${small ? "gap-1" : "justify-center gap-2"}`} aria-label="Your five cards">
      {pack.cards.slice(0, pack.perRound).map((card, i) => {
        const isRight = cardMarkOutcome(card, guesses[i] ?? null) === "right";
        return (
          <li
            key={card.id}
            data-testid={`five-card-mark-${i + 1}`}
            aria-label={`Card ${i + 1}: ${isRight ? "right" : "missed"}`}
            className={`flex items-center justify-center text-white ${small ? "h-4 w-4" : "h-7 w-7"} ${
              isRight ? "rounded-full bg-accent-live" : `${small ? "rounded-sm" : "rounded-md"} bg-accent-danger`
            }`}
          >
            <svg className={small ? "h-2.5 w-2.5" : "h-4 w-4"} viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={isRight ? "M2.5 6.5L5 9l4.5-6" : "M3 3l6 6M9 3L3 9"} />
            </svg>
          </li>
        );
      })}
    </ul>
  );
}
