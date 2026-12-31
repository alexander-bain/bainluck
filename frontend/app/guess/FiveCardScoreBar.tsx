"use client";

// The five-card score in one slim bar above card 6, for half of the visitors from paid ads (#15273).
// The game goes straight on, and the score's own screen, with the share and the way to stop, is a
// tap away.

import { stepScore } from "@/lib/guess/engine";

import { FirstMomentShield } from "./FirstMomentShield";
import { FiveCardMarks } from "./FiveCardMarks";
import { QUIET } from "./playStyles";
import type { Daily } from "./useDailyGame";

export function FiveCardScoreBar({ daily }: { daily: Daily }) {
  const { pack, game, total, openFiveCardScore } = daily;
  const me = game.here[0];
  const { right, cards } = stepScore(pack, me, 0);
  return (
    <section
      className="flex items-center justify-between gap-2 rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 [@media(max-height:599px)]:py-1"
      aria-label="Your five-card score"
      data-testid="five-card-bar"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <p className="text-base font-black leading-tight text-text-primary" data-testid="five-card-bar-score">
            You got {right} of {cards}
          </p>
          <FiveCardMarks pack={pack} guesses={me.guesses} small />
        </div>
        <p className="mt-0.5 text-sm leading-snug text-text-primary [@media(max-height:599px)]:hidden" data-testid="five-card-bar-note">
          You can stop here, or play {Math.min(pack.perRound, total - cards)} more.
        </p>
      </div>
      {/* It comes up near where "Next card" was just tapped, so a double tap must not press it. */}
      <FirstMomentShield className="shrink-0">
        <button type="button" className={QUIET} onClick={openFiveCardScore} data-testid="five-card-bar-open">
          See score
        </button>
      </FirstMomentShield>
    </section>
  );
}
