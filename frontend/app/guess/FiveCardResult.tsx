"use client";

// For someone who came from a paid ad, five cards are the day's game (#15273): how many they got,
// whether that beat random picks, and the other ten as the way onto the leaderboard.

import { botsPlayedLine } from "@/lib/guess/bots";
import { CROWD_CARDS } from "@/lib/guess/crowd";
import { stepScore } from "@/lib/guess/engine";

import { Header } from "./DailyHeader";
import { FirstMomentShield } from "./FirstMomentShield";
import { FiveCardAppLink } from "./FiveCardAppLink";
import { FiveCardMarks } from "./FiveCardMarks";
import { FiveCardNextBots } from "./FiveCardNextBots";
import { FiveCardRemindMe } from "./FiveCardRemindMe";
import { PANEL, PRIMARY } from "./playStyles";
import type { Daily } from "./useDailyGame";

export function pureLuckLine(mine: number, pureLuck: number): string {
  const who = "the pretend player that picks at random";
  if (mine > pureLuck) return `You beat Pure Luck, ${who}. It got ${pureLuck}.`;
  if (mine < pureLuck) return `Pure Luck, ${who}, got ${pureLuck}.`;
  return `You tied Pure Luck, ${who}.`;
}

/**
 * Nothing here asks for a share: nobody took the offer that stood under the button until December 31.
 * No "Chance you're back tomorrow" either: a percentage about the visitor reads as odds beside a score.
 * Cards 2 to 5 have already asked it.
 */
export function fiveCardResult(daily: Daily) {
  const {
    pack, isToday, game, coin, total, leaveRound, dayPossessive, fiveCardStreak, crowd, nextBots, promisedBots,
  } = daily;

  const me = game.here[0];
  const { right, cards } = stepScore(pack, me, 0);
  const pureLuck = stepScore(pack, coin, 0).right;
  const botsLine = botsPlayedLine(promisedBots, total);
  const nextFew = Math.min(pack.perRound, total - cards);

  return (
    <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="step-end-screen">
      {/* On a short phone the button has to clear the privacy banner with the score still on screen. */}
      <div className="mx-auto max-w-md space-y-3 [@media(max-height:599px)]:space-y-2" data-testid="five-card-result">
        <Header pack={pack} right="" />
        <section className={`${PANEL} space-y-2.5 text-center [@media(max-height:599px)]:pb-3`}>
          <h2 className="text-4xl font-black leading-tight text-text-primary" data-testid="five-card-score">
            You got {right} of {cards}
          </h2>
          <FiveCardMarks pack={pack} guesses={me.guesses} />
          <p className="text-base font-semibold leading-snug text-text-primary" data-testid="five-card-pure-luck">
            {pureLuckLine(right, pureLuck)}
          </p>
        </section>

        <div className="text-center text-sm text-text-primary">
          <p>
            <span className="font-semibold" data-testid="five-card-played">
              You&apos;ve played {dayPossessive} game.
            </span>{" "}
            {/* The streak arrives once the day is saved. It takes this place, so no button moves under a finger. */}
            {fiveCardStreak > 0 ? (
              <span className="font-semibold" data-testid="five-card-streak">
                {fiveCardStreak}-day streak.
              </span>
            ) : (
              <span data-testid="five-card-stop-note">You can stop here.</span>
            )}
          </p>
        </div>

        {/* A double tap on "See your score" must not press any of these. */}
        <FirstMomentShield className="space-y-3 [@media(max-height:599px)]:space-y-2">
        <div>
          <button type="button" className={PRIMARY} onClick={leaveRound} data-testid="round-button">
            Play {nextFew} more
          </button>
          {botsLine !== null ? (
            <p className="mt-1 text-center text-sm font-semibold text-text-primary" data-testid="five-card-bots">
              {botsLine}
            </p>
          ) : crowd ? (
            <p className="mt-1 text-center text-sm font-semibold text-text-primary" data-testid="five-card-next-rival">
              Can you beat the crowd? See after card {CROWD_CARDS}.
            </p>
          ) : (
            <p className="mt-1 text-center text-sm text-text-primary" data-testid="five-card-rank-note">
              Then you get your next score.
              <span className="[@media(max-height:599px)]:hidden"> All {total} put you on {dayPossessive} leaderboard.</span>
            </p>
          )}
        </div>

        <FiveCardNextBots roundKey={pack.id} isToday={isToday} names={nextBots} cards={total} />
        <FiveCardAppLink roundKey={pack.id} isToday={isToday} />
        <FiveCardRemindMe roundKey={pack.id} isToday={isToday} />
        </FirstMomentShield>
      </div>
    </div>
  );
}
