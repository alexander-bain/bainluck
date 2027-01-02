"use client";

import { useEffect, useState } from "react";

import { fetchGroupBoard, groupEntryToPlayerEntry, type GroupBoardEntry } from "@/lib/guess/api";
import { stepIsTaps, stepMax, stepScore, stepScoreLabel, totalPoints } from "@/lib/guess/engine";
import { DARE_FIVE_TAG, questionInWords, type FriendQuestion } from "@/lib/guess/oneQuestion";
import { joinedRivalBoard } from "@/lib/guess/rivalBoard";
import { fiveCardScore } from "@/lib/guess/scoreBack";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";
import { normalizeBlockedBoardName } from "@/lib/guess/storage";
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

/** How many of the others on a shared board the line has room for. */
const RIVALS_NAMED = 3;

interface RivalScoreProps {
  pack: GamePack;
  code: string;
  mine: number;
  /** Names this player has blocked. The board leaves them out too. */
  blocked: ReadonlySet<string>;
  /** Rows that are this player's own, from an earlier go. */
  own: ReadonlySet<number>;
}

/**
 * The first five of whoever has finished on the shared board, best first. Everyone dared from one
 * browser that day shares its board, so each goes by their own name there and nobody is "your friend".
 */
function rivalLine(entries: GroupBoardEntry[], { pack, mine, blocked, own }: RivalScoreProps): string | null {
  const others = entries.filter((row) => row.entry_id === undefined || !own.has(row.entry_id));
  // They may still be playing, or have finished on another group's board since they sent the card.
  if (others.length === 0) return "Your friend's score isn't on your board yet.";
  const scores = others
    .map((row) => groupEntryToPlayerEntry(pack, row))
    .filter((player) => !blocked.has(normalizeBlockedBoardName(player.name)))
    .map((player) => ({ name: player.name, five: fiveCardScore(pack, player) ?? -1 }))
    .filter(({ five }) => five >= 0)
    .sort((a, b) => b.five - a.five)
    .slice(0, RIVALS_NAMED);
  if (scores.length === 0) return null;
  // Spaces that don't break, so a long name never leaves its score on the next line.
  const theirs = scores.map(({ name, five }) => `${name}\u00a0got\u00a0${five}`).join(", ");
  return `You got ${mine} of the first ${pack.perRound}. On your shared board, ${theirs}.`;
}

/**
 * Their first five beside this player's, read from the board they share. It arrives late and no room is
 * held for it, so it has to stay under every button it is near.
 */
function RivalScore({ pack, code, mine, blocked, own }: RivalScoreProps) {
  const [line, setLine] = useState<string | null>(null);
  useEffect(() => {
    let here = true;
    fetchGroupBoard(code, pack.id)
      .then((board) => {
        if (here) setLine(rivalLine(board.entries, { pack, code, mine, blocked, own }));
      })
      .catch(() => {
        if (here) setLine(null);
      });
    return () => {
      here = false;
    };
  }, [pack, code, mine, blocked, own]);
  return (
    <div role="status">
      {line !== null && (
        <p className="mt-2 break-words text-center text-base font-black text-text-primary" data-testid="rival-score">
          {line}
        </p>
      )}
    </div>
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
    blockedNameKeySet,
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
        {canSend && friendGame && (
          <div>
            <SendScoreBack pack={pack} score={myFive} label="Send your score back" />
            {myFive !== null && rival && (
              <RivalScore pack={pack} code={rival} mine={myFive} blocked={blockedNameKeySet} own={ownEntryIdSet} />
            )}
          </div>
        )}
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
