"use client";

import { useState } from "react";

import type { ShownChance } from "@/lib/guess/playChances";

/** Under this, a phone has no room to spare between a Daily card's sentence and its answers. */
const SHORT_SCREEN = 730;

/**
 * A signed-in player's own chance, in the server's words (#16674). Draws nothing without one.
 *
 * It says what it is a chance of first and puts the number last, small and apart from the
 * card's answers, so on a slider it cannot be taken for the number being guessed.
 *
 * `aboveAnswers` is for the Daily, where the answers and Lock in have to stay in view: on a
 * short screen it is one line, and what it is based on is read out but not drawn. The screen
 * is measured once, as the card comes up, so nothing moves when the browser's bars come and go.
 */
export default function YourChance({
  chance,
  testId,
  aboveAnswers = false,
}: {
  chance: ShownChance | null;
  testId: string;
  aboveAnswers?: boolean;
}) {
  const [oneLine] = useState(() => aboveAnswers && typeof window !== "undefined" && window.innerHeight < SHORT_SCREEN);
  if (!chance) return null;
  return (
    <div
      className={`flex items-center justify-between gap-3 rounded-xl bg-surface-elevated px-3 ${aboveAnswers ? "mt-1.5" : ""} ${oneLine ? "py-0.5" : "py-1"}`}
      data-testid={testId}
    >
      <p className="min-w-0 text-xs leading-tight text-text-secondary">
        <span className="block font-bold text-text-primary">{chance.label}</span>
        <span className={oneLine ? "sr-only" : undefined}>{chance.basis}</span>
      </p>
      <span className={`shrink-0 font-black tabular-nums text-text-primary ${oneLine ? "text-xs" : "text-base"}`}>{chance.percent}%</span>
    </div>
  );
}
