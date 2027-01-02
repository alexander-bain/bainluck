"use client";

// The button that locks an answer in, pinned above the tab bar and the privacy notice. A slider answers
// only through it, so on a short phone it has to be on screen together with the slider.

import type { ReactNode } from "react";

import { GAME_STICKY_CTA_CLASS } from "./playStyles";

/** `waits`: it stays in its own place under the answers, for now. */
export function PinnedLock({ children, waits = false }: { children: ReactNode; waits?: boolean }) {
  return (
    <div className={waits ? "mt-3" : GAME_STICKY_CTA_CLASS} data-testid="lock-button-sticky">
      {children}
    </div>
  );
}
