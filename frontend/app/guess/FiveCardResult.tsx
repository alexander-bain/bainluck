"use client";

// For someone who came from a paid ad, five cards are the day's game (#15273): how many they got,
// whether that beat random picks, and the other ten as the way onto the leaderboard.

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { stepScore } from "@/lib/guess/engine";
import { recordFunnelStep } from "@/lib/funnelCount";

import { cardMarkOutcome } from "./CardProgressMarks";
import { Header } from "./DailyHeader";
import { FirstMomentShield } from "./FirstMomentShield";
import { PANEL, PRIMARY } from "./playStyles";
import { SharePanel } from "./SharePanel";
import type { Daily } from "./useDailyGame";

/** Goes on the shared link, so friends who arrive from this screen are counted on their own row. */
export const FIVE_CARD_SHARE_TAG = "five_card";

export function pureLuckLine(mine: number, pureLuck: number): string {
  const who = "the pretend player that picks at random";
  if (mine > pureLuck) return `You beat Pure Luck, ${who}. It got ${pureLuck}.`;
  if (mine < pureLuck) return `Pure Luck, ${who}, got ${pureLuck}.`;
  return `You tied Pure Luck, ${who}.`;
}

/**
 * No "Chance you're back tomorrow" here: a percentage about the visitor reads as odds beside a score.
 * Cards 2 to 5 have already asked it.
 */
export function fiveCardResult(daily: Daily) {
  const {
    pack, isLegacyPack, isToday, game, canShare, coin, total, leaveRound, buildChallengeShareUrl,
    shareCarriesOwnAnswers, dayPossessive, fiveCardStreak,
  } = daily;

  const me = game.here[0];
  const { right, cards } = stepScore(pack, me, 0);
  const pureLuck = stepScore(pack, coin, 0).right;
  const shareUrl = buildChallengeShareUrl(undefined, FIVE_CARD_SHARE_TAG);
  const shareText = `I got ${right} of ${cards} on Oddly Fun. Can you beat me?`;

  return (
    <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="step-end-screen">
      <div className="mx-auto max-w-md space-y-3" data-testid="five-card-result">
        <Header pack={pack} right="" />
        <section className={`${PANEL} space-y-2.5 text-center`}>
          <h2 className="text-4xl font-black leading-tight text-text-primary" data-testid="five-card-score">
            You got {right} of {cards}
          </h2>
          <ul className="flex justify-center gap-2" aria-label="Your five cards">
            {pack.cards.slice(0, cards).map((card, i) => {
              const isRight = cardMarkOutcome(card, me.guesses[i] ?? null) === "right";
              return (
                <li
                  key={card.id}
                  data-testid={`five-card-mark-${i + 1}`}
                  aria-label={`Card ${i + 1}: ${isRight ? "right" : "missed"}`}
                  className={`flex h-7 w-7 items-center justify-center text-white ${
                    isRight ? "rounded-full bg-accent-live" : "rounded-md bg-accent-danger"
                  }`}
                >
                  <svg className="h-4 w-4" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d={isRight ? "M2.5 6.5L5 9l4.5-6" : "M3 3l6 6M9 3L3 9"} />
                  </svg>
                </li>
              );
            })}
          </ul>
          <p className="text-base font-semibold leading-snug text-text-primary" data-testid="five-card-pure-luck">
            {pureLuckLine(right, pureLuck)}
          </p>
        </section>

        <div className="text-center text-sm text-text-primary">
          <p className="text-base font-semibold leading-snug" data-testid="five-card-played">
            You&apos;ve played {dayPossessive} game.
          </p>
          {fiveCardStreak > 0 && (
            <p className="font-semibold" data-testid="five-card-streak">
              {fiveCardStreak}-day streak on your account.
            </p>
          )}
          <p data-testid="five-card-stop-note">You can stop here.</p>
        </div>

        {/* A double tap on "See your score" must not press either of these. */}
        <FirstMomentShield className="space-y-3">
        <div>
          <button type="button" className={PRIMARY} onClick={leaveRound} data-testid="round-button">
            Play {total - cards} more to rank
          </button>
          <p className="mt-1 text-center text-sm text-text-primary" data-testid="five-card-rank-note">
            Finish all {total} to get on {dayPossessive} leaderboard.
          </p>
        </div>

        <div>
          <SharePanel
            message={`${shareText}\n${shareUrl}`}
            shareUrl={shareUrl}
            shareText={shareText}
            canShare={canShare}
            smallLink="Challenge a friend"
            testId="five-card-share"
            onShared={(method) => {
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              if (isToday) recordDailyFunnelStep("five_card_share", { roundKey: pack.id });
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "step_end",
                has_group: false,
                is_legacy_pack: isLegacyPack,
              });
            }}
          />
          {shareCarriesOwnAnswers && (
            <p className="text-center text-sm text-text-secondary" data-testid="five-card-share-note">
              They see your answers after theirs.
            </p>
          )}
        </div>
        </FirstMomentShield>
      </div>
    </div>
  );
}
