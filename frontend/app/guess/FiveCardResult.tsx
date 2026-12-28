"use client";

// Someone who came from a paid ad gets a whole result after five cards (#15273): how many they
// got, whether that beat random picks, a friend to challenge, and the other ten as a bonus.

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { stepScore } from "@/lib/guess/engine";
import { recordFunnelStep } from "@/lib/funnelCount";

import { cardMarkOutcome } from "./CardProgressMarks";
import { Header } from "./DailyHeader";
import { PANEL, QUIET } from "./playStyles";
import { ReturnForecastCard } from "./ReturnForecastCard";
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

export function fiveCardResult(daily: Daily) {
  const {
    pack, isLegacyPack, isToday, game, canShare, coin, total, leaveRound, buildChallengeShareUrl,
    shareCarriesOwnAnswers, liveReturnForecast, effectiveReturnStage, returnSelfForecast,
    chooseReturnSelfForecast, returnForecastSyncPending, retryReturnForecastSync,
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

        <div>
          <SharePanel
            message={`${shareText}\n${shareUrl}`}
            shareUrl={shareUrl}
            shareText={shareText}
            canShare={canShare}
            label="Challenge a friend"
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
          <p className="mt-1 text-center text-sm text-text-primary" data-testid="five-card-share-note">
            {shareCarriesOwnAnswers ? "They get the same cards, and see your answers after theirs." : "They get the same cards."}
          </p>
        </div>

        <div>
          <button type="button" className={`${QUIET} w-full text-base`} onClick={leaveRound} data-testid="round-button">
            Play {total - cards} bonus cards
          </button>
          <p className="mt-1 text-center text-sm text-text-primary">
            {isToday ? "Finish them to see your place on today's board." : "Finish them to see your full score."}
          </p>
        </div>

        {effectiveReturnStage === "first_session" && (
          <ReturnForecastCard
            forecast={liveReturnForecast}
            selfForecast={returnSelfForecast}
            onChooseSelf={chooseReturnSelfForecast}
            selfForecastPending={returnForecastSyncPending}
            onRetrySelfForecast={retryReturnForecastSync}
          />
        )}
      </div>
    </div>
  );
}
