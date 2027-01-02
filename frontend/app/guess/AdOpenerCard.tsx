"use client";

// The question an ad asked, before the day's cards (#15273). It looks like the ad: two bright
// halves, one tap. Its result says that it doesn't count, and the button goes on to card 1. Beside
// that button, half of the ad's visitors can send the question to the other side of it. A friend who
// opens it answers it here too, sees how the two compare, and goes on to the same cards.

import { useState } from "react";

import {
  ASK_RIVAL_PASSED_ON_TAG,
  ASK_RIVAL_TAG,
  openerSendLabel,
  openerShareText,
  openerShareUrl,
} from "@/lib/guess/adOpener";
import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess, pointsFor } from "@/lib/guess/engine";
import { noteFirstDayStage } from "@/lib/guess/firstDayGroup";
import { comparePicks, questionShareText } from "@/lib/guess/oneQuestion";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { openerSendVersion } from "@/lib/guess/versions";
import { recordFunnelStep } from "@/lib/funnelCount";

import CardOneSplit from "./CardOneSplit";
import CardReveal, { VerdictCircleMark } from "./CardReveal";
import { DOTS } from "./DailyBoard";
import { FirstMomentShield } from "./FirstMomentShield";
import { AdVisitorIdentity } from "./FirstScreenHero";
import { FriendAsk, SendRow } from "./OneQuestion";
import { PickedInAd, QuestionAfterResult } from "./PickedInAd";
import { PinnedNext } from "./PinnedNext";
import { PANEL, PRIMARY } from "./playStyles";
import { useNudge } from "./useCardOneNudge";

export function AdOpenerCard({
  name,
  card,
  pack,
  picked = null,
  theirs = null,
  answered = null,
  onAnswered,
  onPlay,
}: {
  /** What the link calls it. */
  name: string;
  card: VersusCard;
  /** The answer of the friend who sent it. Null for the ad's own visitors. */
  theirs?: number | null;
  /** What a friend answered before the page was opened again. The first answer stands. */
  answered?: number | null;
  /** Today's game, which this comes before. */
  pack: GamePack;
  /** The side of the ad they tapped, which is their answer. It isn't counted as one given here. */
  picked?: number | null;
  onAnswered: (mine: number) => void;
  onPlay: () => void;
}) {
  const [mine, setMine] = useState<number | null>(picked ?? answered);
  const nudged = useNudge(pack.id, mine === null && theirs === null);

  const answer = (place: number) => {
    // The first card this visitor answers, though it is none of the day's fifteen.
    noteFirstDayStage("card_1");
    recordFunnelStep("G", "first_card_answered");
    recordDailyFunnelStep("card_1_tap", { roundKey: pack.id });
    recordDailyFunnelStep("card_1", { roundKey: pack.id });
    onAnswered(place);
    setMine(place);
    window.scrollTo(0, 0);
  };

  if (mine === null) {
    return (
      <div className="mx-auto max-w-md space-y-2 px-1 pb-4" data-testid="ad-opener">
        {theirs === null ? (
          <AdVisitorIdentity gameDay={pack.id} scoreAfter={pack.cards.length > pack.perRound ? pack.perRound + 1 : null} />
        ) : (
          <FriendAsk card={card} />
        )}
        <section className="mt-2 space-y-2">
          <h2 className="text-xl font-black leading-tight text-text-primary" data-testid="prompt">
            {theirs === null ? `${card.prompt} Tap one.` : card.prompt}
          </h2>
          <CardOneSplit card={card} onAnswer={answer} nudged={nudged} />
        </section>
      </div>
    );
  }

  const right = mine === fullGuess(card);
  const slots = [{ name: "You", guess: mine, points: pointsFor(card, mine), dot: DOTS[0], house: false }];
  if (theirs !== null) {
    slots.push({ name: "Your friend", guess: theirs, points: pointsFor(card, theirs), dot: DOTS[1], house: false });
  }
  const play = (
    <button type="button" className={`${PRIMARY} shadow-lg`} onClick={onPlay} data-testid="ad-opener-play">
      Play today&apos;s cards
    </button>
  );
  // Their visit starts on this screen. On a short phone the result goes above the line on what the
  // game is, as it does on card 1, so that it and the button both fit.
  const inTheAd = picked !== null ? " mt-2 [@media(max-width:767px)_and_(max-height:700px)]:order-first" : "";
  // There the button would cover what stands under the answers, so both are said above or below them.
  const underTheAnswers = picked !== null ? " [@media(max-width:767px)_and_(max-height:700px)]:hidden" : "";
  return (
    <div
      className="mx-auto flex max-w-md flex-col px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-4"
      data-testid="ad-opener-answered"
    >
      {picked !== null && <AdVisitorIdentity gameDay={pack.id} scoreAfter={pack.cards.length > pack.perRound ? pack.perRound : null} />}
      <section className={`${PANEL} space-y-3${inTheAd}${picked !== null ? " [@media(max-width:767px)_and_(max-height:700px)]:space-y-2" : ""}`}>
        <p
          className={`flex items-center gap-2 text-2xl font-black leading-tight ${right ? "text-kit-accent" : "text-text-primary"}`}
          role="status"
          data-testid="ad-opener-verdict"
        >
          <VerdictCircleMark outcome={right ? "right" : "wrong"} />
          {right ? "Good guess!" : "Not this time"}
        </p>
        {picked !== null && (
          <PickedInAd
            side={card.options[picked].short}
            next={
              pack.cards.length > pack.perRound
                ? `That was a warm-up: ${pack.perRound} guesses, then your score.`
                : "That was a warm-up. Your score starts on the next card."
            }
          />
        )}
        {theirs !== null && (
          <p className="text-base font-black text-text-primary" data-testid="friend-compare">
            {comparePicks(mine, theirs, fullGuess(card))}
          </p>
        )}
        <CardReveal card={card} slots={slots} tight={picked !== null} />
        {card.context && (
          <p className={`text-sm leading-snug text-text-secondary${underTheAnswers}`} data-testid="context">
            {card.context}
          </p>
        )}
        <p className={`text-base font-bold text-text-primary${underTheAnswers}`} data-testid="ad-opener-warm-up">
          That was a warm-up. Your score starts on the next card.
        </p>
        {theirs !== null || openerSendVersion(pack.id) === "b" ? (
          <SendRow
            next={<FirstMomentShield>{play}</FirstMomentShield>}
            label={theirs === null ? openerSendLabel(name) : "Ask another friend"}
            inTest={theirs === null}
            text={theirs === null ? openerShareText(name, card, mine) : questionShareText(card, mine)}
            url={openerShareUrl(name, mine, theirs === null ? ASK_RIVAL_TAG : ASK_RIVAL_PASSED_ON_TAG)}
            onSent={(method) => {
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              recordDailyFunnelStep("question_share", { roundKey: pack.id, versionStep: "rival_share" });
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "one_question",
                has_group: false,
                is_legacy_pack: false,
              });
            }}
          />
        ) : (
          <PinnedNext>
            <FirstMomentShield>{play}</FirstMomentShield>
          </PinnedNext>
        )}
        {picked !== null && <QuestionAfterResult prompt={card.prompt} context={card.context} />}
      </section>
    </div>
  );
}
