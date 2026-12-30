"use client";

// The question an ad asked, before the day's cards (#15273). It looks like the ad: two bright
// halves, one tap. Its result says that it doesn't count, and the button goes on to card 1.

import { useState } from "react";

import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess, pointsFor } from "@/lib/guess/engine";
import { noteFirstDayStage } from "@/lib/guess/firstDayGroup";
import type { GamePack, VersusCard } from "@/lib/guess/types";
import { recordFunnelStep } from "@/lib/funnelCount";

import CardOneSplit from "./CardOneSplit";
import CardReveal, { VerdictCircleMark } from "./CardReveal";
import { DOTS } from "./DailyBoard";
import { FirstMomentShield } from "./FirstMomentShield";
import { AdVisitorIdentity } from "./FirstScreenHero";
import { PinnedNext } from "./PinnedNext";
import { PANEL, PRIMARY } from "./playStyles";

export function AdOpenerCard({
  card,
  pack,
  onAnswered,
  onPlay,
}: {
  card: VersusCard;
  /** Today's game, which this comes before. */
  pack: GamePack;
  onAnswered: () => void;
  onPlay: () => void;
}) {
  const [mine, setMine] = useState<number | null>(null);

  const answer = (place: number) => {
    // The first card this visitor answers, though it is none of the day's fifteen.
    noteFirstDayStage("card_1");
    recordFunnelStep("G", "first_card_answered");
    recordDailyFunnelStep("card_1_tap", { roundKey: pack.id });
    recordDailyFunnelStep("card_1", { roundKey: pack.id });
    onAnswered();
    setMine(place);
    window.scrollTo(0, 0);
  };

  if (mine === null) {
    return (
      <div className="mx-auto max-w-md space-y-2 px-1 pb-4" data-testid="ad-opener">
        <AdVisitorIdentity scoreAfter={pack.cards.length > pack.perRound ? pack.perRound + 1 : null} />
        <section className="mt-2 space-y-2">
          <h2 className="text-xl font-black leading-tight text-text-primary" data-testid="prompt">
            {card.prompt} Tap one.
          </h2>
          <CardOneSplit card={card} onAnswer={answer} />
        </section>
      </div>
    );
  }

  const right = mine === fullGuess(card);
  return (
    <div
      className="mx-auto max-w-md px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-4"
      data-testid="ad-opener-answered"
    >
      <section className={`${PANEL} space-y-3`}>
        <p
          className={`flex items-center gap-2 text-2xl font-black leading-tight ${right ? "text-kit-accent" : "text-text-primary"}`}
          role="status"
          data-testid="ad-opener-verdict"
        >
          <VerdictCircleMark outcome={right ? "right" : "wrong"} />
          {right ? "Good guess!" : "Not this time"}
        </p>
        <CardReveal
          card={card}
          slots={[{ name: "You", guess: mine, points: pointsFor(card, mine), dot: DOTS[0], house: false }]}
        />
        {card.context && (
          <p className="text-sm leading-snug text-text-secondary" data-testid="context">
            {card.context}
          </p>
        )}
        <p className="text-base font-bold text-text-primary" data-testid="ad-opener-warm-up">
          That was a warm-up. Your score starts on the next card.
        </p>
        <PinnedNext>
          <FirstMomentShield>
            <button type="button" className={`${PRIMARY} shadow-lg`} onClick={onPlay} data-testid="ad-opener-play">
              Play today&apos;s cards
            </button>
          </FirstMomentShield>
        </PinnedNext>
      </section>
    </div>
  );
}
