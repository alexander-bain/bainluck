"use client";

// The fifteen marks: which cards went right, which missed, and which is next.

import { fullPoints, isTap, pointsFor } from "@/lib/guess/engine";
import type { GamePack, PackCard } from "@/lib/guess/types";

/** Call 207: whether a played card counts as "right" or "missed" on the 15-mark row. */
export function cardMarkOutcome(card: PackCard, guess: number | null): "right" | "missed" {
  if (guess === null) return "missed";
  const pts = pointsFor(card, guess);
  const max = fullPoints(card);
  return (isTap(card) ? pts === max : pts >= max / 2) ? "right" : "missed";
}

/** Call 207: 15 marks in three groups of five beside where the player is in the whole game. */
export function CardProgressMarks({
  pack,
  guesses,
  currentIndex,
  currentPlayed,
  stepLabel,
  progressTestId = "progress",
}: {
  pack: GamePack;
  guesses: (number | null)[];
  currentIndex: number;
  currentPlayed: boolean;
  stepLabel: string;
  progressTestId?: string;
}) {
  const stepCount = pack.steps.length;
  const perRound = pack.perRound;
  const activeStepIdx = Math.min(Math.floor(currentIndex / perRound), stepCount - 1);
  const markBase = "flex h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 items-center justify-center";
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-x-1.5 gap-y-1 rounded-2xl border border-surface-border bg-surface-card px-2.5 py-2 min-[380px]:px-3"
      data-testid="card-progress-marks"
    >
      <div
        className="flex items-start gap-1 min-[380px]:gap-1.5"
        role="list"
        aria-label={`Progress across all ${pack.cards.length} cards`}
      >
        {Array.from({ length: stepCount }, (_, groupIdx) => {
          const start = groupIdx * perRound;
          const groupCards = pack.cards.slice(start, start + perRound);
          const isActiveStep = groupIdx === activeStepIdx;
          return (
            <div
              key={pack.steps[groupIdx]?.name ?? groupIdx}
              className="flex flex-col items-center gap-1"
              data-testid={`card-progress-group-${groupIdx + 1}`}
            >
              <div className="flex items-center gap-0.5">
                {groupCards.map((c, offset) => {
                  const idx = start + offset;
                  const played = currentPlayed ? idx <= currentIndex : idx < currentIndex;
                  const isCurrent = !currentPlayed && idx === currentIndex;
                  if (played) {
                    const outcome = cardMarkOutcome(c, guesses[idx] ?? null);
                    if (outcome === "right") {
                      return (
                        <span
                          key={c.id}
                          role="listitem"
                          data-testid={`card-progress-mark-${idx + 1}`}
                          data-state="right"
                          aria-label={`Card ${idx + 1}: right`}
                          className={`${markBase} rounded-full border border-accent-live bg-accent-live text-white`}
                        >
                          <svg className="h-2 w-2 min-[380px]:h-2.5 min-[380px]:w-2.5" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <path d="M2.5 6.5L5 9l4.5-6" />
                          </svg>
                        </span>
                      );
                    }
                    return (
                      <span
                        key={c.id}
                        role="listitem"
                        data-testid={`card-progress-mark-${idx + 1}`}
                        data-state="missed"
                        aria-label={`Card ${idx + 1}: missed`}
                        className={`${markBase} rounded-sm border border-accent-danger bg-accent-danger text-white`}
                      >
                        <svg className="h-2 w-2 min-[380px]:h-2.5 min-[380px]:w-2.5" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" aria-hidden="true">
                          <path d="M3 3l6 6M9 3L3 9" />
                        </svg>
                      </span>
                    );
                  }
                  if (isCurrent) {
                    return (
                      <span
                        key={c.id}
                        role="listitem"
                        data-testid={`card-progress-mark-${idx + 1}`}
                        data-state="current"
                        aria-label={`Card ${idx + 1}: in play`}
                        className="h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 rounded-full border-2 border-text-primary bg-surface-card"
                      />
                    );
                  }
                  return (
                    <span
                      key={c.id}
                      role="listitem"
                      data-testid={`card-progress-mark-${idx + 1}`}
                      data-state="upcoming"
                      aria-label={`Card ${idx + 1}: not played yet`}
                      className="h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 rounded-full border border-surface-border bg-surface-card"
                    />
                  );
                })}
              </div>
              <span
                data-testid={`card-progress-step-label-${groupIdx + 1}`}
                data-active={isActiveStep ? "true" : "false"}
                className={`text-xs leading-none ${isActiveStep ? "font-black text-text-primary" : "font-semibold text-text-secondary"}`}
              >
                {pack.steps[groupIdx]?.name}
              </span>
            </div>
          );
        })}
      </div>
      <span
        className="shrink-0 whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary"
        data-testid={progressTestId}
      >
        {stepLabel}
      </span>
    </div>
  );
}
