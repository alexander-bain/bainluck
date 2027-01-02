"use client";

import {
  fullPoints,
  guessLabel,
  fullGuess,
  hasTwoAnswers,
  isTap,
  isValidGuess,
  joinNames,
  kindLabel,
  missFor,
  pointsFor,
  tapNote,
} from "@/lib/guess/engine";
import type { RoastFaceVote } from "@/lib/guess/api";
import { recordDailyFunnelStep } from "@/lib/guess/dailyFunnelAttribution";
import { shareMessage } from "@/lib/guess/link";
import { offeredRivalBoard } from "@/lib/guess/rivalBoard";
import { hasShortQuestion } from "@/lib/guess/shortQuestion";
import { dareMoment, isSurprise } from "@/lib/guess/surprise";
import { AD_DARE_TEST, adDareVersion, cardOneVersion, cardOneWords, surpriseSendVersion } from "@/lib/guess/versions";
import {
  CARD_SURPRISE_TAG,
  comparePicks,
  DARE_AD_TAG,
  DARE_TAG,
  ONE_QUESTION_PASSED_ON_TAG,
  ONE_QUESTION_TAG,
  questionShareText,
  todaysGameAfterQuestion,
} from "@/lib/guess/oneQuestion";
import { trackGuessLinkShare } from "@/lib/guess/analytics";
import { recordFunnelStep } from "@/lib/funnelCount";

import { BoardErrorBanner } from "./BoardErrors";
import CardFace, { tintFor } from "./CardFace";
import CardOneSplit from "./CardOneSplit";
import type { CloverPick } from "./useCloverFirst";
import { cardMarkOutcome, CardProgressMarks } from "./CardProgressMarks";
import CardRatingBar from "./CardRatingBar";
import CardReveal, { RevealVerdictBar, type RevealSlot } from "./CardReveal";
import { DOTS, GameBoardWithGraphs, HOUSE_DOT } from "./DailyBoard";
import { FirstMomentShield } from "./FirstMomentShield";
import { FiveCardScoreBar } from "./FiveCardScoreBar";
import { AdVisitorIdentity } from "./FirstScreenHero";
import {
  AskAFriend,
  cardsToGo,
  CountSurprise,
  DARE_LABEL,
  dareSending,
  FriendAsk,
  FriendCompare,
  KeepScoreButton,
  KeepScoreNote,
  questionShareUrl,
  SendRow,
} from "./OneQuestion";
import { PANEL, PRIMARY } from "./playStyles";
import { PickedInAd, QuestionAfterResult } from "./PickedInAd";
import { PinnedLock } from "./PinnedLock";
import { PinnedNext } from "./PinnedNext";
import PureLuckFace from "./PureLuckFace";
import { ReturnForecastCard } from "./ReturnForecastCard";
import { SendTodaysGame } from "./SharePanel";
import type { Daily } from "./useDailyGame";
import YourChance from "./YourChance";

const FACES: { emoji: string; label: string; vote: RoastFaceVote }[] = [
  { emoji: "😐", label: "No", vote: "no" },
  { emoji: "🙂", label: "Okay", vote: "okay" },
  { emoji: "😄", label: "Good", vote: "good" },
  { emoji: "😂", label: "Funny", vote: "funny" },
  { emoji: "💀", label: "Too good", vote: "too_good" },
];

export function formatBetCheckReply(
  answer: "yes" | "no",
  betCheckYesPct?: number | null,
): string {
  if (answer === "yes") {
    const yesPct =
      typeof betCheckYesPct === "number" &&
      Number.isInteger(betCheckYesPct) &&
      betCheckYesPct >= 10 &&
      betCheckYesPct <= 100
        ? betCheckYesPct
        : null;
    if (yesPct !== null) {
      return `Many people say yes (${yesPct}% so far). Nope: nothing to bet, nothing to buy. You just guess.`;
    }
    return "Nope: nothing to bet, nothing to buy. You just guess.";
  }
  return "Right: nothing to bet, nothing to buy. You just guess.";
}

