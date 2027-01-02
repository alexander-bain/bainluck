"use client";

// A friend was sent one of cards 2 to 15 (#15273). They answer it by itself, see how they compare,
// and go on to the day's game, which keeps this answer. Card 1 needs none of this: it is where the
// game opens anyway.

import { useState } from "react";

import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { fullGuess, isTap, missFor, pointsFor, startGuess } from "@/lib/guess/engine";
import { loadFriendAnswers, saveFriendAnswer } from "@/lib/guess/friendAnswers";
import {
  ONE_QUESTION_PASSED_ON_TAG,
  questionShareText,
  todaysGameAfterQuestion,
  type FriendQuestion,
} from "@/lib/guess/oneQuestion";
import { offeredRivalBoard } from "@/lib/guess/rivalBoard";
import { loadGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { recordFunnelStep } from "@/lib/funnelCount";

import CardFace from "./CardFace";
import CardReveal, { RevealVerdictBar } from "./CardReveal";
import { DOTS } from "./DailyBoard";
import { withoutMarketWord } from "./DailyCard";
import { FirstMomentShield } from "./FirstMomentShield";
import { AskAFriend, cardsToGo, FriendAsk, FriendCompare, KeepScoreButton, KeepScoreNote, questionShareUrl } from "./OneQuestion";
import { PinnedNext } from "./PinnedNext";
import { PANEL, PRIMARY } from "./playStyles";

export function FriendCard({
  pack,
  asked,
  answered = null,
  isToday,
  onPlay,
}: {
  pack: GamePack;
  asked: FriendQuestion;
  /** What they answered before the page was opened again. The first answer stands. */
  answered?: number | null;
  isToday: boolean;
  /** On to the day's game, with the answer just given. */
  onPlay: (mine: number) => void;
}) {
  const [mine, setMine] = useState<number | null>(answered);
  const card = pack.cards[asked.index];
  const isTapCard = isTap(card);
  const [draft, setDraft] = useState<number | null>(() => (isTapCard ? null : startGuess(card)));
  const context = card.context ? withoutMarketWord(card.context) : "";

  const answer = (value: number) => {
    // It is the first card this visitor answers, whatever its place in the day's fifteen.
    recordFunnelStep("G", "first_card_answered");
    recordDailyFunnelStep("card_1_tap", { roundKey: pack.id });
    recordDailyFunnelStep("card_1", { roundKey: pack.id });
    // Kept from here on: the next screen gives the answer away.
    setMine(saveFriendAnswer(pack, { index: asked.index, pick: value }));
    window.scrollTo(0, 0);
  };

  const head = (
    <div>
      <h2 className="text-xl font-black leading-tight text-text-primary" data-testid="prompt">
        {card.prompt}
      </h2>
      {card.sub && mine === null && <p className="mt-1 text-sm font-semibold text-text-secondary">{card.sub}</p>}
      {/* They have just read it over their answer, and the result needs the room. */}
      {context && mine === null && <p className="mt-1.5 text-sm leading-snug text-text-secondary">{context}</p>}
    </div>
  );

  if (mine === null) {
    return (
      <div className="mx-auto max-w-md space-y-2 px-1 pb-4" data-testid="friend-card">
        <FriendAsk card={card} pick={asked.pick} />
        <section className={`${PANEL} space-y-3`} data-testid="card" data-kind={card.kind}>
          {head}
          <CardFace
            card={card}
            value={isTapCard ? null : draft}
            onChange={isTapCard ? answer : setDraft}
          />
        </section>
        {isTapCard ? (
          <p className="text-center text-base font-bold text-text-primary">Tap your answer</p>
        ) : (
          <button
            type="button"
            className={`${PRIMARY} shadow-lg`}
            disabled={draft === null}
            onClick={() => {
              if (draft !== null) answer(draft);
            }}
            data-testid="friend-card-lock"
          >
            Lock in
          </button>
        )}
      </div>
    );
  }

  const myPoints = pointsFor(card, mine);
  const myMiss = isTapCard ? 0 : missFor(card, mine);
  const verdictOutcome = isTapCard ? (mine === fullGuess(card) ? "right" : "wrong") : myPoints >= 12 ? "right" : "wrong";
  const verdictLabel = isTapCard ? undefined : myMiss === 0 ? "Exact!" : `Off by ${myMiss}`;
  const slots = [
    { name: "You", guess: mine, points: myPoints, dot: DOTS[0], house: false },
    { name: "Your friend", guess: asked.pick, points: pointsFor(card, asked.pick), dot: DOTS[1], house: false },
  ];
  const keepsScore = isToday && offeredRivalBoard(pack.id) !== null;
  return (
    <div
      className="mx-auto max-w-md px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-4"
      data-testid="friend-card-answered"
    >
      <section className={`${PANEL} space-y-2`} data-testid="reveal" data-kind={card.kind}>
        <FriendCompare
          card={card}
          mine={mine}
          theirs={asked.pick}
          verdict={<RevealVerdictBar outcome={verdictOutcome} points={myPoints} label={verdictLabel} />}
        />
        {head}
        <CardReveal card={card} slots={slots} heading={false} />
        <PinnedNext>
          {keepsScore ? (
            <KeepScoreButton
              pack={pack}
              left={cardsToGo(pack, loadGame(pack)?.here[0]?.guesses ?? [], [...loadFriendAnswers(pack), asked])}
              onGo={() => onPlay(mine)}
              testId="friend-card-play"
            />
          ) : (
            <FirstMomentShield>
              {isToday ? (
                <button type="button" className={`${PRIMARY} shadow-lg`} onClick={() => onPlay(mine)} data-testid="friend-card-play">
                  Play today&apos;s game
                </button>
              ) : (
                <a
                  className={`${PRIMARY} flex items-center justify-center shadow-lg`}
                  href={todaysGameAfterQuestion()}
                  data-testid="todays-game-link"
                >
                  Play today&apos;s game
                </a>
              )}
            </FirstMomentShield>
          )}
        </PinnedNext>
        {keepsScore && <KeepScoreNote pack={pack} />}
        {/* A long answer can put this where an answer was just tapped, so a double tap must not press it. */}
        <FirstMomentShield>
          <AskAFriend
            label="Ask another friend"
            text={questionShareText(card, mine)}
            url={questionShareUrl(pack, mine, ONE_QUESTION_PASSED_ON_TAG, asked.index)}
            onSent={(method) => {
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              recordDailyFunnelStep("question_share", { roundKey: pack.id });
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "one_question",
                has_group: false,
                is_legacy_pack: false,
              });
            }}
          />
        </FirstMomentShield>
      </section>
    </div>
  );
}
