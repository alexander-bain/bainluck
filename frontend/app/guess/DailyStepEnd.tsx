"use client";

import { useEffect, useState } from "react";

import { fetchGroupBoard, groupEntryToPlayerEntry, type GroupBoardEntry } from "@/lib/guess/api";
import { stepIsTaps, stepMax, stepScore, stepScoreLabel, totalPoints } from "@/lib/guess/engine";
import { DARE_FIVE_TAG, questionInWords, type FriendQuestion } from "@/lib/guess/oneQuestion";
import { joinedRivalBoard, type RivalBoard } from "@/lib/guess/rivalBoard";
import { fiveCardScore } from "@/lib/guess/scoreBack";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";
import { bestDare, dareMoment } from "@/lib/guess/surprise";
import type { GamePack } from "@/lib/guess/types";

import { BoardErrorBanner } from "./BoardErrors";
import { CardProgressMarks } from "./CardProgressMarks";
import { buildChartData, GameChartsPair } from "./DailyBoard";
import { CrowdResult, crowdToShow } from "./CrowdResult";
import { Header } from "./DailyHeader";
import { fiveCardResult } from "./FiveCardResult";
import { AskAFriend, DARE_LABEL, dareSending } from "./OneQuestion";
import { GAME_STICKY_CTA_CLASS, PANEL, PRIMARY } from "./playStyles";
import { ReturnForecastCard } from "./ReturnForecastCard";
import { SendScoreBack } from "./ScoreBack";
import type { Daily } from "./useDailyGame";

/**
 * What a finished row on the shared board says about the friend. Others may be on it too, sent the
 * same card, so the friend is the one row with the answer that came on their link. When that isn't
 * one row exactly, nothing is said.
 */
function rivalLine(pack: GamePack, entries: GroupBoardEntry[], rival: RivalBoard, mine: number): string | null {
  if (entries.length === 0) return "Your friend hasn't finished yet.";
  const theirs = entries.filter((row) => row.answers[rival.index] === rival.pick);
  const score = theirs.length === 1 ? fiveCardScore(pack, groupEntryToPlayerEntry(pack, theirs[0])) : null;
  return score === null ? null : `After ${pack.perRound} cards: you ${mine}, your friend ${score}.`;
}

/** The friend's first five beside this player's, read once from the board the two share. */
function RivalScore({ pack, rival, mine }: { pack: GamePack; rival: RivalBoard; mine: number }) {
  // The line's own height is kept while it loads, so the button under it doesn't move away from a finger.
  const [line, setLine] = useState<string | null>("");
  const { code, index, pick } = rival;
  useEffect(() => {
    let here = true;
    fetchGroupBoard(code, pack.id)
      .then((board) => {
        if (here) setLine(rivalLine(pack, board.entries, { code, index, pick }, mine));
      })
      .catch(() => {
        if (here) setLine(null);
      });
    return () => {
      here = false;
    };
  }, [pack, code, index, pick, mine]);
  if (line === null) return null;
  return (
    <p className="min-h-6 text-center text-base font-black text-text-primary" role="status" data-testid="rival-score">
      {line}
    </p>
  );
}

/** The one card of the first five worth trying on a friend. */
function DarePanel({ pack, dare, isToday }: { pack: GamePack; dare: FriendQuestion; isToday: boolean }) {
  const card = pack.cards[dare.index];
  const nailed = dareMoment(card, dare.pick) === "nailed";
  return (
    <section className={`${PANEL} space-y-2`} data-testid="dare-five">
      <h3 className="text-base font-black leading-tight text-text-primary">
        {nailed ? "Your best call so far" : "Your hardest card so far"}
      </h3>
      <p className="text-sm font-semibold leading-snug text-text-primary">{questionInWords(card)}</p>
      <AskAFriend label={DARE_LABEL} {...dareSending(pack, dare, DARE_FIVE_TAG, isToday)} />
    </section>
  );
}