// "This market" on the first card made people think of a prediction market. Only words that
// point at the card's own market change, so "the stock market" and "market value" stay.
const OWN_MARKET: [RegExp, string][] = [
  [/\bin (this|that|the same) market\b(?! (?:cap|share|value|price))/gi, "in $1 group"],
  [/\b(this|that) market\b(?! (?:cap|share|value|price))/gi, "$1 card"],
  [/\b(each|either) market\b(?! (?:cap|share|value|price))/gi, "$1 one"],
  [/\b(both|these|those) markets\b/gi, "$1"],
];

export function withoutMarketWord(text: string): string {
  return OWN_MARKET.reduce((words, [found, instead]) => words.replace(found, instead), text);
}

// "The Grammy host market closes March 31" made people think of a prediction market too. It needs a
// date after it, and a market people trade in (stock, housing) keeps its name. On card 1, for everyone (ruling 923).
const CLOSING_MARKET =
  /\b([\w'-]+ )?market (closes|ends|settles|resolves)(?= (?:on |by |in )?(?:January|February|March|April|May|June|July|August|September|October|November|December|\d{4})\b)/gi;
const TRADED_MARKET = /^(?:stock|share|bond|housing|jobs?|labor|crypto|oil|gold|futures|options|prediction|betting) $/i;

export function withoutClosingMarket(text: string): string {
  return text.replace(CLOSING_MARKET, (found, before = "", closes) =>
    TRADED_MARKET.test(before) ? found : `${before}guess ${closes}`);
}

/**
 * A card to answer, and the same card once it is answered. `nudged`: an ad visitor has looked at
 * card 1 for a while with no tap (`useCardOneNudge.ts`). `cloverPick`: the clover picked first on that
 * card (`useCloverFirst.tsx`).
 */
export function dailyCard(daily: Daily, nudged = false, cloverPick: CloverPick | null = null) {
  const {
    pack, isLegacyPack, isToday, betCheckYesPct, isDesktop, game, canShare, groupCode, boardError,
    returnSelfForecast, dayPossessive, total, returnForecastSyncPending, betCheckUp, adGame, adScoreAfterFive, adFiveCards, adScoreInBar, adScoreBarUp, betCheckAnswer,
    boardGraphsOpen, setBoardGraphsOpen, handleBetCheck, browserSaved, liveReturnForecast,
    effectiveReturnStage, chooseReturnSelfForecast, retryReturnForecastSync, loadBoard, leaveFailedGroup,
    card, step, ownEntryIdSet, visiblePeople, coinOn, board, done, dotOf, boardSkills, rows, line, draft,
    setDraft, ready, answersInOneTap, answerInOneTap, myChance, lockIn, submitRating, next, shareCarriesOwnAnswers, url,
  } = daily;

  const tint = tintFor(card.topic);
  // Someone who came from an ad, or for one question a friend sent, has not seen the first screen.
  const { friendPick, friendGame, pickedInAd } = daily;
  // What a friend's link asked them. An answer given in an ad came from no friend.
  const kept = daily.kept.filter((answer) => !(pickedInAd && answer.index === 0));
  const opensOnCard = adGame || friendGame;
  const adFirstCard = game.index === 0 && opensOnCard;
  const askedPick = game.index === 0 ? friendPick : null;
  // They tapped a side of the ad, so this page opens on the result.
  const adAnswered = adFirstCard && adGame && pickedInAd;
  // Four versions of an ad visitor's card 1 run at the same time (`lib/guess/versions.ts`).
  const inCardOneTests = adFirstCard && adGame && askedPick === null && answersInOneTap;
  const look = inCardOneTests && hasTwoAnswers(card) ? cardOneVersion(pack.id) : "a";
  // On any of the four, half see the question by its short name, with its full words small under it.
  const shortWords = inCardOneTests && hasTwoAnswers(card) && hasShortQuestion(card) && cardOneWords(pack.id) === "b";
  const splitScreen = look === "c" || look === "d";
  // The clover only plays against one or two people, and its line counts the cards to the score.
  const cloverOnCard = look === "d" && coinOn && adScoreAfterFive;
  const question = splitScreen ? `${card.prompt.trim().replace(/([^.?!])$/, "$1.")} Tap one.` : card.prompt;
  // Of two things to choose between, each answer carries its own short name, and the question stays.
  const shortHead = shortWords && card.kind === "side";
  const firstCardContext = game.index === 0 ? withoutMarketWord(card.context) : card.context;
  const context = game.index === 0 ? withoutClosingMarket(firstCardContext) : firstCardContext;
  // The play screen has to fit a phone with the answer in view above the Lock in
  // button, so the head is kept short: tags, the place in the step, the sentence.
  const cardHead = (answered: boolean, withContext = true) => (
    <div>
      {!answered && look === "a" && (
        <div
          className={`mb-2 flex flex-wrap items-center gap-1.5${adFirstCard || adScoreBarUp ? " [@media(max-height:599px)]:hidden" : ""}`}
          data-testid="card-head-row"
        >
          <span className="shrink-0 whitespace-nowrap rounded-full bg-text-primary px-2.5 py-1 text-xs font-black uppercase tracking-wide text-white">
            {kindLabel(card)}
          </span>
          <span
            className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-black uppercase tracking-wide ${tint.chip}`}
            data-testid="card-topic-chip"
          >
            {card.topic}
          </span>
        </div>
      )}
      <h2
        className={`font-black leading-tight text-text-primary ${answered ? "text-lg" : !shortHead && card.prompt.length > 36 ? "text-xl" : "text-2xl"}`}
        data-testid="prompt"
      >
        {answered ? card.prompt : shortHead ? card.short : question}
      </h2>
      {shortHead && !answered && (
        <p className="mt-1 text-sm font-semibold leading-snug text-text-secondary" data-testid="full-words">
          {question}
        </p>
      )}
      {card.sub && !answered && <p className="mt-1 text-sm font-semibold text-text-secondary">{card.sub}</p>}
      {context && withContext && (answered || look === "a") && (
        <p className="mt-1.5 text-sm leading-snug text-text-secondary" data-testid="context">
          {context}
        </p>
      )}
      <YourChance chance={myChance} testId="personal-hit-chance" aboveAnswers />
    </div>
  );

  const pureLuckIntro = (
    <p className="flex items-center gap-2 text-sm font-normal text-text-primary" data-testid="pure-luck-intro">
      <PureLuckFace pose="idle" size={40} />
      <span>
        {opensOnCard
          ? "Pure Luck is a pretend player that picks at random. Try to beat its score."
          : "You're up against Pure Luck, which picks at random. Beat it."}
      </span>
    </p>
  );

  // The board and its marks, over a card that has been answered.
  const aboveReveal = (
    <>
      <GameBoardWithGraphs
        rows={rows}
        pack={pack}
        people={visiblePeople}
        board={board}
        done={done}
        canToggle={game.index > 0}
        open={boardGraphsOpen}
        onToggle={() => setBoardGraphsOpen((open) => !open)}
        ownEntryIdSet={ownEntryIdSet}
        boardSkills={boardSkills}
      />
      <CardProgressMarks
        pack={pack}
        guesses={game.here[0]?.guesses ?? []}
        currentIndex={game.index}
        currentPlayed={true}
        stepLabel={`${game.index + 1} of ${total}`}
      />
      {/* An ad visitor's one tap skips past the line under card 1, so Pure Luck is explained beside its first score. */}
      {adFirstCard && coinOn && askedPick === null && (
        <div className="rounded-2xl border-2 border-surface-border bg-surface-card px-4 py-3">{pureLuckIntro}</div>
      )}
    </>
  );

  if (game.phase === "play") {
    if (betCheckUp) {
      return (
        <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="bet-check-screen">
          <div className="mx-auto max-w-md pt-6">
            <section className="rounded-3xl border-2 border-surface-border bg-surface-card p-5 space-y-4 shadow-sm" data-testid="bet-check-gate">
              <h2 className="text-xl font-semibold leading-snug text-text-primary">
                Quick one before you start: can you <strong className="font-black">bet</strong> on anything here?
              </h2>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => handleBetCheck("yes")}
                  data-testid="bet-check-yes"
                  className="min-h-[54px] w-full rounded-2xl border-2 border-surface-border bg-surface-elevated text-base font-black text-text-primary transition-transform active:scale-95"
                >
                  Yes
                </button>
                <button
                  type="button"
                  onClick={() => handleBetCheck("no")}
                  data-testid="bet-check-no"
                  className="min-h-[54px] w-full rounded-2xl border-2 border-surface-border bg-surface-elevated text-base font-black text-text-primary transition-transform active:scale-95"
                >
                  No
                </button>
              </div>
            </section>
          </div>
        </div>
      );
    }
    const who = game.here[game.turn];
    const earlier = visiblePeople.filter((p) => p.from !== "here" && p.guesses[game.index] !== null).map((p) => p.name);
    // A tap card has nothing to lock in until something is tapped.
    const action = ready ? `lock in ${guessLabel(card, draft)}` : "tap your answer";
    const lockLabel = game.here.length > 1 ? `${who.name}: ${action}` : `${action.charAt(0).toUpperCase()}${action.slice(1)}`;
    // An ad visitor's first card has only what this is above it, and the button stays under the
    // answers until one is tapped, so a short phone shows them both.
    const answersFirst = adFirstCard;
    // Everyone else is asked before card 1. An ad visitor is told, on card 2.
    // The note pushes the answers down, so there too the button waits under them until one is tapped.
    const tellNoBetting = game.index === 1 && opensOnCard;
    const aroundCard = (
      <>
        <GameBoardWithGraphs
          rows={rows}
          pack={pack}
          people={visiblePeople}
          board={board}
          done={done}
          canToggle={game.index > 0}
          open={boardGraphsOpen}
          onToggle={() => setBoardGraphsOpen((open) => !open)}
          ownEntryIdSet={ownEntryIdSet}
          boardSkills={boardSkills}
        />
        <CardProgressMarks
          pack={pack}
          guesses={game.here[0]?.guesses ?? []}
          currentIndex={game.index}
          currentPlayed={false}
          stepLabel={`${game.index + 1} of ${total}`}
        />
        {(tellNoBetting || (game.index === 0 && (betCheckAnswer !== null || coinOn))) && (
          <div
            className="rounded-2xl border-2 border-surface-border bg-surface-card px-4 py-3 space-y-1"
            data-testid="card1-intro-box"
          >
            {tellNoBetting && (
              <p className="text-base font-bold text-text-primary" data-testid="no-betting-note">
                There&apos;s no betting here: nothing to bet, nothing to buy. You just guess.
              </p>
            )}
            {game.index === 0 && betCheckAnswer !== null && (
              <p
                className="text-base font-bold text-text-primary"
                data-testid="bet-check-reply"
              >
                {formatBetCheckReply(betCheckAnswer, betCheckYesPct)}
              </p>
            )}
            {game.index === 0 && coinOn && pureLuckIntro}
          </div>
        )}
      </>
    );
    return (
      <div className="px-1 pb-4">
        <div className="mx-auto max-w-md space-y-2">
          {boardError && (
            <BoardErrorBanner
              error={boardError}
              canRetry={Boolean(groupCode) && boardError.canRetry}
              onRetry={() => {
                if (groupCode) void loadBoard(groupCode);
              }}
              onLeaveGroup={leaveFailedGroup}
            />
          )}
          {askedPick !== null ? (
            <FriendAsk card={card} />
          ) : answersFirst ? (
            <AdVisitorIdentity gameDay={adGame ? pack.id : null} scoreAfter={adScoreAfterFive ? pack.perRound : null} clover={cloverOnCard} />
          ) : adScoreBarUp ? (
            // The score in place of the board and the marks, which say the same thing in more room.
            <FiveCardScoreBar daily={daily} />
          ) : (
            aroundCard
          )}
          <section className={splitScreen ? "mt-2 space-y-2" : `${PANEL} mt-2 space-y-3`} data-testid="card" data-kind={card.kind} data-flavor={card.flavor}>
            {game.index === 0 && game.here.length >= 2 && (
              <p className="rounded-2xl bg-surface-elevated px-3 py-2 text-sm font-bold text-text-primary" data-testid="pass-phone-notice">
                {isDesktop
                  ? `Take turns: ${game.here[0].name} goes first, then ${game.here[1].name}.`
                  : `Pass the phone: ${game.here[0].name} goes first, then ${game.here[1].name}.`}
              </p>
            )}
            {cardHead(false)}
            {cloverPick && <p className="sr-only" role="status" data-testid="clover-said">{cloverPick.said}</p>}
            {splitScreen && hasTwoAnswers(card) ? (
              <CardOneSplit card={card} onAnswer={answerInOneTap} clover={cloverOnCard} short={shortWords} nudged={nudged} cloverPick={cloverPick} />
            ) : (
              <CardFace key={`${card.id}:${game.turn}`} card={card} value={draft} onChange={answersInOneTap ? answerInOneTap : setDraft} big={look === "b"} short={shortWords} nudged={nudged} cloverPick={cloverPick} />
            )}
          </section>
          {splitScreen ? null : answersInOneTap ? (
            <p className="mt-3 text-center text-base font-bold text-text-primary" data-testid="one-tap-hint">
              Tap your answer
            </p>
          ) : (
            <PinnedLock waits={(answersFirst || tellNoBetting) && !ready}>
              <button
                type="button"
                className={`${PRIMARY} flex items-center justify-center gap-2 shadow-lg`}
                onClick={lockIn}
                disabled={!ready}
                data-testid="lock-button"
              >
                {game.here.length > 1 && <span className={`h-3 w-3 shrink-0 rounded-full border-2 border-white ${dotOf(who.name)}`} aria-hidden="true" />}
                <span data-testid="lock-label">{lockLabel}</span>
              </button>
            </PinnedLock>
          )}
          {earlier.length > 0 && (
            <p className="mt-3 text-center text-sm text-text-secondary">
              {joinNames(earlier)} played this card earlier. You see {earlier.length === 1 ? "that guess" : "those guesses"} after you lock in.
            </p>
          )}
          {answersFirst && aroundCard}
          {/* A percentage about the visitor reads as odds before they know what this is. */}
          {!isLegacyPack && !adFirstCard && effectiveReturnStage === "first_session" && (
            <ReturnForecastCard
              forecast={liveReturnForecast}
              selfForecast={returnSelfForecast}
              onChooseSelf={chooseReturnSelfForecast}
              selfForecastPending={returnForecastSyncPending}
              onRetrySelfForecast={retryReturnForecastSync}
              className={`${PANEL} mt-2`}
            />
          )}
        </div>
      </div>
    );
  }

  if (game.phase === "reveal") {
    const slots: RevealSlot[] = board
      .filter((entry) => entry.guesses[game.index] !== null)
      .map((entry): RevealSlot => ({
        name: entry.name,
        guess: entry.guesses[game.index] as number,
        points: pointsFor(card, entry.guesses[game.index]),
        dot: entry.from === "house" ? HOUSE_DOT : dotOf(entry.name),
        house: entry.from === "house",
        pureLuckPose:
          entry.from === "house"
            ? cardMarkOutcome(card, entry.guesses[game.index] ?? null) === "right"
              ? "right"
              : "wrong"
            : undefined,
      }))
      .concat(
        askedPick === null
          ? []
          : [{ name: "Your friend", guess: askedPick, points: pointsFor(card, askedPick), dot: DOTS[1], house: false }],
      )
      .sort((a, b) => b.points - a.points);
    // The question was from an earlier day, so what comes next is today's game, not the rest of that one.
    const onToToday = askedPick !== null && !isToday;
    const lastOfGame = game.index + 1 >= total;
    const lastOfRound = (game.index + 1) % pack.perRound === 0;
    const nextWord = lastOfGame ? `See ${dayPossessive} result` : adFiveCards ? (adScoreInBar ? "Next card" : "See your score") : lastOfRound ? `See how ${pack.steps[step].name} went` : "Next card";
    const answered = visiblePeople.filter((p) => p.guesses[game.index] !== null);
    const note = isTap(card)
      ? tapNote(
          answered.map((p) => p.name),
          answered.map((p) => pointsFor(card, p.guesses[game.index]) === fullPoints(card)),
        )
      : "";
    const selfEntry = game.here[0];
    const selfGuess = selfEntry?.guesses[game.index] ?? null;
    const selfVerdictOutcome = cardMarkOutcome(card, selfGuess) === "right" ? "right" : "wrong";
    const selfVerdictPoints = pointsFor(card, selfGuess);
    const selfVerdictMiss =
      card.kind === "chance" && isValidGuess(card, selfGuess) ? missFor(card, selfGuess) : null;
    const selfVerdictMissLabel =
      selfVerdictMiss === null || selfVerdictMiss === 0
        ? undefined
        : selfVerdictMiss === 1
          ? "1 point away."
          : `${selfVerdictMiss} points away.`;
    const keptHere =
      game.here.length === 1 && kept.some((answer) => answer.index === game.index && answer.pick === selfGuess);
    const canSendCard = !isLegacyPack && !groupCode && game.here.length === 1 && isTap(card) && selfGuess !== null;
    const cardSent = (method: "native_share" | "copy") => {
      recordFunnelStep("G", "invite_sent", { flushImmediately: true });
      recordDailyFunnelStep("question_share", { roundKey: pack.id });
      trackGuessLinkShare({
        guess_day: pack.id,
        share_method: method,
        share_surface: "one_question",
        has_group: false,
        is_legacy_pack: false,
      });
    };
    // The offer stands until they take it, also when they come back to card 1's answer after a reload.
    const keepsScoreOn =
      friendGame && !adGame && game.index === 0 && game.here.length === 1 && isToday && !isLegacyPack && !groupCode
        ? offeredRivalBoard(pack.id)
        : null;
    const keepsScore = keepsScoreOn !== null;
    // How a card goes out from here when its sender isn't from an ad. Card 1 can be sent after any answer,
    // so its link is the same after each: one tag, and a board every time. Otherwise the link would say
    // whether the sender got it right.
    const sending = (pick: number, tag: string) =>
      dareSending(pack, { index: game.index, pick }, game.index === 0 ? ONE_QUESTION_TAG : tag, isToday);
    // An answer that shocked the player, or a bold call that came off, on any of the fifteen. It is the
    // one thing to send on this screen, so it takes the place of the milder offers below. A card that a
    // friend sent was offered beside how the two compared. Somebody from an ad never gets it on the
    // first five cards, where what they can send is another test. From card 6 on, half of them do.
    const moment =
      (!adGame || (isToday && game.index >= pack.perRound)) && !isLegacyPack && !groupCode && game.here.length === 1 && askedPick === null && !keepsScore && !keptHere
        ? dareMoment(card, selfGuess)
        : null;
    const adMoment = adGame && moment !== null;
    const dare =
      moment === null || selfGuess === null
        ? null
        : !adGame
          ? sending(selfGuess, DARE_TAG)
          : adDareVersion(pack.id) === "b"
            ? dareSending(pack, { index: game.index, pick: selfGuess }, DARE_AD_TAG, isToday, AD_DARE_TEST)
            : null;
    // An answer on the way to the score that surprised someone who came from an ad or from a friend.
    // A card that a friend sent has its own button, beside how the two compared.
    const surprised =
      dare === null && canSendCard && opensOnCard && game.index < pack.perRound && askedPick === null && !keepsScore && !keptHere && isSurprise(card, selfGuess);
    const sendSurprise = surprised && (!adGame || surpriseSendVersion(pack.id) === "b");
    // The day's lead question is the one worth sending by itself. A friend who was sent it gets this
    // under the answer, and can pass it on (#15273).
    // Not someone from an ad: none of them ever sent it, so they get the next card alone.
    const sendCardOne =
      game.index === 0 && canSendCard && dare === null && !sendSurprise && (!adGame || askedPick !== null) &&
      (askedPick === null ? (
        <AskAFriend {...sending(selfGuess, ONE_QUESTION_TAG)} />
      ) : (
        <AskAFriend
          label="Ask another friend"
          text={questionShareText(card, selfGuess)}
          url={questionShareUrl(pack, selfGuess, ONE_QUESTION_PASSED_ON_TAG)}
          onSent={cardSent}
        />
      ));
    // A game that began at an ad keeps the screen it has, also when a friend's link found it on card 1.
    const friendScreen = askedPick !== null && selfGuess !== null && !adGame;
    // Someone who opened on a card usually has the privacy notice up for the whole game, and a dare puts a
    // second button in the row. On a short phone that answer goes above the scores and marks, so its
    // percentage and the buttons all fit.
    const answerFirst = opensOnCard || dare !== null ? " [@media(max-width:767px)_and_(max-height:700px)]:order-first" : "";
    // A dare and a friend's comparison have more to say than other answers, and on a short phone the
    // percentages and the button under them still have to be on screen together.
    const tighter = dare !== null || friendScreen;
    const verdictBar = (
      <RevealVerdictBar outcome={selfVerdictOutcome} points={selfVerdictPoints} label={adAnswered ? note : selfVerdictMissLabel} />
    );
    const nextButton = (
      <button type="button" className={`${PRIMARY} ${dare === null ? "" : "leading-tight "}shadow-lg`} onClick={() => next(0)} data-testid="next-button">
        {nextWord}
      </button>
    );
    return (
      <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-4">
        <div className={`mx-auto max-w-md ${answerFirst ? "flex flex-col gap-2" : "space-y-2"}`}>
          {boardError && (
            <BoardErrorBanner
              error={boardError}
              canRetry={Boolean(groupCode) && boardError.canRetry}
              onRetry={() => {
                if (groupCode) void loadBoard(groupCode);
              }}
              onLeaveGroup={leaveFailedGroup}
            />
          )}
          {adAnswered ? (
            <AdVisitorIdentity gameDay={pack.id} scoreAfter={adScoreAfterFive ? pack.perRound : null} answered={1} />
          ) : (
            aboveReveal
          )}
          <section className={`${PANEL} ${tighter ? "space-y-2" : "space-y-3"}${answerFirst}${adAnswered ? " [@media(max-width:767px)_and_(max-height:700px)]:space-y-2" : ""}`} data-testid="reveal" data-kind={card.kind} data-flavor={card.flavor}>
            {keptHere && (
              <p className="text-sm font-semibold text-text-primary" data-testid="kept-answer-note">
                You already answered this one, from your friend&apos;s link.
              </p>
            )}
            {/* Nothing was tapped here, so on a short phone the words must be up top too. */}
            {friendScreen ? (
              <FriendCompare card={card} mine={selfGuess} theirs={askedPick} verdict={verdictBar} />
            ) : (
              verdictBar
            )}
            {adAnswered && selfGuess !== null && (
              <PickedInAd
                side={guessLabel(card, selfGuess)}
                next={adScoreAfterFive ? `${pack.perRound - 1} more guesses, then your score.` : null}
              />
            )}
            {askedPick !== null && selfGuess !== null && adGame && (
              <div className="space-y-2" data-testid="friend-pass-on">
                <p className="text-center text-base font-black text-text-primary" data-testid="friend-compare">
                  {comparePicks(selfGuess, askedPick, fullGuess(card))}
                </p>
                {/* It comes up where an answer was just tapped, so a double tap must not press it. */}
                <FirstMomentShield>{sendCardOne}</FirstMomentShield>
              </div>
            )}
            {adAnswered ? <div className="[@media(max-width:767px)_and_(max-height:700px)]:hidden">{cardHead(true)}</div> : cardHead(true, !friendScreen)}
            <CardReveal card={card} slots={slots} tight={adAnswered} heading={!friendScreen} compact={tighter} />
            {note && askedPick === null && !adAnswered && dare === null && (
              <p className="text-center text-base font-black text-text-primary" data-testid="tap-note">
                {sendSurprise ? `${note} Would a friend get it?` : note}
              </p>
            )}
            {/* A tap card's answer already shows who tapped what, so the chips are for sliders. */}
            <ul className={isTap(card) ? "hidden" : "flex flex-wrap gap-1.5"} data-testid="slots">
              {slots.map((slot) => (
                <li key={slot.name} className="flex items-center gap-1.5 rounded-full bg-surface-elevated py-1 pl-2 pr-2.5 text-sm">
                  <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${slot.dot}`} aria-hidden="true" />
                  <span className="font-black text-text-primary">{slot.name}</span>
                  <span className="text-text-secondary">{guessLabel(card, slot.guess)}</span>
                  <span className="font-black tabular-nums text-text-primary">+{slot.points}</span>
                </li>
              ))}
            </ul>
            {line && (
              <p className="rounded-2xl bg-text-primary px-4 py-3 text-base font-bold leading-snug text-white" data-testid="line" data-rule={line.rule}>
                {line.text}
              </p>
            )}
            {surprised && adGame && <CountSurprise round={pack.id} />}
            {adMoment && <CountSurprise round={pack.id} test={AD_DARE_TEST} />}
            {dare ? (
              <SendRow next={nextButton} label={DARE_LABEL} twoLines {...dare} />
            ) : sendSurprise ? (
              adGame ? (
                <SendRow
                  next={nextButton}
                  inTest
                  text={questionShareText(card, selfGuess)}
                  url={questionShareUrl(pack, selfGuess, CARD_SURPRISE_TAG, game.index)}
                  onSent={cardSent}
                />
              ) : (
                <SendRow next={nextButton} {...sending(selfGuess, ONE_QUESTION_PASSED_ON_TAG)} />
              )
            ) : (
              <PinnedNext testId="next-button-sticky">
                {onToToday ? (
                  <a className={`${PRIMARY} flex items-center justify-center shadow-lg`} href={todaysGameAfterQuestion()} data-testid="todays-game-link">
                    Play today&apos;s game
                  </a>
                ) : keepsScoreOn !== null ? (
                  <KeepScoreButton
                    board={{ day: pack.id, code: keepsScoreOn }}
                    left={cardsToGo(pack, selfEntry.guesses, daily.kept)}
                    onGo={() => next(0)}
                    testId="next-button"
                  />
                ) : (
                  nextButton
                )}
              </PinnedNext>
            )}
            {keepsScore && <KeepScoreNote pack={pack} />}
            {adAnswered && <QuestionAfterResult prompt={card.prompt} context={context} />}
            {askedPick === null && sendCardOne}
            {/* A long answer can put this where an answer was just tapped, so a double tap must not press it. */}
            {friendScreen && <FirstMomentShield>{sendCardOne}</FirstMomentShield>}
            <CardRatingBar day={pack.id} cardId={card.id} skipNetwork={isLegacyPack} />
            {!isLegacyPack && browserSaved && game.index === 0 && (
              <p className="text-center text-sm text-text-primary" data-testid="in-progress-browser-save-note">
                Your answers are saved in this browser. Come back here to finish.
              </p>
            )}
            {line && (
              <div>
                <div className="mb-1.5 text-center text-sm font-bold text-text-primary">How was that line?</div>
                <div className="grid grid-cols-5 gap-1">
                  {FACES.map((face, i) => (
                    <button
                      key={face.label}
                      type="button"
                      onClick={() => {
                        submitRating(card.id, "roast", face.vote);
                        next(i + 1);
                      }}
                      data-testid={`rate-${i + 1}`}
                      className="flex min-h-[60px] min-w-0 flex-col items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-card px-0.5 py-1.5 active:scale-95"
                    >
                      <span className="text-2xl" aria-hidden="true">
                        {face.emoji}
                      </span>
                      <span className="whitespace-nowrap text-xs font-bold leading-tight tracking-tight text-text-primary">{face.label}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            <SendTodaysGame
              message={shareMessage([], 0, url)}
              shareUrl={url}
              dayPossessive={dayPossessive}
              shareText={isToday ? "Think you can beat Pure Luck today?" : `Think you can beat Pure Luck on ${dayPossessive} game?`}
              canShare={canShare}
              carriesOwnAnswers={shareCarriesOwnAnswers}
              testId="reveal-send-game"
              onShared={(method) => {
                recordFunnelStep("G", "invite_sent", { flushImmediately: true });
                trackGuessLinkShare({
                  guess_day: pack.id,
                  share_method: method,
                  share_surface: "card_reveal",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
              }}
            />
          </section>
          {/* The ad's visitor lands here, so the result comes first and the board goes under it. */}
          {adAnswered && aboveReveal}
          {/* For a friend their own comparison comes first, so Pure Luck is explained under the card. */}
          {askedPick !== null && coinOn && (
            <div className="rounded-2xl border-2 border-surface-border bg-surface-card px-4 py-3">{pureLuckIntro}</div>
          )}
        </div>
      </div>
    );
  }

  return null;
}
