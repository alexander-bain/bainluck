"use client";

// After card 10, for ad visitors in the version with rivals (#15273): how many they got against the
// average of everyone who got that far, and the last five as the way onto the leaderboard.

import { crowdAverageLine, crowdVerdict, rightOfFirstTen, type Crowd } from "@/lib/guess/crowd";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";

import { CardProgressMarks } from "./CardProgressMarks";
import { Header } from "./DailyHeader";
import { FirstMomentShield } from "./FirstMomentShield";
import { NextGameBots } from "./NextGameBots";
import { PANEL, PRIMARY } from "./playStyles";
import type { Daily } from "./useDailyGame";

/** The crowd and this player's score, on the stop after card 10 of a game that has both. */
export function crowdToShow(daily: Daily): { crowd: Crowd; right: number } | null {
  const { crowd, pack, game } = daily;
  if (!crowd || game.index !== 9) return null;
  const right = rightOfFirstTen(pack, game.here[0]?.guesses ?? []);
  return right === null ? null : { crowd, right };
}

export function CrowdResult({ daily, crowd, right }: { daily: Daily; crowd: Crowd; right: number }) {
  const { pack, isToday, game, total, step, leaveRound, dayPossessive, bots, nextBots } = daily;
  const played = game.index + 1;
  return (
    <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="step-end-screen">
      <div className="mx-auto max-w-md space-y-3" data-testid="crowd-result">
        <Header pack={pack} right="" />
        <CardProgressMarks
          pack={pack}
          guesses={game.here[0].guesses}
          currentIndex={game.index}
          currentPlayed={true}
          stepLabel={`${played} of ${total}`}
          progressTestId="marks-progress"
        />
        <section className={`${PANEL} space-y-2 text-center`}>
          <h2 className="text-4xl font-black leading-tight text-text-primary" data-testid="crowd-score">
            You got {right} of {played}
          </h2>
          <p className="text-lg font-black leading-snug text-text-primary" data-testid="crowd-verdict">
            {crowdVerdict(right, crowd)}
          </p>
          <p className="text-base font-semibold leading-snug text-text-primary" data-testid="crowd-average">
            {crowdAverageLine(right, crowd)}
          </p>
        </section>
        {/* A double tap on the button that opened this must not press the next one. */}
        <FirstMomentShield>
          <button type="button" className={PRIMARY} onClick={leaveRound} data-testid="round-button">
            Play {total - played} more
          </button>
          {bots.length > 0 && (
            <p className="mt-1 text-center text-sm font-semibold text-text-primary" data-testid="crowd-next-rival">
              Can you beat {bots.length === 1 ? bots[0].name : "the AI bots"}? See after card {total}.
            </p>
          )}
          <p className="mt-1 text-center text-sm text-text-primary" data-testid="crowd-rank-note">
            All {total} put you on {dayPossessive} leaderboard.
          </p>
          <p className="mt-2 text-center text-sm text-text-secondary" data-testid="next-round-instruction">
            {formatNextRoundInstruction(pack.steps[step + 1])}
          </p>
          <NextGameBots roundKey={pack.id} isToday={isToday} names={nextBots} cards={total} />
        </FirstMomentShield>
      </div>
    </div>
  );
}
