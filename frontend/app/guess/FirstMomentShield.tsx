"use client";

// The second half of a double tap must not press what a new screen puts under the finger.
//
// The five-card score (#15273) comes up where "See your score" was just tapped, and its own two
// buttons can land right there, more so now that a short phone's page moves to show them
// (`useAdVisitorFit.ts`). So for its first half second the screen takes no taps. Cards have had
// the same guard since the one-tap answer (`DOUBLE_TAP_MS` in `useDailyGame.ts`).

import { useState, type ReactNode } from "react";

/** How long a screen that has just come up ignores taps. The same as the guard on cards. */
export const FIRST_MOMENT_MS = 500;

export function FirstMomentShield({ children, className }: { children: ReactNode; className?: string }) {
  const [shownAt] = useState(() => Date.now());
  return (
    <div
      className={className}
      data-testid="first-moment-shield"
      onClickCapture={(event) => {
        if (Math.abs(Date.now() - shownAt) < FIRST_MOMENT_MS) {
          event.preventDefault();
          event.stopPropagation();
        }
      }}
    >
      {children}
    </div>
  );
}