/** After every five cards: how that step went, and what comes next. */
export function dailyStepEnd(daily: Daily) {
  if (daily.adFiveCards) return fiveCardResult(daily);
  const beside = crowdToShow(daily);
  if (beside) return <CrowdResult daily={daily} {...beside} />;

  const {
    pack, isLegacyPack, game, groupCode, boardError, returnSelfForecast, total, coin,
    returnForecastSyncPending, liveReturnForecast, effectiveReturnStage, chooseReturnSelfForecast,
    retryReturnForecastSync, loadBoard, leaveFailedGroup, step, ownEntryIdSet, visiblePeople, board,
    boardSkills, leaveRound, friendGame, adGame, isToday, packChanged,
  } = daily;

  const last = game.index + 1 >= total;
  const cardsLeft = Math.max(0, total - (game.index + 1));
  const info = pack.steps[step];
  const taps = stepIsTaps(pack, step);
  const mine = game.here.map((p) => ({ name: p.name, label: stepScoreLabel(pack, p, step), points: stepScore(pack, p, step).points }));
  const myRunningTotal = game.here.length === 1 ? totalPoints(pack, game.here[0], game.index + 1) : null;
  const coinRunningTotal = totalPoints(pack, coin, game.index + 1);
  const headline =
    game.here.length === 1
      ? last
        ? taps
          ? `${info.name}: ${mine[0].label}.`
          : `${info.name}: ${mine[0].label} of ${stepMax(pack, step)} points.`
        : taps
          ? `${info.name}: ${mine[0].label}. ${cardsLeft} cards to go.`
          : `${info.name}: ${mine[0].label} of ${stepMax(pack, step)} points. ${cardsLeft} cards to go.`
      : last
        ? `${info.name} is done.`
        : `${info.name} is done. ${cardsLeft} cards to go.`;
  const stepSummaryTotals =
    game.here.length === 1 && myRunningTotal !== null
      ? last
        ? myRunningTotal > coinRunningTotal
          ? `You beat Pure Luck, ${myRunningTotal} to ${coinRunningTotal}.`
          : myRunningTotal < coinRunningTotal
            ? `Pure Luck beat you, ${coinRunningTotal} to ${myRunningTotal}.`
            : `You and Pure Luck tied at ${myRunningTotal}.`
        : myRunningTotal > coinRunningTotal
          ? `You lead Pure Luck, ${myRunningTotal} to ${coinRunningTotal}.`
          : myRunningTotal < coinRunningTotal
            ? `Pure Luck leads you, ${coinRunningTotal} to ${myRunningTotal}.`
            : `You and Pure Luck are level at ${myRunningTotal}.`
      : null;
  // One thing to send after the first five, never two: a friend's score goes back to whoever sent the
  // card, and anyone else can dare somebody with a card of their own.
  const canSend = step === 0 && !last && !isLegacyPack && !groupCode && !packChanged && game.here.length === 1;
  const myFive = canSend && friendGame ? fiveCardScore(pack, game.here[0]) : null;
  const rival = myFive === null ? null : joinedRivalBoard(pack.id);
  const dare = canSend && !friendGame && !adGame ? bestDare(pack, game.here[0].guesses, pack.perRound) : null;
  return (
    <div className="min-h-[calc(100svh-5rem)] px-1 pb-4" data-testid="step-end-screen">
      <div className="mx-auto max-w-md space-y-4" data-testid="step-end" data-step={step + 1}>
        <Header pack={pack} right="" />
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
        <CardProgressMarks
          pack={pack}
          guesses={game.here[0]?.guesses ?? []}
          currentIndex={game.index}
          currentPlayed={true}
          stepLabel={`${game.index + 1} of ${total}`}
          progressTestId="marks-progress"
        />
        <div>
          <h2 className="text-2xl font-black text-text-primary" data-testid="step-headline">
            {headline}
          </h2>
          {stepSummaryTotals && (
            <p className="mt-1 text-base font-semibold text-text-primary" data-testid="step-running-totals">
              {stepSummaryTotals}
            </p>
          )}
        </div>
        <div className={GAME_STICKY_CTA_CLASS} data-testid="round-button-sticky">
          <button type="button" className={`${PRIMARY} shadow-lg`} onClick={leaveRound} data-testid="round-button">
            {last ? "See how it ended" : `On to ${pack.steps[step + 1].name}`}
          </button>
        </div>
        {!last && (
          <p className="-mt-2 text-center text-sm text-text-secondary" data-testid="next-round-instruction">
            {formatNextRoundInstruction(pack.steps[step + 1])}
          </p>
        )}
        {/* A friend who came from one sent card. Whoever sent it sees the two scores together. */}
        {myFive !== null && rival && <RivalScore pack={pack} rival={rival} mine={myFive} />}
        {canSend && friendGame && <SendScoreBack pack={pack} score={myFive} label="Send your score back" />}
        {dare && <DarePanel pack={pack} dare={dare} isToday={isToday} />}
        {!last && (() => {
          const chartData = buildChartData(pack, visiblePeople, board, game.index + 1, ownEntryIdSet, boardSkills);
          return (
            <div className="space-y-3" data-testid="step-end-graphs">
              <GameChartsPair
                pointSeries={chartData.pointSeries}
                chanceSeries={chartData.chanceSeries}
                topPoints={chartData.topPoints}
                roundAt={pack.perRound}
                showChance={board.length > 1}
              />
            </div>
          );
        })()}
        {!isLegacyPack && effectiveReturnStage === "first_session" && (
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
