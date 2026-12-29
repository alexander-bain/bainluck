"use client";

// For someone who came from a paid ad, five cards are the day's game (#15273): how many they got,
// whether that beat random picks, and the other ten as the way onto the leaderboard.

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { stepScore } from "@/lib/guess/engine";
import { afterFiveVersion } from "@/lib/guess/versions";
import { FIVE_CARD_QUESTION_TAG, pickInWords, questionShareText } from "@/lib/guess/oneQuestion";
import { recordFunnelStep } from "@/lib/funnelCount";

import { cardMarkOutcome } from "./CardProgressMarks";
import { Header } from "./DailyHeader";
import { FirstMomentShield } from "./FirstMomentShield";
import { FiveCardAppLink } from "./FiveCardAppLink";
import { FiveCardRemindMe } from "./FiveCardRemindMe";
import { AskAFriend, questionShareUrl } from "./OneQuestion";
import { PANEL, PRIMARY } from "./playStyles";
import type { Daily } from "./useDailyGame";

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
    pack, isLegacyPack, isToday, game, coin, total, leaveRound, dayPossessive, fiveCardStreak,
  } = daily;

  const me = game.here[0];
  const { right, cards } = stepScore(pack, me, 0);
  const pureLuck = stepScore(pack, coin, 0).right;
  // Three ways on from here run at the same time (`lib/guess/versions.ts`).
  const wayOn = isToday ? afterFiveVersion(pack.id) : "a";
  const nextFew = Math.min(pack.perRound, total - cards);
  // One question is easier to send than five. It is card 1, the day's lead question, which is always
  // a tap where this screen shows (`stepIsTaps`).
  const lead = pack.cards[0];
  const leadPick = me.guesses[0] ?? null;

  return (
    <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="step-end-screen">
      {/* On a short phone both buttons have to clear the privacy banner with the score still on screen. */}
      <div className="mx-auto max-w-md space-y-3 [@media(max-height:599px)]:space-y-2" data-testid="five-card-result">
        <Header pack={pack} right="" />
        <section className={`${PANEL} space-y-2.5 text-center [@media(max-height:599px)]:pb-3`}>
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

        {/* On a short phone, card 6's question takes this line's room, so the share stays above the banner. */}
        <div className={`text-center text-sm text-text-primary${wayOn === "b" ? " [@media(max-height:599px)]:hidden" : ""}`}>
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
          {wayOn === "b" && (
            <p className="mb-2 text-center text-lg font-black leading-snug text-text-primary [@media(max-height:599px)]:mb-1 [@media(max-height:599px)]:line-clamp-2 [@media(max-height:599px)]:text-base [@media(max-height:599px)]:leading-tight" data-testid="five-card-next-question">
              {pack.cards[cards].prompt}
            </p>
          )}
          <button type="button" className={PRIMARY} onClick={leaveRound} data-testid="round-button">
            {wayOn === "b" ? `Answer card ${cards + 1}` : wayOn === "c" ? `Play ${nextFew} more` : `Play ${total - cards} more to rank`}
          </button>
          {wayOn !== "b" && (
            <p className="mt-1 text-center text-sm text-text-primary" data-testid="five-card-rank-note">
              {wayOn === "c" ? (
                <>
                  Then you get your next score.
                  <span className="[@media(max-height:599px)]:hidden"> All {total} put you on {dayPossessive} leaderboard.</span>
                </>
              ) : (
                `Finish all ${total} to get on ${dayPossessive} leaderboard.`
              )}
            </p>
          )}
        </div>

        {leadPick !== null && (
          <div className="space-y-1.5" data-testid="five-card-ask">
            <p className="text-center text-sm font-semibold leading-snug text-text-primary" data-testid="five-card-ask-line">
              On card 1 you said {pickInWords(lead, leadPick)} Would a friend agree?
            </p>
            <AskAFriend
              label="Ask a friend that one"
              text={questionShareText(lead, leadPick)}
              url={questionShareUrl(pack, leadPick, FIVE_CARD_QUESTION_TAG)}
              onSent={(method) => {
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
          </div>
        )}
        <FiveCardAppLink roundKey={pack.id} isToday={isToday} />
        <FiveCardRemindMe roundKey={pack.id} isToday={isToday} />
        </FirstMomentShield>
      </div>
    </div>
  );
}
