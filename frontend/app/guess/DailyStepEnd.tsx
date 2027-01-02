"use client";

import { stepIsTaps, stepMax, stepScore, stepScoreLabel, totalPoints } from "@/lib/guess/engine";
import { fiveCardScore } from "@/lib/guess/scoreBack";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";

import { BoardErrorBanner } from "./BoardErrors";
import { CardProgressMarks } from "./CardProgressMarks";
import { buildChartData, GameChartsPair } from "./DailyBoard";
import { CrowdResult, crowdToShow } from "./CrowdResult";
import { Header } from "./DailyHeader";
import { fiveCardResult } from "./FiveCardResult";
import { NextGameBots } from "./NextGameBots";
import { GAME_STICKY_CTA_CLASS, PRIMARY } from "./playStyles";
import { ReturnForecastCard } from "./ReturnForecastCard";
import { SendScoreBack } from "./ScoreBack";
import type { Daily } from "./useDailyGame";

/** After every five cards: how that step went, and what comes next. */
export function dailyStepEnd(daily: Daily) {
  if (daily.adFiveCards) return fiveCardResult(daily);
  const beside = crowdToShow(daily);
  if (beside) return <CrowdResult daily={daily} {...beside} />;

  const {
    pack, isToday, isLegacyPack, game, groupCode, boardError, returnSelfForecast, total, coin,
    returnForecastSyncPending, liveReturnForecast, effectiveReturnStage, chooseReturnSelfForecast,
    retryReturnForecastSync, loadBoard, leaveFailedGroup, step, ownEntryIdSet, visiblePeople, board,
    boardSkills, leaveRound, friendGame, packChanged, nextBots,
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
        {/* Names are here for ad visitors only. */}
        {game.index === 9 && <NextGameBots roundKey={pack.id} isToday={isToday} names={nextBots} cards={total} />}
        {/* A friend who came from one sent card. Whoever sent it sees the two scores together. */}
        {friendGame && step === 0 && !last && !isLegacyPack && !groupCode && !packChanged && game.here.length === 1 && (
          <SendScoreBack pack={pack} score={fiveCardScore(pack, game.here[0])} label="Send your score back" />
        )}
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
