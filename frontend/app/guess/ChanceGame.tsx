"use client";

// GUESS THE CHANCE — the game itself. See `page.tsx` for what the page is and
// is not. This file is the screens and the state; every rule (scoring, the
// line after a card, the chance of winning, the link) lives in `lib/guess/`
// and is tested there.
//
// THREE STEPS, EASIEST FIRST (430: A). Five taps (above or below 50%, which is
// more likely), then five picks out of four, then five sliders. Each step is
// scored on its own as well as in the total, each can be sent on its own, and
// the time a player takes is shown beside the score and never added to it.
//
// What playtesting asked for, and where it is:
//   • a name before the first card                      → Home
//   • a board that is always there, with each player's
//     chance of winning                                 → Board
//   • a line about whoever was farthest or dead on      → lib/guess/roast.ts
//   • five faces to rate the line, not two              → the reveal
//   • a little context with every answer                → the reveal
//   • "which of these were good?" after each step       → the step screen
//   • the group against the Coin, and "without ___"     → Results
//   • charts of the game at the end                     → Results
//   • something to play against when you are first      → the Coin
//   • easy, medium and hard, and a score for each       → the step screen, Results

import { type ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

import { useOptionalAuthContext } from "@/components/AuthProvider";
import RadarProgressStrip from "@/components/radar/RadarProgressStrip";
import { useGuessSkillProfile } from "@/hooks/useGuessSkillProfile";
import { estimatePreAnswerReadout, type GuessSkillProfile } from "@/lib/guess/skillProfile";
import BainLuckMark from "@/components/BainLuckMark";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import { hasStoredAccountSession } from "@/lib/adminAccountSession";
import { fetchUserPreferences, updateEmailPreferences } from "@/lib/api";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import {
  cleanName,
  coinEntry,
  COIN_NAME,
  emptyEntry,
  FOUR_WAY_POINTS,
  FULL_POINTS,
  fullPoints,
  guessLabel,
  hoursUntilNextDailyCards,
  isTap,
  isValidGuess,
  joinNames,
  kindLabel,
  MAX_CARD_SECONDS,
  missFor,
  packMax,
  pointsByCard,
  pointsFor,
  pureLuckBeatSentence,
  standings,
  startGuess,
  stepIsTaps,
  stepMax,
  stepOf,
  stepScore,
  stepScoreLabel,
  stepWins,
  tapNote,
  timeLabel,
  TOGETHER_NAME,
  togetherReport,
  TWO_WAY_POINTS,
  topicWins,
  totalPoints,
} from "@/lib/guess/engine";
import {
  adminHideGuessEntry,
  adminUnhideGuessEntry,
  cleanDailyNickname,
  evaluateGroupVisitOnResults,
  fetchAdminHiddenEntries,
  fetchGroupBoard,
  fetchMyGuessStats,
  fetchPublicBoard,
  formatDayLabel,
  formatOrdinal,
  generateGroupCode,
  groupEntryToPlayerEntry,
  GuessApiError,
  DAILY_PACK_CHANGED_COPY,
  isAllowedNicknameChars,
  isDailyPackChangedError,
  loadCardDownReason,
  loadCardVote,
  mergeGroupPlayers,
  readerSafeBoardError,
  reportGuessBoardName,
  renameGroupEntry,
  saveCardDownReason,
  saveCardVote,
  submitCardRating,
  submitGroupEntry,
  typedNamesNoticeScope,
  typedNamesVisibilitySentence,
  type AdminHiddenEntry,
  type CardDownReason,
  type CardRatingTarget,
  type CardRatingVote,
  type GroupBoardEntry,
  type GuessUserStatsResponse,
  type PublicBoardResponse,
  type RoastFaceVote,
} from "@/lib/guess/api";
import { decodeGroup, encodeGroup, mergeFromLink, shareMessage, uniqueName } from "@/lib/guess/link";
import {
  CARD_RATING_QUEUE_CHANGED,
  clearFailedCardRating,
  enqueueFailedCardRating,
  flushPendingCardRatings,
  getUnsavedCardRatingDropCount,
  pendingCardRatingCount,
} from "@/lib/guess/ratingRetry";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";
import { roastHistory } from "@/lib/guess/roast";
import { LATEST_PACK } from "@/lib/guess/packs";
import type { GuessFirstScreenExample } from "@/lib/guess/examples";
import FirstScreenHero, { FIRST_SCREEN_STICKY_CTA_CLASS } from "./FirstScreenHero";

function normalizePackVersion(value?: string | null): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function packVersionsConflict(expected: string | null, actual: string | null): boolean {
  return Boolean(expected && actual && expected !== actual);
}

function boardEntryDisagrees(
  pack: GamePack,
  row: GroupBoardEntry,
  expectedAnswers: number[],
  expectedScore: number,
  expectedStepPoints?: number[],
): boolean {
  if (
    !Array.isArray(row.answers) ||
    row.answers.length !== pack.cards.length ||
    row.answers.some((val, idx) => val !== expectedAnswers[idx])
  ) {
    return true;
  }
  if (typeof row.points === "number" && Number.isFinite(row.points) && row.points !== expectedScore) {
    return true;
  }
  if (Array.isArray(expectedStepPoints)) {
    if (
      !Array.isArray(row.step_points) ||
      row.step_points.length !== pack.steps.length ||
      row.step_points.some(
        (val, idx) => typeof val !== "number" || !Number.isFinite(val) || val !== expectedStepPoints[idx],
      )
    ) {
      return true;
    }
  }
  return false;
}

/**
 * Sticky class for the active card's pinned answer button so it clears both
 * the mobile tab bar (57px + safe area) and any active privacy consent banner
 * (`--consent-banner-height`), settling cleanly when the banner is dismissed
 * without shifting surrounding elements (#15155).
 */
export const GAME_STICKY_CTA_CLASS =
  "sticky bottom-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] z-40 mt-3 md:bottom-4";
import {
  BACK_TOMORROW_CHECKLIST_COPY,
  BackTomorrowChecklist,
  ComeBackAskCard,
  ManualChallengeLink,
  SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
  SHOW_WEBSITE_GET_APP_ROW,
  SoloBoardInviteCard,
  loadChecklistDone,
  saveChecklistDone,
  type ChecklistDoneState,
  type ReminderEmailStatus,
} from "./BackTomorrowChecklist";
import CardRatingBar from "./CardRatingBar";
import PureLuckFace, { pureLuckResultPose, type PureLuckPose } from "./PureLuckFace";
import ResultsMoreWaysPanel from "./ResultsMoreWaysPanel";
import ScoreCurveCard from "./ScoreCurveCard";
import SignedInStatsPanel, { formatTodayRankLabel } from "./SignedInStatsPanel";
import YourCardsPanel from "./YourCardsPanel";
import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import {
  trackGuessBoardOpen,
  trackGuessDailyPrompt,
  trackGuessGameFinish,
  trackGuessGameStart,
  trackGuessGetAppTap,
  trackGuessLinkShare,
  trackGuessResultsTap,
  trackGuessStepCardAnswer,
} from "@/lib/guess/analytics";
import {
  NOTIFY_CHANNEL_SPEC,
  dailyCheckInPrompt,
  dailyQuestionForPack,
  effectiveComeBackAskAnswer,
  isComeBackAskHiddenForPack,
  loadDailyCheckInState,
  loadNotifyChannelState,
  saveDailyCheckInState,
  saveNotifyChannelState,
  type DailyCheckInSpec,
  type DailyCheckInState,
  type NotifyChannelState,
} from "@/lib/guess/dailyCheckIn";
import { GUESS_FIRST_RESULT_EVENT } from "@/lib/analytics/consentBanner";
import { buildOutgoingShareUrl } from "@/lib/share";
import {
  ACCOUNT_SAVE_RETRY_COPY,
  attachConfirmedGroupToPendingDailySave,
  buildDailySyncPayload,
  carryInMyGuessGames,
  clearPendingDailyGroupLink,
  fetchMyGuessGames,
  flushPendingGuessSaves,
  hasCarriedInDay,
  hasCompleteDailyGroupLink,
  hydrateDailyFromSyncedGame,
  loadPendingDailyGroupLink,
  loadPendingGuessSaves,
  markCarriedInDay,
  saveOrQueueGuessGame,
  savePendingDailyGroupLink,
  type SyncedGuessGame,
} from "@/lib/guess/sync";
import {
  addBlockedBoardName,
  clearGame,
  clearLeftFailedGroup,
  clearPendingGroup,
  clearLastPlayerNameIfMatches,
  hasAnsweredBetCheck,
  hasAnsweredSendNameAsk,
  loadBlockedBoardNames,
  loadGame,
  loadGuessLastSignedIn,
  loadLastPlayerName,
  loadLeftFailedGroup,
  loadOrCreateDeviceDefaultPlayerName,
  loadOwnBoardEntryIds,
  loadSavedDailySubmission,
  markSendNameAskAnswered,
  normalizeBlockedBoardName,
  pickAvailableDefaultBoardName,
  removeBlockedBoardName,
  saveBetCheckAnswer,
  saveGame,
  saveGuessLastSignedIn,
  saveLastPlayerName,
  saveLeftFailedGroup,
  saveOwnBoardEntryId,
  saveSavedDailySubmission,
  buildDailySubmissionFingerprint,
  withSavedGroupBoardEntry,
  type Phase,
  type RefusedBoardName,
  type SavedGame,
  type SavedGroupBoardEntry,
} from "@/lib/guess/storage";
import {
  defaultReturnForecastConfig,
  evaluateReturnForecast,
  fetchReturnForecast,
  flushPendingReturnForecastSelection,
  loadPendingReturnForecastSelection,
  markLocalReturnGradeShown,
  readFirstSessionSelections,
  recordReturnForecastPlayActivity,
  recordReturnForecastSelection,
  resolveLocalReturnStage,
  saveFirstSessionAskAccepted,
  saveFirstSessionSelfForecast,
  updateFirstSessionReturnPct,
  type LocalReturnResolution,
  type ReturnAskKind,
  type ReturnForecastResponse,
  type ReturnForecastStage,
  type ReturnSelfForecast,
} from "@/lib/guess/returnForecast";
import type { GamePack, PackCard, PlayerEntry, RoastLine } from "@/lib/guess/types";
import { winChanceHistory, winChances } from "@/lib/guess/winChance";
import { signInFromMoment } from "@/lib/accountAnswer";
import { checkAndRecordFunnelReturn, recordFunnelStep } from "@/lib/funnelCount";

import CardFace, { tintFor } from "./CardFace";
import CardReveal, { RevealVerdictBar, type RevealSlot } from "./CardReveal";
import { LineChart, type ChartSeries } from "./GameCharts";

const DOTS = [
  "bg-emerald-600",
  "bg-violet-600",
  "bg-amber-500",
  "bg-sky-600",
  "bg-rose-500",
  "bg-teal-600",
  "bg-fuchsia-600",
  "bg-orange-500",
];
const LINES = [
  "text-emerald-600",
  "text-violet-600",
  "text-amber-500",
  "text-sky-600",
  "text-rose-500",
  "text-teal-600",
  "text-fuchsia-600",
  "text-orange-500",
];
const HOUSE_DOT = "bg-text-muted";
const HOUSE_LINE = "text-text-muted";

const FACES: { emoji: string; label: string; vote: RoastFaceVote }[] = [
  { emoji: "😐", label: "No", vote: "no" },
  { emoji: "🙂", label: "Okay", vote: "okay" },
  { emoji: "😄", label: "Good", vote: "good" },
  { emoji: "😂", label: "Funny", vote: "funny" },
  { emoji: "💀", label: "Too good", vote: "too_good" },
];

const MAX_HERE = 6;
const CHART_LINES = 8;
const EMPTY_ENTRY_IDS = new Set<number>();

interface Game {
  phase: Phase;
  index: number;
  turn: number;
  here: PlayerEntry[];
  link: PlayerEntry[];
}

const FRESH: Game = { phase: "home", index: 0, turn: 0, here: [], link: [] };

const PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white disabled:opacity-40";
const QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95";
const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";

function ReturnForecastCard({
  forecast,
  selfForecast,
  onChooseSelf,
  selfForecastPending = false,
  onRetrySelfForecast,
  showSelfForecast = false,
  checklist = null,
  className = PANEL,
}: {
  forecast: { pct: number | null; basis: string };
  selfForecast: ReturnSelfForecast | null;
  onChooseSelf: (val: ReturnSelfForecast) => void;
  selfForecastPending?: boolean;
  onRetrySelfForecast?: () => void;
  showSelfForecast?: boolean;
  checklist?: React.ReactNode;
  className?: string;
}) {
  const hasNumber = forecast.pct !== null;
  if (!hasNumber && !showSelfForecast) {
    return null;
  }

  const selfPrompt = (
    <>
      <div className="text-xs font-black text-text-primary">Back tomorrow?</div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        {(
          [
            { value: "yes", label: "Yes" },
            { value: "maybe", label: "Maybe" },
            { value: "no", label: "No" },
          ] as const
        ).map((opt) => {
          const selected = selfForecast === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              aria-pressed={selected}
              onClick={() => onChooseSelf(opt.value)}
              data-testid={`return-self-${opt.value}`}
              className={`min-h-[44px] rounded-2xl border-2 px-2 text-sm font-black active:scale-95 ${
                selected
                  ? "border-text-primary bg-text-primary text-white"
                  : "border-surface-border bg-surface-card text-text-primary"
              }`}
            >
              {opt.label}
            </button>
          );
        })}
      </div>
      {selfForecastPending && onRetrySelfForecast && (
        <button
          type="button"
          onClick={onRetrySelfForecast}
          data-testid="return-forecast-sync-retry"
          className="mt-2 min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
        >
          {ACCOUNT_SAVE_RETRY_COPY}
        </button>
      )}
    </>
  );

  if (!hasNumber) {
    return (
      <section className={className} data-testid="return-self-forecast">
        {selfPrompt}
        {selfForecast === "yes" ? checklist : null}
      </section>
    );
  }

  return (
    <section className={className} data-testid="return-forecast-card">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-black text-text-primary">Chance you&apos;re back tomorrow</span>
        <span className="text-lg font-black tabular-nums text-text-primary" data-testid="return-forecast-pct">
          {forecast.pct}%
        </span>
      </div>
      <p className="mt-1 text-sm font-medium text-text-primary" data-testid="return-forecast-basis">
        {forecast.basis}
      </p>
      {showSelfForecast && (
        <div className="mt-3 border-t border-surface-border pt-3" data-testid="return-self-forecast">
          {selfPrompt}
          {selfForecast === "yes" ? checklist : null}
        </div>
      )}
    </section>
  );
}

// The chance of winning is an estimate from played-out games, so
// it never prints a flat 0% or 100% while cards are still to come.
function percent(value: number): string {
  if (value >= 0.995) return "99%+";
  if (value < 0.005) return "<1%";
  return `${Math.round(value * 100)}%`;
}

// ---------------------------------------------------------------------------

interface BoardRow {
  name: string;
  points: number;
  chance: number | null;
  dot: string;
  pureLuckPose?: PureLuckPose;
  /** True for the player whose guess this is, when several people share the phone. */
  turn: boolean;
}

/** The board that is always there: every player's points, and our estimate of their chance to win. */
function buildChartData(
  pack: GamePack,
  people: PlayerEntry[],
  board: PlayerEntry[],
  playedCount: number,
  ownEntryIdSet?: Set<number>,
  entrySkills?: readonly (GuessSkillProfile | null)[],
) {
  const clamped = Math.max(0, Math.min(pack.cards.length, playedCount));
  const charted = standings(pack, board, clamped).slice(0, CHART_LINES).map((s) => s.entry);
  const chartLabelOf = (entry: PlayerEntry) => {
    if (entry.from === "house") return entry.name;
    const eid = entry.entryId ?? null;
    const isOwn = entry.from === "here" || (eid !== null && Boolean(ownEntryIdSet?.has(eid)));
    if (isOwn && /^Player\s+\d+$/i.test(entry.name.trim())) return "You";
    return entry.name;
  };
  const colorOf = (entry: PlayerEntry) => {
    if (entry.from === "house") return HOUSE_LINE;
    const i = people.findIndex((p) => p.name === entry.name);
    return LINES[(i < 0 ? 0 : i) % LINES.length];
  };
  const pointSeries: ChartSeries[] = charted.map((entry) => {
    const by = pointsByCard(pack, entry).slice(0, clamped);
    const running = [0];
    by.forEach((p) => running.push(running[running.length - 1] + p));
    return { name: chartLabelOf(entry), values: running, color: colorOf(entry), dashed: entry.from === "house" };
  });
  const history = winChanceHistory(pack, board, clamped, entrySkills);
  const chanceSeries: ChartSeries[] = charted.map((entry) => {
    const at = board.findIndex((b) => b.name === entry.name);
    return { name: chartLabelOf(entry), values: history.map((h) => (h[at] ?? 0) * 100), color: colorOf(entry), dashed: entry.from === "house" };
  });
  const topPoints = Math.max(20, ...pointSeries.map((s) => s.values[s.values.length - 1] ?? 0));
  return { pointSeries, chanceSeries, topPoints };
}

function GameChartsPair({
  pointSeries,
  chanceSeries,
  topPoints,
  roundAt,
  showChance,
}: {
  pointSeries: ChartSeries[];
  chanceSeries: ChartSeries[];
  topPoints: number;
  roundAt: number;
  showChance: boolean;
}) {
  return (
    <>
      <LineChart title="Points, card by card" series={pointSeries} yMax={topPoints} yLabel={(v) => String(Math.round(v))} roundAt={roundAt} />
      {showChance && (
        <LineChart
          title="Chance of winning, card by card"
          note="Our estimate after each card, from the cards played so far."
          series={chanceSeries}
          yMax={100}
          yLabel={(v) => `${Math.round(v)}%`}
          roundAt={roundAt}
        />
      )}
    </>
  );
}

function GameBoardWithGraphs({
  rows,
  pack,
  people,
  board,
  done,
  canToggle,
  open,
  onToggle,
  ownEntryIdSet,
  boardSkills,
}: {
  rows: BoardRow[];
  pack: GamePack;
  people: PlayerEntry[];
  board: PlayerEntry[];
  done: number;
  canToggle: boolean;
  open: boolean;
  onToggle: () => void;
  ownEntryIdSet?: Set<number>;
  boardSkills?: readonly (GuessSkillProfile | null)[];
}) {
  const chartData = canToggle && open ? buildChartData(pack, people, board, done, ownEntryIdSet, boardSkills) : null;
  return (
    <>
      <Board rows={rows} onToggleGraphs={canToggle ? onToggle : undefined} graphsOpen={open} />
      {chartData && (
        <div className="space-y-2" data-testid="board-graphs-panel">
          <GameChartsPair
            pointSeries={chartData.pointSeries}
            chanceSeries={chartData.chanceSeries}
            topPoints={chartData.topPoints}
            roundAt={pack.perRound}
            showChance={board.length > 1}
          />
        </div>
      )}
    </>
  );
}

function Board({
  rows,
  onToggleGraphs,
  graphsOpen,
}: {
  rows: BoardRow[];
  onToggleGraphs?: () => void;
  graphsOpen?: boolean;
}) {
  if (rows.length === 0) return null;
  const twoUp = rows.length === 2;
  return (
    <ol
      className="sticky top-14 z-40 -mx-1 flex flex-wrap gap-1.5 bg-surface-deep px-1 py-1.5"
      data-testid="board"
      aria-label="The board"
    >
      {rows.map((row, idx) => {
        const isLong = row.name.length > 14;
        const chipContent = twoUp ? (
          <>
            <span className="flex w-full flex-wrap items-center justify-between gap-x-1.5 gap-y-0.5">
              <span className={isLong ? "flex min-w-0 items-center gap-1.5" : "flex items-center gap-1.5"}>
                {row.pureLuckPose ? (
                  <PureLuckFace pose={row.pureLuckPose} size={22} />
                ) : (
                  <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
                )}
                <span
                  className={
                    isLong
                      ? "min-w-0 [overflow-wrap:anywhere] text-sm font-bold text-text-primary"
                      : "text-sm font-bold text-text-primary"
                  }
                >
                  {row.name}
                </span>
              </span>
              <span className="shrink-0 text-sm font-black tabular-nums text-text-primary">{row.points}</span>
            </span>
            {row.chance !== null && (
              <span className="pl-4 text-xs font-bold tabular-nums text-text-secondary">
                {percent(row.chance)} to win
              </span>
            )}
          </>
        ) : (
          <>
            {row.pureLuckPose ? (
              <PureLuckFace pose={row.pureLuckPose} size={22} />
            ) : (
              <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
            )}
            <span
              className={
                isLong
                  ? "min-w-0 [overflow-wrap:anywhere] text-sm font-bold text-text-primary"
                  : "text-sm font-bold text-text-primary"
              }
            >
              {row.name}
            </span>
            <span className="shrink-0 text-sm font-black tabular-nums text-text-primary">{row.points}</span>
            {row.chance !== null && (
              <span
                className={
                  isLong
                    ? "text-xs font-bold tabular-nums text-text-secondary"
                    : "whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary"
                }
              >
                {percent(row.chance)} to win
              </span>
            )}
          </>
        );
        const chipBase = twoUp
          ? "flex min-h-[44px] flex-col items-start justify-center gap-0.5 rounded-2xl border-2 bg-surface-card px-2.5 py-1.5 text-left"
          : isLong
            ? "flex min-h-[44px] min-w-0 max-w-full flex-wrap items-center gap-1.5 rounded-2xl border-2 bg-surface-card py-1.5 pl-2.5 pr-3"
            : "flex shrink-0 items-center gap-1.5 rounded-full border-2 bg-surface-card py-1 pl-2 pr-3";
        const borderTone = row.turn ? "border-text-primary" : "border-surface-border";
        const itemLayout = twoUp ? "flex-1 basis-0 min-w-0" : isLong ? "min-w-0 max-w-full" : "shrink-0";
        if (onToggleGraphs) {
          return (
            <li
              key={row.name}
              className={itemLayout}
              data-turn={row.turn ? "yes" : undefined}
            >
              <button
                type="button"
                onClick={onToggleGraphs}
                aria-expanded={Boolean(graphsOpen)}
                data-testid={idx === 0 ? "board-chip-toggle" : `board-chip-${idx}`}
                className={`${chipBase} ${twoUp ? "w-full " : ""}${borderTone} cursor-pointer`}
              >
                {chipContent}
              </button>
            </li>
          );
        }
        return (
          <li
            key={row.name}
            className={`${chipBase} ${twoUp ? "flex-1 basis-0 min-w-0 " : ""}${borderTone}`}
            data-turn={row.turn ? "yes" : undefined}
          >
            {chipContent}
          </li>
        );
      })}
    </ol>
  );
}

function Header({ pack, right }: { pack: GamePack; right: string }) {
  return (
    <header className="mb-1 flex items-center justify-between">
      <div className="flex items-center gap-2">
        <BainLuckMark size={26} />
        <span className="whitespace-nowrap text-sm font-black text-text-primary">Oddly Fun</span>
      </div>
      <span className="min-w-0 text-right text-xs font-bold text-text-secondary" data-testid="progress">
        {right || `as of ${pack.asOf}`}
      </span>
    </header>
  );
}

/** Call 207: whether a played card counts as "right" or "missed" on the 15-mark row. */
function cardMarkOutcome(card: PackCard, guess: number | null): "right" | "missed" {
  if (guess === null) return "missed";
  const pts = pointsFor(card, guess);
  const max = fullPoints(card);
  return (isTap(card) ? pts === max : pts >= max / 2) ? "right" : "missed";
}

/** Call 207: 15 marks in three groups of five beside where the player is in the whole game. */
function CardProgressMarks({
  pack,
  guesses,
  currentIndex,
  currentPlayed,
  stepLabel,
  progressTestId = "progress",
}: {
  pack: GamePack;
  guesses: (number | null)[];
  currentIndex: number;
  currentPlayed: boolean;
  stepLabel: string;
  progressTestId?: string;
}) {
  const stepCount = pack.steps.length;
  const perRound = pack.perRound;
  const activeStepIdx = Math.min(Math.floor(currentIndex / perRound), stepCount - 1);
  const markBase = "flex h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 items-center justify-center";
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-x-1.5 gap-y-1 rounded-2xl border border-surface-border bg-surface-card px-2.5 py-2 min-[380px]:px-3"
      data-testid="card-progress-marks"
    >
      <div
        className="flex items-start gap-1 min-[380px]:gap-1.5"
        role="list"
        aria-label={`Progress across all ${pack.cards.length} cards`}
      >
        {Array.from({ length: stepCount }, (_, groupIdx) => {
          const start = groupIdx * perRound;
          const groupCards = pack.cards.slice(start, start + perRound);
          const isActiveStep = groupIdx === activeStepIdx;
          return (
            <div
              key={pack.steps[groupIdx]?.name ?? groupIdx}
              className="flex flex-col items-center gap-1"
              data-testid={`card-progress-group-${groupIdx + 1}`}
            >
              <div className="flex items-center gap-0.5">
                {groupCards.map((c, offset) => {
                  const idx = start + offset;
                  const played = currentPlayed ? idx <= currentIndex : idx < currentIndex;
                  const isCurrent = !currentPlayed && idx === currentIndex;
                  if (played) {
                    const outcome = cardMarkOutcome(c, guesses[idx] ?? null);
                    if (outcome === "right") {
                      return (
                        <span
                          key={c.id}
                          role="listitem"
                          data-testid={`card-progress-mark-${idx + 1}`}
                          data-state="right"
                          aria-label={`Card ${idx + 1}: right`}
                          className={`${markBase} rounded-full border border-accent-live bg-accent-live text-white`}
                        >
                          <svg className="h-2 w-2 min-[380px]:h-2.5 min-[380px]:w-2.5" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <path d="M2.5 6.5L5 9l4.5-6" />
                          </svg>
                        </span>
                      );
                    }
                    return (
                      <span
                        key={c.id}
                        role="listitem"
                        data-testid={`card-progress-mark-${idx + 1}`}
                        data-state="missed"
                        aria-label={`Card ${idx + 1}: missed`}
                        className={`${markBase} rounded-sm border border-accent-danger bg-accent-danger text-white`}
                      >
                        <svg className="h-2 w-2 min-[380px]:h-2.5 min-[380px]:w-2.5" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth={2.5} strokeLinecap="round" aria-hidden="true">
                          <path d="M3 3l6 6M9 3L3 9" />
                        </svg>
                      </span>
                    );
                  }
                  if (isCurrent) {
                    return (
                      <span
                        key={c.id}
                        role="listitem"
                        data-testid={`card-progress-mark-${idx + 1}`}
                        data-state="current"
                        aria-label={`Card ${idx + 1}: in play`}
                        className="h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 rounded-full border-2 border-text-primary bg-surface-card"
                      />
                    );
                  }
                  return (
                    <span
                      key={c.id}
                      role="listitem"
                      data-testid={`card-progress-mark-${idx + 1}`}
                      data-state="upcoming"
                      aria-label={`Card ${idx + 1}: not played yet`}
                      className="h-2.5 w-2.5 min-[380px]:h-3 min-[380px]:w-3 shrink-0 rounded-full border border-surface-border bg-surface-card"
                    />
                  );
                })}
              </div>
              <span
                data-testid={`card-progress-step-label-${groupIdx + 1}`}
                data-active={isActiveStep ? "true" : "false"}
                className={`text-xs leading-none ${isActiveStep ? "font-black text-text-primary" : "font-semibold text-text-secondary"}`}
              >
                {pack.steps[groupIdx]?.name}
              </span>
            </div>
          );
        })}
      </div>
      <span
        className="shrink-0 whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary"
        data-testid={progressTestId}
      >
        {stepLabel}
      </span>
    </div>
  );
}

interface AdminHideTarget {
  board: "group" | "public";
  entryId: number;
  nickname: string;
}

interface BoardAdminModerationProps {
  confirmTarget: AdminHideTarget | null;
  busy: boolean;
  error: string | null;
  onRequestHide: (target: AdminHideTarget) => void;
  onConfirmHide: () => void;
  onCancelHide: () => void;
}

function AdminHideConfirmStrip({
  target,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  target: AdminHideTarget;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div
      className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
      data-testid="admin-hide-confirm"
      role="region"
      aria-label={`Hide ${target.nickname}`}
    >
      <p className="text-sm font-bold text-text-primary">
        Hide {target.nickname} from both boards?
      </p>
      {error && <p className="mt-1 text-xs font-semibold text-accent-danger">{error}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        <button
          type="button"
          className="min-h-[36px] rounded-xl bg-text-primary px-3 text-xs font-black text-white disabled:opacity-50"
          disabled={busy}
          onClick={onConfirm}
          data-testid="admin-hide-confirm-yes"
        >
          {busy ? "Hiding…" : "Confirm hide"}
        </button>
        <button
          type="button"
          className="min-h-[36px] rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary disabled:opacity-50"
          disabled={busy}
          onClick={onCancel}
          data-testid="admin-hide-confirm-cancel"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

interface BoardReportTarget {
  board: "group" | "public";
  entryId: number;
  nickname: string;
}

interface BoardReportProps {
  reportedEntryIds: Set<number>;
  confirmTarget: BoardReportTarget | null;
  confirmedBoard: "group" | "public" | null;
  busy: boolean;
  error: string | null;
  onRequestReport: (target: BoardReportTarget) => void;
  onConfirmReport: () => void;
  onCancelReport: () => void;
}

interface BoardBlockProps {
  blockedNames: string[];
  blockedKeySet: Set<string>;
  onBlockName: (name: string) => void;
  onUnblockName: (name: string) => void;
}

function BlockedNamesUndoStrip({
  names,
  onUnblock,
  testIdPrefix,
}: {
  names: string[];
  onUnblock: (name: string) => void;
  testIdPrefix: string;
}) {
  const [showNames, setShowNames] = useState(false);
  if (names.length === 0) return null;
  const label =
    names.length === 1
      ? "1 name hidden on this device."
      : `${names.length} names hidden on this device.`;
  return (
    <div
      className="mt-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
      data-testid={`${testIdPrefix}-blocked-strip`}
      role="status"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold text-text-secondary">{label}</span>
        {names.length === 1 ? (
          <button
            type="button"
            onClick={() => onUnblock(names[0])}
            data-testid={`${testIdPrefix}-unblock`}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
          >
            Unblock
          </button>
        ) : (
          <button
            type="button"
            onClick={() => setShowNames((v) => !v)}
            data-testid={`${testIdPrefix}-unblock-toggle`}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
          >
            {showNames ? "Hide" : "Manage"}
          </button>
        )}
      </div>
      {names.length > 1 && showNames && (
        <div className="mt-2 flex flex-wrap gap-2">
          {names.map((name) => {
            const key = normalizeBlockedBoardName(name);
            return (
              <button
                key={key}
                type="button"
                onClick={() => onUnblock(name)}
                data-testid={`${testIdPrefix}-unblock-${key}`}
                aria-label={`Unblock ${name}`}
                className="inline-flex min-h-[44px] items-center rounded-xl border border-surface-border bg-surface-card px-2.5 text-xs font-bold text-text-primary hover:bg-surface-hover active:scale-95"
              >
                Unblock {name}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function BoardReportConfirmStrip({
  target,
  busy,
  error,
  onConfirm,
  onCancel,
}: {
  target: BoardReportTarget;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div
      className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
      data-testid="board-report-confirm"
      role="region"
      aria-label={`Report ${target.nickname}`}
    >
      <p className="text-sm font-bold text-text-primary">
        Report {target.nickname} for review?
      </p>
      {error && (
        <p className="mt-1 text-xs font-semibold text-text-primary" role="alert" data-testid="board-report-error">
          {error}
        </p>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        <button
          type="button"
          className="min-h-[44px] rounded-xl bg-text-primary px-4 text-xs font-black text-white disabled:opacity-50"
          disabled={busy}
          onClick={onConfirm}
          data-testid="board-report-confirm-yes"
        >
          {busy ? "Sending…" : "Report name"}
        </button>
        <button
          type="button"
          className="min-h-[44px] rounded-xl border border-surface-border bg-surface-card px-4 text-xs font-bold text-text-primary disabled:opacity-50"
          disabled={busy}
          onClick={onCancel}
          data-testid="board-report-confirm-cancel"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

interface StepRow {
  entryId: number | null;
  isMine: boolean;
  isHouse: boolean;
  name: string;
  dot: string;
  /** True for someone whose game came in the link. */
  earlier: boolean;
  /** True when this stored/link row matches the friend who sent the link (`?n=`). */
  isSender?: boolean;
  /** Each step's score as the player reads it: "4 of 5", or points. */
  labels: string[];
  /** Points earned in each step, or null when not played. */
  stepPoints: (number | null)[];
  /** Seconds spent deciding in each step; 0 when not timed (the Coin, an older link). */
  times: number[];
  total: number;
  /** Our estimate of this player's chance to finish first, or null when it is not shown. */
  chance: number | null;
}

/** Every player's score step by step. `shown` is how many steps have been played. */
function StepTable({
  pack,
  rows,
  shown,
  pureLuckPose = "idle",
  adminModeration,
  boardReport,
  boardBlock,
  hiddenBlockedNames = [],
}: {
  pack: GamePack;
  rows: StepRow[];
  shown: number;
  pureLuckPose?: PureLuckPose;
  adminModeration?: BoardAdminModerationProps;
  boardReport?: BoardReportProps;
  boardBlock?: BoardBlockProps;
  hiddenBlockedNames?: string[];
}) {
  const steps = pack.steps.slice(0, shown);
  const [openMenuKey, setOpenMenuKey] = useState<string | null>(null);
  const confirmHere = adminModeration?.confirmTarget?.board === "group" ? adminModeration.confirmTarget : null;
  const reportConfirmHere = boardReport?.confirmTarget?.board === "group" ? boardReport.confirmTarget : null;
  const visibleRows: StepRow[] = [];
  const mergedHiddenNames = [...hiddenBlockedNames];
  const hiddenSeenKeys = new Set(hiddenBlockedNames.map((n) => normalizeBlockedBoardName(n)).filter(Boolean));
  for (const row of rows) {
    const isMineRow = !row.earlier && !row.isHouse;
    const nameKey = normalizeBlockedBoardName(row.name);
    if (!row.isHouse && !isMineRow && row.entryId !== null && boardReport?.reportedEntryIds.has(row.entryId)) {
      continue;
    }
    if (!row.isHouse && !isMineRow && nameKey && boardBlock?.blockedKeySet.has(nameKey)) {
      if (!hiddenSeenKeys.has(nameKey)) {
        hiddenSeenKeys.add(nameKey);
        mergedHiddenNames.push(row.name.trim());
      }
      continue;
    }
    visibleRows.push(row);
  }
  return (
    <div className="rounded-3xl border-2 border-surface-border bg-surface-card p-2.5 sm:p-4 overflow-x-auto" data-testid="step-table">
      {confirmHere && adminModeration && (
        <div className="mb-2">
          <AdminHideConfirmStrip
            target={confirmHere}
            busy={adminModeration.busy}
            error={adminModeration.error}
            onConfirm={adminModeration.onConfirmHide}
            onCancel={adminModeration.onCancelHide}
          />
        </div>
      )}
      {reportConfirmHere && boardReport && (
        <div className="mb-2">
          <BoardReportConfirmStrip
            target={reportConfirmHere}
            busy={boardReport.busy}
            error={boardReport.error}
            onConfirm={boardReport.onConfirmReport}
            onCancel={boardReport.onCancelReport}
          />
        </div>
      )}
      {boardReport?.confirmedBoard === "group" && (
        <p
          className="mb-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-semibold text-text-primary"
          role="status"
          data-testid="group-board-report-confirmed"
        >
          Reported and hidden.
        </p>
      )}
      <table className="w-full text-left">
        <thead>
          <tr className="text-xs font-bold min-[390px]:font-black min-[390px]:uppercase tracking-normal min-[390px]:tracking-wide text-text-secondary">
            <th className="pb-1 pr-1 font-bold min-[390px]:font-black">Your group</th>
            {steps.map((step) => (
              <th key={step.name} className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">
                {step.name}
              </th>
            ))}
            {shown > 1 && <th className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">Total</th>}
          </tr>
        </thead>
        <tbody>
          {visibleRows.map((row, rowIdx) => {
            const isMineRow = !row.earlier && !row.isHouse;
            const entryId = row.entryId;
            const menuKey = entryId !== null ? `id:${entryId}` : `row:${rowIdx}:${normalizeBlockedBoardName(row.name)}`;
            const rowTestKey = entryId !== null ? String(entryId) : String(rowIdx);
            const hasReported = Boolean(boardReport && entryId !== null && boardReport.reportedEntryIds.has(entryId));
            const canReportRow = Boolean(boardReport && !row.isHouse && entryId !== null && !row.isMine && !hasReported);
            const canHideRow = Boolean(adminModeration && !row.isHouse && entryId !== null && !row.isMine);
            const nameKey = normalizeBlockedBoardName(row.name);
            const canBlockRow = Boolean(boardBlock && !row.isHouse && !isMineRow && !row.isMine && nameKey && nameKey !== "you");
            const showRowMenu = canBlockRow || (entryId !== null && (canReportRow || canHideRow));
            const menuOpen = showRowMenu && openMenuKey === menuKey;
            return (
              <tr
                key={row.isHouse ? "house-row" : row.entryId !== null ? `entry-${row.entryId}` : `player-${row.name}-${rowIdx}`}
                data-testid={isMineRow ? "step-table-row-me" : undefined}
                data-sender={row.isSender ? "yes" : undefined}
                className={`border-t border-surface-border align-top ${isMineRow ? "bg-surface-elevated" : ""}`}
              >
              <td className="py-1.5 pr-1">
                <div className="flex items-start justify-between gap-1">
                  <div className="min-w-0">
                    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                      {row.isHouse ? (
                        <PureLuckFace pose={pureLuckPose} size={22} />
                      ) : (
                        <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${row.dot}`} aria-hidden="true" />
                      )}
                      <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                        {row.name}
                      </span>
                    </span>
                    {row.earlier && (
                      <span className="block pl-4 text-xs text-text-secondary">
                        {row.isSender ? "sent the link" : "played earlier"}
                      </span>
                    )}
                    {row.chance !== null && <span className="block pl-4 text-xs tabular-nums text-text-secondary">{percent(row.chance)} to win</span>}
                  </div>
                  {showRowMenu && (
                    <button
                      type="button"
                      className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl px-1.5 text-sm font-black text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                      aria-label={`More options for ${row.name}`}
                      aria-expanded={menuOpen}
                      data-testid={`group-row-menu-${rowTestKey}`}
                      onClick={() => setOpenMenuKey((prev) => (prev === menuKey ? null : menuKey))}
                    >
                      ⋯
                    </button>
                  )}
                </div>
                {hasReported && entryId !== null && (
                  <p
                    className="mt-1 pl-4 text-xs font-semibold text-text-secondary-strong"
                    role="status"
                    data-testid={`group-reported-${entryId}`}
                  >
                    Reported. Thank you.
                  </p>
                )}
                {menuOpen && (
                  <div
                    role="menu"
                    data-testid={`group-row-menu-panel-${rowTestKey}`}
                    className="mt-1 inline-flex flex-nowrap items-center gap-1 whitespace-nowrap rounded-2xl border border-surface-border bg-surface-card p-1"
                  >
                    {canBlockRow && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        aria-label={`Block ${row.name}`}
                        onClick={() => {
                          setOpenMenuKey(null);
                          boardBlock!.onBlockName(row.name);
                        }}
                        data-testid={`group-block-${rowTestKey}`}
                      >
                        Block
                      </button>
                    )}
                    {canReportRow && entryId !== null && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        aria-label={`Report ${row.name}`}
                        onClick={() => {
                          setOpenMenuKey(null);
                          boardReport!.onRequestReport({
                            board: "group",
                            entryId,
                            nickname: row.name,
                          });
                        }}
                        data-testid={`group-report-${entryId}`}
                      >
                        Report
                      </button>
                    )}
                    {canHideRow && entryId !== null && (
                      <button
                        type="button"
                        role="menuitem"
                        className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-surface-border px-2.5 text-xs font-bold text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                        onClick={() => {
                          setOpenMenuKey(null);
                          adminModeration!.onRequestHide({
                            board: "group",
                            entryId,
                            nickname: row.name,
                          });
                        }}
                        data-testid={`group-hide-${entryId}`}
                      >
                        Hide
                      </button>
                    )}
                  </div>
                )}
              </td>
              {steps.map((step, s) => {
                const pts = row.stepPoints[s];
                const countLabel = row.labels[s];
                const showCountSubLabel = countLabel !== "–" && pts !== null && countLabel !== String(pts);
                return (
                  <td key={step.name} className="py-1.5 pl-1 text-right">
                    <span className="block whitespace-nowrap text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                      {pts !== null ? pts : "–"}
                    </span>
                    {showCountSubLabel && (
                      <span className="block whitespace-nowrap text-xs tabular-nums text-text-secondary">{countLabel}</span>
                    )}
                    {row.times[s] > 0 && <span className="block text-xs tabular-nums text-text-secondary">{timeLabel(row.times[s])}</span>}
                  </td>
                );
              })}
              {shown > 1 && <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">{row.total}</td>}
            </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 text-sm text-text-secondary">
        The time is how long you took to decide. It is not part of the score.
        {visibleRows.some((row) => row.chance !== null) && " The chance to win is our estimate, from the cards so far."}
      </p>
      {boardBlock && (
        <BlockedNamesUndoStrip
          names={mergedHiddenNames}
          onUnblock={boardBlock.onUnblockName}
          testIdPrefix="group"
        />
      )}
    </div>
  );
}

/** The message to send, with a phone share-sheet view or desktop text-box fallback (#14729 652: A). */
function SharePanel({
  message,
  shareUrl,
  shareText,
  canShare,
  testId,
  onShared,
  shouldAskName,
  nameAskOpen,
  onOpenNameAsk,
  renderNameAsk,
}: {
  message: string;
  shareUrl: string;
  shareText?: string;
  canShare: boolean;
  testId: string;
  onShared?: (method: "native_share" | "copy") => void;
  shouldAskName?: boolean;
  nameAskOpen?: boolean;
  onOpenNameAsk?: () => void;
  renderNameAsk?: (actions: {
    shareWith: (urlOverride?: string, textOverride?: string) => void;
  }) => ReactNode;
}) {
  const [copied, setCopied] = useState<"" | "yes" | "select" | "share-failed">("");
  const [sent, setSent] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(canShare ? shareUrl : message);
      setCopied("yes");
      onShared?.("copy");
    } catch {
      setCopied("select");
    }
  };
  const executeShare = async (targetUrl = shareUrl, targetText = shareText ?? "Play today's Oddly Fun.") => {
    setSent(false);
    setCopied("");
    try {
      await navigator.share({
        url: targetUrl,
        text: targetText,
      });
      setCopied("");
      setSent(true);
      onShared?.("native_share");
    } catch (error) {
      if (!(error instanceof Error && error.name === "AbortError")) setCopied("share-failed");
    }
  };
  const share = async () => {
    if (shouldAskName) {
      onOpenNameAsk?.();
      return;
    }
    await executeShare();
  };
  const linkHasGroup = /[?&]group=[^&#]+/.test(shareUrl);
  if (canShare) {
    return (
      <div data-testid={testId} className="mt-2">
        {nameAskOpen && renderNameAsk ? (
          renderNameAsk({
            shareWith: (urlOverride, textOverride) => {
              void executeShare(urlOverride, textOverride);
            },
          })
        ) : (
          <>
            <button type="button" className={PRIMARY} onClick={share} data-testid={`${testId}-share`}>
              Send to a friend
            </button>
            {sent && (
              <p className="mt-2 text-xs font-semibold text-accent-success" data-testid={`${testId}-sent`}>
                {linkHasGroup ? "Sent. When they finish, their score shows up on this board." : "Sent."}
              </p>
            )}
            <button
              type="button"
              className="mt-2 block w-full py-1.5 text-center text-xs font-bold text-text-secondary underline"
              onClick={copy}
              data-testid={`${testId}-copy`}
            >
              {copied === "yes" ? "Link copied" : "Copy link"}
            </button>
            {(copied === "select" || copied === "share-failed") && (
              <div role="status">
                <p className="mt-1 text-xs text-text-secondary">
                  {copied === "select" ? "Copying is blocked here." : "The share sheet couldn’t send the link."}
                </p>
                <ManualChallengeLink url={shareUrl} />
              </div>
            )}
          </>
        )}
      </div>
    );
  }
  return (
    <div data-testid={testId}>
      <textarea
        readOnly
        value={message}
        rows={4}
        onFocus={(e) => e.currentTarget.select()}
        data-testid={`${testId}-text`}
        aria-label="The message to send"
        className="mt-2 w-full rounded-2xl border-2 border-surface-border bg-surface-elevated p-3 text-sm text-text-primary [overflow-wrap:anywhere]"
      />
      <div className="mt-2 flex gap-2">
        <button type="button" className={PRIMARY} onClick={copy} data-testid={`${testId}-copy`}>
          {copied === "yes" ? "Copied" : "Copy"}
        </button>
      </div>
      {copied === "select" && <p className="mt-2 text-sm text-text-secondary">Copying is blocked here. Tap the message, select all, and copy it.</p>}
    </div>
  );
}

/** Collapsible "Send today's game" share box shared by Home and card reveals (#14729). */
function SendTodaysGame({
  message,
  shareUrl,
  shareText,
  dayPossessive,
  canShare,
  carriesOwnAnswers,
  testId,
  onShared,
}: {
  message: string;
  shareUrl: string;
  shareText?: string;
  dayPossessive: string;
  canShare: boolean;
  carriesOwnAnswers: boolean;
  testId: string;
  onShared: (method: "native_share" | "copy") => void;
}) {
  return (
    <details
      className="rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 text-sm text-text-primary"
      data-testid={testId}
    >
      <summary className="min-h-[28px] cursor-pointer font-bold">Send {dayPossessive} game</summary>
      <p className="mt-1 text-text-secondary">
        {carriesOwnAnswers
          ? "They play the same cards and see your answers if you have played any so far."
          : "They play the same cards."}
      </p>
      <SharePanel message={message} shareUrl={shareUrl} shareText={shareText} canShare={canShare} testId={`${testId}-panel`} onShared={onShared} />
    </details>
  );
}

function RatingDeliveryStatus({ day }: { day: string }) {
  const [counts, setCounts] = useState({ pending: 0, dropped: 0 });
  useEffect(() => {
    const refresh = () => setCounts({ pending: pendingCardRatingCount(day), dropped: getUnsavedCardRatingDropCount(day) });
    refresh();
    window.addEventListener(CARD_RATING_QUEUE_CHANGED, refresh);
    return () => window.removeEventListener(CARD_RATING_QUEUE_CHANGED, refresh);
  }, [day]);
  if (!counts.pending && !counts.dropped) return null;
  return (
    <div role="status" className="text-sm text-text-secondary" data-testid="rating-delivery">
      {counts.pending > 0 && (
        <>
          Some feedback is waiting to send.{" "}
          <button type="button" className={QUIET} onClick={() => void flushPendingCardRatings(day)}>
            Try again
          </button>
        </>
      )}
      {counts.dropped > 0 && <p>Some feedback from this game didn’t reach us.</p>}
    </div>
  );
}

interface BoardErrorState {
  title: string;
  message: string;
  canRetry: boolean;
  showDailyLink: boolean;
}

function toInitialBoardError(raw: string | null): BoardErrorState | null {
  if (!raw) return null;
  return {
    title: "Could not load the group board.",
    message: raw,
    canRetry: true,
    showDailyLink: true,
  };
}

function describeGroupBoardError(err: unknown): BoardErrorState {
  if (err instanceof GuessApiError && err.status === 404) {
    return {
      title: "Group not found.",
      message: "That group link could not be found. Play today's cards to start a fresh group board.",
      canRetry: false,
      showDailyLink: true,
    };
  }
  if (err instanceof GuessApiError && err.status === 410) {
    return {
      title: "Group expired.",
      message: "That group link has expired. Play today's cards to start a fresh group board.",
      canRetry: false,
      showDailyLink: true,
    };
  }
  if (err instanceof GuessApiError && err.status === 429) {
    return {
      title: "Too many requests.",
      message: "Too many requests from here right now. Wait a moment and try again.",
      canRetry: true,
      showDailyLink: true,
    };
  }
  return {
    title: "Could not load the group board.",
    message: "Could not load the group board right now.",
    canRetry: true,
    showDailyLink: true,
  };
}

interface PublicBoardErrorState {
  message: string;
  canRetry: boolean;
}

function describePublicBoardError(err: unknown, dayPossessive: string): PublicBoardErrorState {
  if (err instanceof GuessApiError && err.status === 404) {
    return {
      message: "This board could not be found.",
      canRetry: false,
    };
  }
  if (err instanceof GuessApiError && err.status === 410) {
    return {
      message: "This board is no longer open.",
      canRetry: false,
    };
  }
  if (err instanceof GuessApiError && err.status === 429) {
    return {
      message: "Too many requests from here right now. Wait a moment and try again.",
      canRetry: true,
    };
  }
  return {
    message: `Could not load ${dayPossessive} board right now.`,
    canRetry: true,
  };
}

function BoardErrorBanner({
  error,
  canRetry,
  onRetry,
  onLeaveGroup,
}: {
  error: BoardErrorState;
  canRetry: boolean;
  onRetry: () => void;
  onLeaveGroup?: () => void;
}) {
  return (
    <div className={PANEL} data-testid="board-error" role="alert">
      <div className="text-sm font-black text-text-primary break-words [overflow-wrap:anywhere]" data-testid="board-error-title">
        {error.title}
      </div>
      <p className="mt-1 text-sm text-text-secondary break-words [overflow-wrap:anywhere]">{error.message}</p>
      {(canRetry || (error.showDailyLink && onLeaveGroup)) && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {canRetry && (
            <button type="button" className={QUIET} onClick={onRetry} data-testid="board-retry">
              Try again
            </button>
          )}
          {error.showDailyLink && onLeaveGroup && (
            <button
              type="button"
              className={QUIET}
              onClick={onLeaveGroup}
              data-testid="board-error-daily-link"
            >
              Play today&apos;s cards
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function PublicBoardPanel({
  pack,
  isToday,
  board,
  loading,
  error,
  myEntryIds,
  primaryEntryId,
  herePlayerCount,
  playerScoreForLuck = null,
  onPageChange,
  onRetry,
  onSendChallenge,
  challengeCopied = false,
  checklistOpen = false,
  adminModeration,
  boardReport,
  boardBlock,
  groupEntryIds,
}: {
  pack: GamePack;
  isToday: boolean;
  board: PublicBoardResponse | null;
  loading: boolean;
  error: PublicBoardErrorState | null;
  myEntryIds: Set<number>;
  primaryEntryId: number | null;
  herePlayerCount: number;
  playerScoreForLuck?: number | null;
  onPageChange: (nextPage: number) => void;
  onRetry: () => void;
  onSendChallenge?: () => void;
  challengeCopied?: boolean;
  checklistOpen?: boolean;
  adminModeration?: BoardAdminModerationProps;
  boardReport?: BoardReportProps;
  boardBlock?: BoardBlockProps;
  groupEntryIds?: Set<number>;
}) {
  const [openMenuEntryId, setOpenMenuEntryId] = useState<number | null>(null);
  const stepNames = pack.steps.map((s) => s.name);
  const dayLabel = formatDayLabel(pack.id);
  const dayPossessive = isToday ? "today's" : `${dayLabel}'s`;
  const headingText = isToday ? "Everyone today" : `Everyone on ${dayLabel}`;
  const readyBoard =
    board && typeof board.total_count === "number" && Array.isArray(board.entries) ? board : null;
  const isSoloBoard = Boolean(readyBoard && readyBoard.total_count === 1 && readyBoard.entries.length === 1);
  const confirmHere = adminModeration?.confirmTarget?.board === "public" ? adminModeration.confirmTarget : null;
  const reportConfirmHere = boardReport?.confirmTarget?.board === "public" ? boardReport.confirmTarget : null;
  const effectivePrimaryId = readyBoard?.me?.entry_id ?? primaryEntryId ?? null;
  const effectiveMyEntryIds = useMemo(() => {
    const ids = new Set(myEntryIds);
    if (typeof readyBoard?.me?.entry_id === "number" && readyBoard.me.entry_id > 0) {
      ids.add(readyBoard.me.entry_id);
    }
    return ids;
  }, [myEntryIds, readyBoard?.me?.entry_id]);
  const myRankedEntries = useMemo(() => {
    if (!readyBoard) return [];
    const seen = new Map<number, (typeof readyBoard.entries)[number]>();
    for (const entry of readyBoard.entries) {
      if (effectiveMyEntryIds.has(entry.entry_id)) {
        seen.set(entry.entry_id, entry);
      }
    }
    if (readyBoard.me && !seen.has(readyBoard.me.entry_id)) {
      seen.set(readyBoard.me.entry_id, readyBoard.me);
    }
    return Array.from(seen.values()).sort((a, b) => a.rank - b.rank || a.nickname.localeCompare(b.nickname));
  }, [readyBoard, effectiveMyEntryIds]);
  const multiHere = herePlayerCount > 1 || myRankedEntries.length > 1;
  const placeSummary = useMemo(() => {
    if (!readyBoard || isSoloBoard) return null;
    if (multiHere && myRankedEntries.length > 0) {
      return `${myRankedEntries.map((e) => `${e.nickname} finished ${formatOrdinal(e.rank)}`).join(", ")} of ${readyBoard.total_count}.`;
    }
    if (readyBoard.me) {
      return `You finished ${formatOrdinal(readyBoard.me.rank)} of ${readyBoard.total_count}.`;
    }
    return null;
  }, [readyBoard, isSoloBoard, multiHere, myRankedEntries]);
  const { visibleBoardRows, hiddenBlockedNames } = useMemo(() => {
    if (!readyBoard) {
      return {
        visibleBoardRows: [] as Array<
          | { kind: "human"; entry: PublicBoardResponse["entries"][number] }
          | { kind: "pure_luck"; entry: NonNullable<PublicBoardResponse["pure_luck"]> }
        >,
        hiddenBlockedNames: [] as string[],
      };
    }
    const items: Array<
      | { kind: "human"; entry: PublicBoardResponse["entries"][number] }
      | { kind: "pure_luck"; entry: NonNullable<PublicBoardResponse["pure_luck"]> }
    > = [];
    const hiddenNames: string[] = [];
    const hiddenKeys = new Set<string>();
    const pureLuck = readyBoard.pure_luck ?? null;
    const entries = readyBoard.entries;
    const isLastPage = readyBoard.page >= readyBoard.total_pages;
    const includePureLuck = Boolean(
      pureLuck &&
        (entries.length === 0
          ? readyBoard.page === 1
          : (readyBoard.page === 1 || pureLuck.rank >= entries[0].rank) &&
            (isLastPage || pureLuck.rank <= entries[entries.length - 1].rank)),
    );
    let inserted = false;
    for (const entry of entries) {
      const isMine = effectiveMyEntryIds.has(entry.entry_id);
      if (!isMine && boardReport?.reportedEntryIds.has(entry.entry_id)) {
        continue;
      }
      const nameKey = normalizeBlockedBoardName(entry.nickname);
      if (!isMine && nameKey && boardBlock?.blockedKeySet.has(nameKey)) {
        if (!hiddenKeys.has(nameKey)) {
          hiddenKeys.add(nameKey);
          hiddenNames.push(entry.nickname.trim());
        }
        continue;
      }
      if (
        includePureLuck &&
        !inserted &&
        pureLuck &&
        entry.points < pureLuck.points
      ) {
        items.push({ kind: "pure_luck", entry: pureLuck });
        inserted = true;
      }
      items.push({ kind: "human", entry });
    }
    if (includePureLuck && !inserted && pureLuck) {
      items.push({ kind: "pure_luck", entry: pureLuck });
    }
    return { visibleBoardRows: items, hiddenBlockedNames: hiddenNames };
  }, [readyBoard, effectiveMyEntryIds, boardBlock, boardReport]);
  return (
    <section className="rounded-3xl border-2 border-surface-border bg-surface-card p-2.5 sm:p-4 space-y-2.5" data-testid="public-board">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-black text-text-primary">{headingText}</h3>
        {readyBoard && (
          <span className="shrink-0 whitespace-nowrap text-xs font-bold tabular-nums text-text-secondary" data-testid="public-board-count">
            {readyBoard.total_count} {readyBoard.total_count === 1 ? "game" : "games"}
          </span>
        )}
      </div>

      {confirmHere && adminModeration && (
        <AdminHideConfirmStrip
          target={confirmHere}
          busy={adminModeration.busy}
          error={adminModeration.error}
          onConfirm={adminModeration.onConfirmHide}
          onCancel={adminModeration.onCancelHide}
        />
      )}

      {reportConfirmHere && boardReport && (
        <BoardReportConfirmStrip
          target={reportConfirmHere}
          busy={boardReport.busy}
          error={boardReport.error}
          onConfirm={boardReport.onConfirmReport}
          onCancel={boardReport.onCancelReport}
        />
      )}
      {boardReport?.confirmedBoard === "public" && (
        <p
          className="rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-semibold text-text-primary"
          role="status"
          data-testid="public-board-report-confirmed"
        >
          Reported and hidden.
        </p>
      )}

      {placeSummary && (
        <p
          className="rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-sm font-black text-text-primary"
          data-testid="public-board-place"
        >
          {placeSummary}
        </p>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-status-loss/35 bg-status-loss/5 p-3 space-y-2"
          data-testid="public-board-error"
        >
          <p className="text-sm font-semibold text-text-primary break-words [overflow-wrap:anywhere]">{error.message}</p>
          {error.canRetry && (
            <button type="button" className={QUIET} onClick={onRetry} data-testid="public-board-retry">
              Try again
            </button>
          )}
        </div>
      )}

      {!error && loading && !readyBoard && (
        <p className="text-sm text-text-secondary" data-testid="public-board-loading">
          Loading {dayPossessive} board…
        </p>
      )}

      {readyBoard && readyBoard.entries.length === 0 && !readyBoard.pure_luck && (
        <div
          role="status"
          className="rounded-2xl border border-surface-border bg-surface-elevated p-3 space-y-2.5"
          data-testid="public-board-empty"
        >
          <p className="text-sm text-text-secondary">
            No finished games saved on {dayPossessive} public board yet.
          </p>
          {(onSendChallenge || isToday) && (
            <div className="flex flex-wrap items-center gap-2">
              {onSendChallenge && (
                <button
                  type="button"
                  className={QUIET}
                  onClick={onSendChallenge}
                  data-testid="public-board-empty-challenge"
                >
                  {challengeCopied ? "Link copied" : "Send to a friend"}
                </button>
              )}
              {isToday && (
                <a
                  href="/guess/rodeo"
                  className={`inline-flex items-center justify-center ${QUIET}`}
                  data-testid="public-board-empty-rodeo"
                >
                  Play the Rodeo
                </a>
              )}
            </div>
          )}
        </div>
      )}

      {readyBoard && isSoloBoard ? (
        <SoloBoardInviteCard
          onSendChallenge={onSendChallenge}
          challengeCopied={challengeCopied}
          checklistOpen={checklistOpen}
          dayPossessive={dayPossessive}
          ownScore={myRankedEntries.some((entry) => entry.entry_id === readyBoard.entries[0]?.entry_id)}
        />
      ) : (
        readyBoard &&
        (readyBoard.entries.length > 0 || Boolean(readyBoard.pure_luck)) && (
          <div className="overflow-x-auto" data-testid="public-board-scroll">
            <table className="w-full text-left" data-testid="public-board-table">
            <thead>
              <tr className="text-xs font-bold min-[390px]:font-black min-[390px]:uppercase tracking-normal min-[390px]:tracking-wide text-text-secondary">
                <th className="pb-1 pr-1 font-bold min-[390px]:font-black">#</th>
                <th className="pb-1 pr-1 font-bold min-[390px]:font-black">Player</th>
                {stepNames.map((name) => (
                  <th key={name} className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">
                    {name}
                  </th>
                ))}
                <th className="pb-1 pl-1 text-right font-bold min-[390px]:font-black whitespace-nowrap">Total</th>
              </tr>
            </thead>
            <tbody>
              {visibleBoardRows.map((row) => {
                if (row.kind === "pure_luck") {
                  const pl = row.entry;
                  return (
                    <tr
                      key="public-board-pure-luck"
                      data-testid="public-board-pure-luck-row"
                      className="border-t border-surface-border align-middle bg-surface-elevated/60"
                    >
                      <td
                        className="py-1.5 pr-1 text-xs font-black tabular-nums text-text-secondary"
                        data-testid="public-board-pure-luck-rank"
                      />
                      <td className="py-1.5 pr-1">
                        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                          <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                            {pl.nickname}
                          </span>
                          <span
                            data-testid="public-board-pure-luck-pill"
                            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-surface-border bg-surface-card py-0.5 pl-1 pr-2 text-xs font-bold uppercase tracking-wide text-text-secondary"
                          >
                            <PureLuckFace
                              pose={
                                playerScoreForLuck !== null && playerScoreForLuck !== undefined
                                  ? pureLuckResultPose(playerScoreForLuck, pl.points)
                                  : "idle"
                              }
                              size={22}
                            />
                            <span>Random</span>
                          </span>
                        </span>
                      </td>
                      {stepNames.map((stepName, sIdx) => {
                        const pts = pl.step_points?.[sIdx];
                        const lbl = pl.step_labels?.[sIdx];
                        const showCount = Boolean(lbl && pts != null && lbl !== String(pts));
                        return (
                          <td
                            key={`pure-luck:${stepName}`}
                            className="py-1.5 pl-1 text-right whitespace-nowrap tabular-nums"
                          >
                            <span className="block text-xs font-bold text-text-secondary">
                              {pts != null ? pts : (lbl ?? 0)}
                            </span>
                            {showCount && <span className="block text-xs text-text-secondary">{lbl}</span>}
                          </td>
                        );
                      })}
                      <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                        {pl.points}
                      </td>
                    </tr>
                  );
                }
                const entry = row.entry;
                const isPrimary = effectivePrimaryId !== null && entry.entry_id === effectivePrimaryId;
                const isMine = effectiveMyEntryIds.has(entry.entry_id);
                const inGroup = Boolean(groupEntryIds?.has(entry.entry_id));
                const hasReported = Boolean(boardReport && boardReport.reportedEntryIds.has(entry.entry_id));
                const canReportRow = Boolean(boardReport && !isMine && !hasReported);
                const canHideRow = Boolean(adminModeration && !isMine);
                const nameKey = normalizeBlockedBoardName(entry.nickname);
                const canBlockRow = Boolean(boardBlock && !isMine && nameKey && nameKey !== "you");
                const showRowMenu = canReportRow || canHideRow || canBlockRow;
                const menuOpen = showRowMenu && openMenuEntryId === entry.entry_id;
                return (
                  <tr
                    key={entry.entry_id}
                    data-testid={isMine ? "public-board-row-me" : `public-board-row-${entry.entry_id}`}
                    className={`border-t border-surface-border align-top ${
                      isMine ? "bg-surface-elevated" : ""
                    }`}
                  >
                    <td className="py-1.5 pr-1 text-xs font-black tabular-nums text-text-secondary">
                      {entry.rank}
                    </td>
                    <td className="py-1.5 pr-1">
                      <div className="flex items-start justify-between gap-1">
                        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                          <span className="min-w-0 break-words text-xs min-[390px]:text-sm font-bold leading-tight text-text-primary">
                            {isMine && /^Player\s+\d+$/i.test(entry.nickname.trim()) ? "You" : entry.nickname}
                          </span>
                          {isMine && (
                            <span
                              className="shrink-0 rounded-full bg-text-primary px-2 py-0.5 text-xs font-black uppercase tracking-wide text-white"
                              data-testid={multiHere ? "public-board-here-badge" : isPrimary ? "public-board-you-badge" : undefined}
                            >
                              {multiHere || !isPrimary ? "Here" : "You"}
                            </span>
                          )}
                          {inGroup && (
                            <span
                              className="shrink-0 rounded-full border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-bold text-text-secondary"
                              data-testid={`public-board-group-tag-${entry.entry_id}`}
                            >
                              your group
                            </span>
                          )}
                          {entry.is_signed_in && (
                            <span
                              className="shrink-0 rounded-full border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-bold text-text-secondary"
                              data-testid={`public-board-signed-in-${entry.entry_id}`}
                            >
                              Signed in
                            </span>
                          )}
                        </span>
                        {showRowMenu && (
                          <button
                            type="button"
                            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl px-1.5 text-sm font-black text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                            aria-label={`More options for ${entry.nickname}`}
                            aria-expanded={menuOpen}
                            data-testid={`public-row-menu-${entry.entry_id}`}
                            onClick={() => setOpenMenuEntryId((prev) => (prev === entry.entry_id ? null : entry.entry_id))}
                          >
                            ⋯
                          </button>
                        )}
                      </div>
                      {hasReported && (
                        <p
                          className="mt-1 text-xs font-semibold text-text-secondary-strong"
                          role="status"
                          data-testid={`public-reported-${entry.entry_id}`}
                        >
                          Reported. Thank you.
                        </p>
                      )}
                      {menuOpen && (
                        <div
                          role="menu"
                          data-testid={`public-row-menu-panel-${entry.entry_id}`}
                          className="mt-1 inline-flex flex-nowrap items-center gap-1 whitespace-nowrap rounded-2xl border border-surface-border bg-surface-card p-1"
                        >
                          {canBlockRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              aria-label={`Block ${entry.nickname}`}
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                boardBlock!.onBlockName(entry.nickname);
                              }}
                              data-testid={`public-block-${entry.entry_id}`}
                            >
                              Block
                            </button>
                          )}
                          {canReportRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl px-2.5 text-xs font-bold text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              aria-label={`Report ${entry.nickname}`}
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                boardReport!.onRequestReport({
                                  board: "public",
                                  entryId: entry.entry_id,
                                  nickname: entry.nickname,
                                });
                              }}
                              data-testid={`public-report-${entry.entry_id}`}
                            >
                              Report
                            </button>
                          )}
                          {canHideRow && (
                            <button
                              type="button"
                              role="menuitem"
                              className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-xl border border-surface-border px-3 text-xs font-bold text-text-secondary hover:bg-surface-elevated hover:text-text-primary active:scale-95"
                              onClick={() => {
                                setOpenMenuEntryId(null);
                                adminModeration!.onRequestHide({
                                  board: "public",
                                  entryId: entry.entry_id,
                                  nickname: entry.nickname,
                                });
                              }}
                              data-testid={`public-hide-${entry.entry_id}`}
                            >
                              Hide
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                    {stepNames.map((stepName, sIdx) => {
                      const pts = entry.step_points?.[sIdx];
                      const lbl = entry.step_labels?.[sIdx];
                      const showCount = Boolean(lbl && pts != null && lbl !== String(pts));
                      return (
                        <td
                          key={`${entry.entry_id}:${stepName}`}
                          className="py-1.5 pl-1 text-right text-xs font-bold whitespace-nowrap tabular-nums text-text-secondary"
                        >
                          <span className="block">{pts != null ? pts : (lbl ?? 0)}</span>
                          {showCount && <span className="block font-normal">{lbl}</span>}
                        </td>
                      );
                    })}
                    <td className="py-1.5 pl-1 text-right text-xs min-[390px]:text-sm font-black tabular-nums text-text-primary">
                      {entry.points}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        )
      )}

      {boardBlock && (
        <BlockedNamesUndoStrip
          names={hiddenBlockedNames}
          onUnblock={boardBlock.onUnblockName}
          testIdPrefix="public"
        />
      )}

      {readyBoard && readyBoard.total_pages > 1 && (
        <div className="flex items-center justify-between gap-2 pt-1" data-testid="public-board-pager">
          <button
            type="button"
            className={QUIET}
            disabled={readyBoard.page <= 1 || loading}
            onClick={() => onPageChange(readyBoard.page - 1)}
            data-testid="public-board-prev"
          >
            Previous
          </button>
          <span className="text-xs font-bold tabular-nums text-text-secondary" data-testid="public-board-page-label">
            Page {readyBoard.page} of {readyBoard.total_pages}
          </span>
          <button
            type="button"
            className={QUIET}
            disabled={readyBoard.page >= readyBoard.total_pages || loading}
            onClick={() => onPageChange(readyBoard.page + 1)}
            data-testid="public-board-next"
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}

function AdminHiddenPanel({
  isToday,
  dayLabel,
  entries,
  busyId,
  error,
  onUnhide,
}: {
  isToday: boolean;
  dayLabel: string;
  entries: AdminHiddenEntry[];
  busyId: number | null;
  error: string | null;
  onUnhide: (entryId: number) => void;
}) {
  if (entries.length === 0 && !error) return null;
  return (
    <section className={`${PANEL} space-y-2`} data-testid="admin-hidden-panel">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-black text-text-primary">
          {isToday ? "Hidden today" : `Hidden on ${dayLabel}`}
        </h3>
        <span className="text-xs font-bold tabular-nums text-text-secondary">{entries.length}</span>
      </div>
      {error && <p className="text-xs font-semibold text-accent-danger">{error}</p>}
      <ul className="space-y-1.5">
        {entries.map((entry) => (
          <li
            key={entry.entry_id}
            className="flex items-center justify-between gap-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
            data-testid={`admin-hidden-row-${entry.entry_id}`}
          >
            <div className="min-w-0">
              <div className="break-words [overflow-wrap:anywhere] text-sm font-bold text-text-primary">
                {entry.nickname}
              </div>
              <div className="text-xs text-text-secondary">{entry.points} points</div>
            </div>
            <button
              type="button"
              className="min-h-[36px] shrink-0 rounded-xl border border-surface-border bg-surface-card px-3 text-xs font-bold text-text-primary disabled:opacity-50"
              disabled={busyId === entry.entry_id}
              onClick={() => onUnhide(entry.entry_id)}
              data-testid={`admin-unhide-${entry.entry_id}`}
            >
              {busyId === entry.entry_id ? "Putting back…" : "Put back"}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function EditionNotices({
  earlierDayNotice,
  expiredDayNotice,
}: {
  earlierDayNotice: string | null;
  expiredDayNotice: string | null;
}) {
  if (!earlierDayNotice && !expiredDayNotice) return null;
  return (
    <>
      {earlierDayNotice && (
        <div className={PANEL} data-testid="earlier-day-banner">
          <p className="text-sm font-semibold text-text-primary">{earlierDayNotice}</p>
          <a href="/guess?from=start" className="mt-1 inline-block text-sm font-black text-text-primary underline" data-testid="today-link">
            Play today&apos;s cards
          </a>
        </div>
      )}
      {expiredDayNotice && (
        <div className={PANEL} data-testid="expired-day-banner">
          <p className="text-sm font-semibold text-text-primary">{expiredDayNotice}</p>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------

const DESKTOP_GUESS_QUERY = "(min-width: 1024px)";

function subscribeDesktopGuess(onStoreChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mq = window.matchMedia(DESKTOP_GUESS_QUERY);
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", onStoreChange);
    return () => mq.removeEventListener("change", onStoreChange);
  }
  if (typeof mq.addListener === "function") {
    mq.addListener(onStoreChange);
    return () => mq.removeListener(onStoreChange);
  }
  return () => {};
}

function getDesktopGuessSnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(DESKTOP_GUESS_QUERY).matches;
}

function getDesktopGuessServerSnapshot(): boolean {
  return false;
}

/** True at Tailwind's `lg` breakpoint (`>= 1024px`) so desktop copy/layout render right on the first client frame while SSR stays `false`. */
export function useIsDesktopGuess(): boolean {
  return useSyncExternalStore(
    subscribeDesktopGuess,
    getDesktopGuessSnapshot,
    getDesktopGuessServerSnapshot,
  );
}

function replaceGroupShareAddress(group: string, day: string, includeDay: boolean): void {
  if (typeof window === "undefined") return;
  const { pathname, search, hash } = new URL(buildOutgoingShareUrl({
    path: "/guess",
    surface: "game",
    contentType: "game",
    itemId: day,
    params: includeDay ? { group, day } : { group },
    hash: window.location.hash,
  }));
  window.history.replaceState(null, "", `${pathname}${search}${hash}`);
}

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

export default function ChanceGame({
  pack,
  packVersion = null,
  onPackChangedRestart,
  initialGroupCode = null,
  isLegacyPack = false,
  isToday = true,
  autoStartFromDoor = false,
  initialGroupError = null,
  earlierDayNotice = null,
  expiredDayNotice = null,
  betCheckYesPct = null,
  examples,
  showDailyEmailReminder = SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
}: {
  pack: GamePack;
  packVersion?: string | null;
  onPackChangedRestart?: () => void;
  initialGroupCode?: string | null;
  isLegacyPack?: boolean;
  isToday?: boolean;
  autoStartFromDoor?: boolean;
  initialGroupError?: string | null;
  earlierDayNotice?: string | null;
  expiredDayNotice?: string | null;
  betCheckYesPct?: number | null;
  examples?: readonly GuessFirstScreenExample[] | null;
  showDailyEmailReminder?: boolean;
}) {
  const isDesktop = useIsDesktopGuess();
  const boardVisibilityNotice = isLegacyPack
    ? null
    : typedNamesVisibilitySentence(typedNamesNoticeScope(pack.id, isToday));
  const [hydrated, setHydrated] = useState(!autoStartFromDoor);
  const autoStartedRef = useRef(false);
  const [game, setGame] = useState<Game>(FRESH);
  const [saved, setSaved] = useState<SavedGame | null>(null);
  const [linkNote, setLinkNote] = useState<"" | "other-edition" | "unreadable">("");
  const [names, setNames] = useState<string[]>([]);
  const [nameDraft, setNameDraft] = useState("");
  const [draftState, setDraftState] = useState<{ at: string; value: number | null }>({ at: "", value: null });
  const [canShare, setCanShare] = useState(false);
  const [groupCode, setGroupCode] = useState<string | null>(initialGroupCode);
  const [suppressAutoSubmitAfterExit, setSuppressAutoSubmitAfterExit] = useState(false);
  const suppressAutoSubmitAfterExitRef = useRef(false);
  suppressAutoSubmitAfterExitRef.current = suppressAutoSubmitAfterExit;
  const [joinedGroups, setJoinedGroups] = useState<string[]>([]);
  const [groupEntries, setGroupEntries] = useState<Record<string, SavedGroupBoardEntry>>({});
  const [pendingJoinBoard, setPendingJoinBoard] = useState<boolean>(false);
  const pendingJoinBoardRef = useRef<boolean>(false);
  pendingJoinBoardRef.current = pendingJoinBoard;
  const [storedEntries, setStoredEntries] = useState<PlayerEntry[]>([]);
  const storedServerRowsRef = useRef<
    Map<number, { points: number; stepPoints: number[] | null; packVersion: string | null }>
  >(new Map());
  const lastLoadedGroupBoardRef = useRef<{
    groupCode: string;
    entries: GroupBoardEntry[];
    packVersion: string | null;
  } | null>(null);
  const [savedEntryIds, setSavedEntryIds] = useState<Record<string, number>>({});
  const [boardLoading, setBoardLoading] = useState<boolean>(Boolean(initialGroupCode && !isLegacyPack));
  const [boardError, setBoardError] = useState<BoardErrorState | null>(() => toInitialBoardError(initialGroupError));
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "conflict" | "pack_changed" | "error">("idle");
  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;
  const [packChanged, setPackChanged] = useState(false);
  const packChangedRef = useRef(false);
  const [restoreVersionMismatch, setRestoreVersionMismatch] = useState(false);
  const restoreVersionMismatchRef = useRef(false);
  const playedPackVersionRef = useRef<string | null>(normalizePackVersion(packVersion));
  const submitGenRef = useRef(0);
  const renameReqGenRef = useRef(0);
  const inFlightRenameOwnerRef = useRef<string | null>(null);
  const boardReqGenRef = useRef(0);
  const localInteractionGenRef = useRef(0);
  useEffect(() => () => {
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
  }, []);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflictName, setConflictName] = useState("");
  const [conflictOldName, setConflictOldName] = useState("");
  const [refusedBoardName, setRefusedBoardName] = useState<RefusedBoardName | null>(null);
  const refusedBoardNameRef = useRef<RefusedBoardName | null>(null);
  refusedBoardNameRef.current = refusedBoardName;
  const ownerRefusedBoardNameRef = useRef<Record<string, RefusedBoardName>>({});
  const ownerLocalGameSnapshotRef = useRef<
    Record<string, { here: PlayerEntry[]; refusedBoardName: RefusedBoardName | null; groupCode: string | null }>
  >({});
  const hydratedAuthUserKeyRef = useRef<string | null>(null);
  const [boardNameDraft, setBoardNameDraft] = useState("");
  const [boardNickname, setBoardNickname] = useState<string | null>(null);
  const [boardEntryId, setBoardEntryId] = useState<number | null>(null);
  const [accountPublicEntryId, setAccountPublicEntryId] = useState<number | null>(null);
  const accountPublicEntryIdRef = useRef<number | null>(null);
  accountPublicEntryIdRef.current = accountPublicEntryId;
  const [boardEntryKey, setBoardEntryKey] = useState<string | null>(null);
  const [linkSenderName, setLinkSenderName] = useState<string | null>(null);
  const linkSenderNameRef = useRef<string | null>(null);
  linkSenderNameRef.current = linkSenderName;
  const [linkSenderEntryId, setLinkSenderEntryId] = useState<number | null>(null);
  const linkSenderEntryIdRef = useRef<number | null>(null);
  linkSenderEntryIdRef.current = linkSenderEntryId;
  const [renameBusy, setRenameBusy] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [sendNameAsked, setSendNameAsked] = useState(false);
  const [sendNamePromptOpen, setSendNamePromptOpen] = useState(false);
  const [sendNameDraft, setSendNameDraft] = useState("");
  const [sendNameError, setSendNameError] = useState<string | null>(null);
  const [sendNameBusyHint, setSendNameBusyHint] = useState(false);
  useEffect(() => {
    if (!renameBusy || !sendNamePromptOpen) setSendNameBusyHint(false);
  }, [renameBusy, sendNamePromptOpen]);
  const [publicBoard, setPublicBoard] = useState<PublicBoardResponse | null>(null);
  const publicBoardContextRef = useRef<{
    day: string;
    authUid: string | null;
    resultOwnerUid: string | null;
    entryId: number | null;
  } | null>(null);
  const [publicBoardLoading, setPublicBoardLoading] = useState(false);
  const [publicBoardError, setPublicBoardError] = useState<PublicBoardErrorState | null>(null);
  const [publicPage, setPublicPage] = useState(1);
  const [publicRefreshTick, setPublicRefreshTick] = useState(0);
  const [showStartBoard, setShowStartBoard] = useState(false);

  const [inviteSenderFromUrl, setInviteSenderFromUrl] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState<string | null>(null);
  const [hiddenEntries, setHiddenEntries] = useState<AdminHiddenEntry[]>([]);
  const [pendingHide, setPendingHide] = useState<AdminHideTarget | null>(null);
  const [hideBusy, setHideBusy] = useState(false);
  const [unhideBusyId, setUnhideBusyId] = useState<number | null>(null);
  const [moderationError, setModerationError] = useState<string | null>(null);
  const [reportedEntryIds, setReportedEntryIds] = useState<number[]>([]);
  const [ownBoardEntryIds, setOwnBoardEntryIds] = useState<number[]>(() =>
    isLegacyPack ? [] : loadOwnBoardEntryIds(pack.id),
  );
  const [pendingReport, setPendingReport] = useState<BoardReportTarget | null>(null);
  const [reportConfirmedBoard, setReportConfirmedBoard] = useState<"group" | "public" | null>(null);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [blockedNames, setBlockedNames] = useState<string[]>(() =>
    isLegacyPack ? [] : loadBlockedBoardNames(),
  );
  const blockedNameKeySet = useMemo(
    () => new Set(blockedNames.map((n) => normalizeBlockedBoardName(n)).filter(Boolean)),
    [blockedNames],
  );
  const [cardVotes, setCardVotes] = useState<Record<string, CardRatingVote>>({});
  const [cardDownReasons, setCardDownReasons] = useState<Record<string, CardDownReason>>({});
  const [dismissedDownCards, setDismissedDownCards] = useState<Record<string, boolean>>({});
  const [returnConfig, setReturnConfig] = useState<ReturnForecastResponse>(() => defaultReturnForecastConfig(pack.id));
  const [localReturnState, setLocalReturnState] = useState<LocalReturnResolution>({
    stage: "first_session",
    line: null,
  });
  const [returnSelfForecast, setReturnSelfForecast] = useState<ReturnSelfForecast | null>(null);
  const [returnAsksAccepted, setReturnAsksAccepted] = useState<ReturnAskKind[]>([]);
  const [checklistDoneState, setChecklistDoneState] = useState<ChecklistDoneState>({});
  const [manualChallengeLink, setManualChallengeLink] = useState<string | undefined>();
  const [checklistLinkCopied, setChecklistLinkCopied] = useState(false);
  const [reminderStatus, setReminderStatus] = useState<ReminderEmailStatus>("unknown");
  const [reminderError, setReminderError] = useState<string | null>(null);
  const pendingRemindOptInRef = useRef(false);
  const reminderBusyRef = useRef(false);
  const [settledOnHomeThisVisit, setSettledOnHomeThisVisit] = useState(false);
  const resolvedPackRef = useRef<string | null>(null);
  const returnActivityRef = useRef<Set<string>>(new Set());
  // When the card in front of the current player was shown, to time the decision.
  const shownAt = useRef<{ at: string; time: number }>({ at: "", time: 0 });
  const savedKeysRef = useRef<Set<string>>(new Set());
  const boardRecoveryGenRef = useRef(0);
  const autoSubmittedRef = useRef<string | null>(null);
  const resultsBoardTrackedRef = useRef(false);
  const justFinishedRef = useRef(false);
  const resultAnnouncedRef = useRef(false);
  const groupCodeRef = useRef<string | null>(initialGroupCode);
  groupCodeRef.current = groupCode;
  const joinedGroupsRef = useRef<string[]>([]);
  joinedGroupsRef.current = joinedGroups;
  const groupEntriesRef = useRef<Record<string, SavedGroupBoardEntry>>({});
  groupEntriesRef.current = groupEntries;
  const isTodayRef = useRef(isToday);
  isTodayRef.current = isToday;

  const rememberOwnEntryIds = useCallback(
    (ids: Array<number | null | undefined>) => {
      const valid = ids.filter((id): id is number => typeof id === "number" && Number.isInteger(id) && id > 0);
      if (valid.length === 0) return;
      if (!isLegacyPack) {
        for (const id of valid) {
          saveOwnBoardEntryId(pack.id, id);
        }
      }
      setOwnBoardEntryIds((prev) => {
        let changed = false;
        const next = [...prev];
        for (const id of valid) {
          if (!next.includes(id)) {
            next.push(id);
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    },
    [isLegacyPack, pack.id],
  );
  const rememberOwnEntryIdsRef = useRef(rememberOwnEntryIds);
  rememberOwnEntryIdsRef.current = rememberOwnEntryIds;

  const dayLabel = useMemo(() => formatDayLabel(pack.id), [pack.id]);
  const dayPossessive = isToday ? "today's" : `${dayLabel}'s`;
  const cleanDraftName = useCallback(
    (raw: string) => (isLegacyPack ? cleanName(raw) : cleanDailyNickname(raw)),
    [isLegacyPack],
  );
  const total = pack.cards.length;
  const coin = useMemo(() => coinEntry(pack), [pack]);
  const [dailyCheckIn, setDailyCheckIn] = useState<DailyCheckInSpec>(() => dailyQuestionForPack(pack.id));
  const [checkInState, setCheckInState] = useState<DailyCheckInState>({ status: "open" });
  const [notifyChannelState, setNotifyChannelState] = useState<NotifyChannelState>({ status: "open" });
  const auth = useOptionalAuthContext();
  const latestAuthRef = useRef(auth);
  latestAuthRef.current = auth;
  const authUserKey = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
  const [rememberedSignedIn, setRememberedSignedIn] = useState<boolean>(false);
  useIsomorphicLayoutEffect(() => {
    setRememberedSignedIn(loadGuessLastSignedIn());
  }, []);
  useEffect(() => {
    if (!auth || !auth.isAuthAvailable || auth.isLoading) return;
    const signedIn = Boolean(auth.isAuthenticated);
    saveGuessLastSignedIn(signedIn);
    setRememberedSignedIn(signedIn);
  }, [auth, auth?.isAuthAvailable, auth?.isLoading, auth?.isAuthenticated]);
  const [hydratedFromAccount, setHydratedFromAccount] = useState(false);
  const hydratedFromAccountRef = useRef(false);
  hydratedFromAccountRef.current = hydratedFromAccount;
  const [resultOwnerUid, setResultOwnerUid] = useState<string | null>(null);
  const resultOwnerUidRef = useRef<string | null>(null);
  const ownerGroupEntriesRef = useRef<Record<string, Record<string, SavedGroupBoardEntry>>>({});
  const inFlightSaveOwnerRef = useRef<string | null>(null);
  const [accountSyncError, setAccountSyncError] = useState<string | null>(null);
  const [accountHydrateTick, setAccountHydrateTick] = useState(0);
  const rememberOwnedGroupReceipt = useCallback(
    (ownerUid: string, code: string, entry: SavedGroupBoardEntry) => {
      if (!ownerUid || !code || ownerUid === "__proto__" || ownerUid === "constructor" || ownerUid === "prototype") return;
      const prevMap = new Map(Object.entries(ownerGroupEntriesRef.current));
      const prevBucket = prevMap.get(ownerUid) ?? {};
      prevMap.set(ownerUid, withSavedGroupBoardEntry(prevBucket, code, { ...entry, ownerUid }));
      ownerGroupEntriesRef.current = Object.fromEntries(prevMap);
    },
    [],
  );
  const [accountHydrateDone, setAccountHydrateDone] = useState(false);
  const [accountStreak, setAccountStreak] = useState<number>(0);
  const [myStats, setMyStats] = useState<GuessUserStatsResponse | null>(null);
  const [myStatsLoading, setMyStatsLoading] = useState(false);
  const [myStatsError, setMyStatsError] = useState<string | null>(null);
  const myStatsReqRef = useRef(0);
  const skillProfile = useGuessSkillProfile({
    excludeDay: isLegacyPack ? null : pack.id,
  });
  const refreshAccountStreak = useCallback(async () => {
    if (!auth?.isAuthenticated || !authUserKey) return;
    try {
      const current = await fetchMyGuessGames(pack.id, { includeAnswers: false, getToken: auth.getToken });
      const latest = latestAuthRef.current;
      if (current && latest?.isAuthenticated && (latest.user?.uid || "signed-in") === authUserKey) {
        setAccountStreak(current.daily_streak ?? 0);
      }
    } catch {
      // The game is already saved. Keep the last confirmed streak if this read fails.
    }
  }, [auth, authUserKey, pack.id]);
  const refreshMyStats = useCallback(async () => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) return;
    const reqId = ++myStatsReqRef.current;
    const targetUser = authUserKey;
    setMyStatsLoading(true);
    setMyStatsError(null);
    try {
      const token = await auth.getToken();
      const latest = latestAuthRef.current;
      if (!token || reqId !== myStatsReqRef.current || !latest?.isAuthenticated || (latest.user?.uid || "signed-in") !== targetUser) {
        return;
      }
      const res = await fetchMyGuessStats(token);
      const after = latestAuthRef.current;
      if (reqId !== myStatsReqRef.current || !after?.isAuthenticated || (after.user?.uid || "signed-in") !== targetUser) {
        return;
      }
      setMyStats(res);
      setMyStatsError(res.available ? null : "Could not load your saved stats right now.");
    } catch {
      const after = latestAuthRef.current;
      if (reqId === myStatsReqRef.current && after?.isAuthenticated && (after.user?.uid || "signed-in") === targetUser) {
        setMyStatsError("Could not load your saved stats right now.");
      }
    } finally {
      if (reqId === myStatsReqRef.current) {
        setMyStatsLoading(false);
      }
    }
  }, [auth, authUserKey, isLegacyPack]);
  const prevSettledAuthUserKeyRef = useRef<string | null | undefined>(undefined);
  const authLoadingForDraftReset = Boolean(auth?.isLoading);
  useEffect(() => {
    if (inFlightRenameOwnerRef.current !== null && inFlightRenameOwnerRef.current !== authUserKey) {
      renameReqGenRef.current += 1;
      inFlightRenameOwnerRef.current = null;
      setRenameBusy(false);
      setRenameError(null);
    }
    if (authLoadingForDraftReset) return;
    if (
      prevSettledAuthUserKeyRef.current !== undefined &&
      prevSettledAuthUserKeyRef.current !== authUserKey
    ) {
      setBoardNameDraft("");
      setSendNameDraft("");
      setSendNameError(null);
      setSendNamePromptOpen(false);
      setRenameError(null);
    }
    prevSettledAuthUserKeyRef.current = authUserKey;
  }, [authUserKey, authLoadingForDraftReset]);
  const [dailyAccountSyncPending, setDailyAccountSyncPending] = useState(false);
  const [returnForecastSyncPending, setReturnForecastSyncPending] = useState(false);
  const syncedDailyKeyRef = useRef<string | null>(null);
  const confirmedPrimaryGroupSubmissionRef = useRef<{
    day: string;
    ownerUid: string | null;
    groupCode: string;
    entryId: number;
    nickname: string;
    answers: number[];
    stepTimes: number[];
    packVersion: string | null;
  } | null>(null);
  const replayedGroupLinkKeysRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    confirmedPrimaryGroupSubmissionRef.current = null;
    replayedGroupLinkKeysRef.current.clear();
  }, [pack.id, authUserKey]);

  const recordConfirmedPrimaryGroupSubmission = useCallback(
    (entry: {
      ownerUid: string | null;
      groupCode: string;
      entryId: number | null;
      nickname: string;
      answers: number[];
      stepTimes: number[];
      packVersion: string | null;
    }) => {
      if (!entry.entryId || !Number.isInteger(entry.entryId) || entry.entryId <= 0) return;
      const cleanGroup = entry.groupCode.trim();
      if (!cleanGroup) return;
      const prev = confirmedPrimaryGroupSubmissionRef.current;
      // Preserve the first confirmed submission for this day + owner so a later second group never overwrites it.
      if (!prev || prev.day !== pack.id || prev.ownerUid !== entry.ownerUid) {
        confirmedPrimaryGroupSubmissionRef.current = {
          day: pack.id,
          ownerUid: entry.ownerUid,
          groupCode: cleanGroup,
          entryId: entry.entryId,
          nickname: entry.nickname,
          answers: entry.answers,
          stepTimes: entry.stepTimes,
          packVersion: entry.packVersion,
        };
      }
      if (entry.ownerUid) {
        attachConfirmedGroupToPendingDailySave(entry.ownerUid, pack.id, entry.entryId, cleanGroup);
        savePendingDailyGroupLink(entry.ownerUid, {
          day: pack.id,
          groupCode: cleanGroup,
          entryId: entry.entryId,
          nickname: entry.nickname,
          answers: entry.answers,
          stepTimes: entry.stepTimes,
          packVersion: entry.packVersion,
        });
      }
    },
    [pack.id],
  );

  const replayConfirmedGroupLinkAfterAccountWrite = useCallback(
    async (targetUid: string, savedGame: SyncedGuessGame | null | undefined) => {
      if (!targetUid || !savedGame) return;
      if (hasCompleteDailyGroupLink(savedGame)) {
        clearPendingDailyGroupLink(targetUid, pack.id);
        return;
      }
      const memSub = confirmedPrimaryGroupSubmissionRef.current;
      const persistedSub = loadPendingDailyGroupLink(targetUid, pack.id);
      const sub =
        memSub && memSub.day === pack.id && (memSub.ownerUid === null || memSub.ownerUid === targetUid)
          ? memSub
          : persistedSub;
      if (!sub || sub.day !== pack.id) return;
      const live = latestAuthRef.current;
      if (!live?.isAuthenticated) return;
      if ((live.user?.uid || "signed-in") !== targetUid) return;
      if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return;
      const replayKey = `${targetUid}:${sub.day}:${sub.groupCode}:${sub.entryId}`;
      if (replayedGroupLinkKeysRef.current.has(replayKey)) return;
      replayedGroupLinkKeysRef.current.add(replayKey);
      const getGuardedToken = async (): Promise<string | null> => {
        const before = latestAuthRef.current;
        if (!before?.isAuthenticated) return null;
        if ((before.user?.uid || "signed-in") !== targetUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return null;
        const tok = await before.getToken().catch(() => null);
        const after = latestAuthRef.current;
        if (!after?.isAuthenticated) return null;
        if ((after.user?.uid || "signed-in") !== targetUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== targetUid) return null;
        const trimmed = typeof tok === "string" ? tok.trim() : "";
        return trimmed || null;
      };
      try {
        await submitGroupEntry(
          sub.groupCode,
          {
            day: sub.day,
            nickname: sub.nickname,
            answers: sub.answers,
            step_times: sub.stepTimes,
            ...(sub.packVersion ? { pack_version: sub.packVersion } : {}),
          },
          { getToken: getGuardedToken },
        );
        const verified = await fetchMyGuessGames(pack.id, {
          includeAnswers: false,
          getToken: getGuardedToken,
        });
        if (hasCompleteDailyGroupLink(verified?.daily_game)) {
          clearPendingDailyGroupLink(targetUid, pack.id);
        }
      } catch {
        // Keep persisted pending link so the next online event or reload retries.
      } finally {
        replayedGroupLinkKeysRef.current.delete(replayKey);
      }
    },
    [pack.id],
  );
  const gameRef = useRef(game);
  gameRef.current = game;
  const boardEntryIdRef = useRef(boardEntryId);
  boardEntryIdRef.current = boardEntryId;
  const boardEntryKeyRef = useRef(boardEntryKey);
  boardEntryKeyRef.current = boardEntryKey;
  const boardNicknameRef = useRef(boardNickname);
  boardNicknameRef.current = boardNickname;
  const initialGroupCodeRef = useRef(initialGroupCode);
  initialGroupCodeRef.current = initialGroupCode;
  const [betCheckStage, setBetCheckStage] = useState<"hidden" | "ask">("hidden");
  const [betCheckAnswer, setBetCheckAnswer] = useState<"yes" | "no" | null>(null);
  const [boardGraphsOpen, setBoardGraphsOpen] = useState(false);

  useEffect(() => {
    setBoardGraphsOpen(false);
  }, [game.index]);

  const handleBetCheck = useCallback((answer: "yes" | "no") => {
    saveBetCheckAnswer(answer);
    setBetCheckAnswer(answer);
    setBetCheckStage("hidden");
    recordFunnelStep("G", answer === "yes" ? "bet_check_yes" : "bet_check_no", { flushImmediately: true });
  }, []);

  useEffect(() => {
    const resolved = dailyQuestionForPack(pack.id);
    setDailyCheckIn(resolved);
    setCheckInState(loadDailyCheckInState(pack.id, resolved));
    setNotifyChannelState(loadNotifyChannelState());
  }, [pack.id]);

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    let cancelled = false;
    const localSel = readFirstSessionSelections(pack.id);
    setReturnSelfForecast(localSel.selfForecast);
    setReturnAsksAccepted(localSel.asksAccepted);
    setReturnForecastSyncPending(Boolean(loadPendingReturnForecastSelection(pack.id)));
    setChecklistDoneState(loadChecklistDone(pack.id));
    if (auth?.isAuthenticated) {
      void flushPendingReturnForecastSelection(pack.id, {
        isAuthenticated: true,
        getToken: auth.getToken,
      }).then((res) => {
        if (!cancelled) setReturnForecastSyncPending(res.pending);
      });
    }
    void fetchReturnForecast(pack.id).then((cfg) => {
      if (cancelled) return;
      setReturnConfig(cfg);
      if (cfg.self_forecast) setReturnSelfForecast(cfg.self_forecast);
      if (Array.isArray(cfg.asks_accepted) && cfg.asks_accepted.length > 0) {
        setReturnAsksAccepted((prev) => {
          const merged = [...prev];
          for (const ask of cfg.asks_accepted ?? []) {
            if (!merged.includes(ask)) merged.push(ask);
          }
          return merged;
        });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [pack.id, isToday, isLegacyPack, auth?.isAuthenticated, auth?.getToken]);

  useEffect(() => {
    recordFunnelStep("G", "arrived");
    checkAndRecordFunnelReturn("G");
  }, [pack.id]);

  const saveInFlightRef = useRef(false);
  const [browserSaved, setBrowserSaved] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [inlineLeaderboardOpen, setInlineLeaderboardOpen] = useState(false);
  const everyoneTodayRef = useRef<HTMLDivElement | null>(null);

  const doneCardsCount = game.here[0]?.guesses.filter((g) => g !== null).length ?? 0;
  const liveReturnForecast = useMemo(
    () =>
      evaluateReturnForecast(returnConfig, {
        easy_finished: doneCardsCount >= pack.perRound || game.phase === "round" || game.phase === "results",
        all_finished: game.phase === "results" || doneCardsCount >= total,
        self_forecast: returnSelfForecast,
        asks_accepted: returnAsksAccepted,
      }),
    [returnConfig, doneCardsCount, pack.perRound, game.phase, total, returnSelfForecast, returnAsksAccepted],
  );

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    if (resolvedPackRef.current !== pack.id) {
      resolvedPackRef.current = pack.id;
      setSettledOnHomeThisVisit(false);
      setLocalReturnState(resolveLocalReturnStage(pack.id, liveReturnForecast.pct));
    } else if (localReturnState.stage === "first_session") {
      updateFirstSessionReturnPct(pack.id, liveReturnForecast.pct);
    }
  }, [isLegacyPack, isToday, pack.id, liveReturnForecast.pct, localReturnState.stage]);

  const effectiveReturnStage: ReturnForecastStage =
    !isToday
      ? "done"
      : returnConfig.mode === "account" && returnConfig.stage === "first_return"
        ? "first_return"
        : localReturnState.stage === "done"
          ? "done"
          : returnConfig.mode === "account"
            ? (returnConfig.stage ?? "first_session")
            : localReturnState.stage;

  useEffect(() => {
    if (isLegacyPack || !isToday) return;
    if (effectiveReturnStage !== "first_session") return;
    const stages: Array<"started" | "easy_finished" | "all_finished"> = [];
    if (doneCardsCount >= 1) stages.push("started");
    if (doneCardsCount >= pack.perRound || game.phase === "round" || game.phase === "results") stages.push("easy_finished");
    if (game.phase === "results" || doneCardsCount >= total) stages.push("all_finished");
    for (const stage of stages) {
      const key = `${pack.id}:${stage}`;
      if (!returnActivityRef.current.has(key)) {
        returnActivityRef.current.add(key);
        void recordReturnForecastPlayActivity(pack.id, stage);
      }
    }
  }, [
    isLegacyPack,
    isToday,
    pack.id,
    pack.perRound,
    total,
    doneCardsCount,
    game.phase,
    returnConfig.mode,
    returnConfig.stage,
    effectiveReturnStage,
  ]);

  const returnSettlementLine =
    effectiveReturnStage !== "first_return"
      ? null
      : returnConfig.mode === "account"
        ? (returnConfig.yesterday?.line ?? null)
        : localReturnState.line;

  const showingReturnLine =
    hydrated &&
    Boolean(returnSettlementLine) &&
    !isLegacyPack &&
    (game.phase === "home" || (game.phase === "results" && !settledOnHomeThisVisit));
  useEffect(() => {
    if (!showingReturnLine) return;
    const acknowledge = () => {
      if (document.visibilityState === "hidden") return;
      markLocalReturnGradeShown(pack.id);
      const key = `${pack.id}:grade_shown`;
      if (returnConfig.mode === "account" && !returnActivityRef.current.has(key)) {
        returnActivityRef.current.add(key);
        void recordReturnForecastPlayActivity(pack.id, "grade_shown");
      }
    };
    acknowledge();
    document.addEventListener("visibilitychange", acknowledge);
    return () => document.removeEventListener("visibilitychange", acknowledge);
  }, [showingReturnLine, pack.id, returnConfig.mode]);

  const chooseReturnSelfForecast = useCallback(
    (choice: ReturnSelfForecast) => {
      if (isLegacyPack || effectiveReturnStage !== "first_session") return;
      setReturnSelfForecast(choice);
      saveFirstSessionSelfForecast(pack.id, choice);
      void recordReturnForecastSelection(
        pack.id,
        { self_forecast: choice },
        { isAuthenticated: Boolean(auth?.isAuthenticated), getToken: auth?.getToken },
      ).then((res) => {
        if (res.mode === "account") {
          setReturnForecastSyncPending(!res.ok);
        }
      });
    },
    [isLegacyPack, effectiveReturnStage, pack.id, auth],
  );

  const retryReturnForecastSync = useCallback(() => {
    if (isLegacyPack) return;
    void flushPendingReturnForecastSelection(pack.id, {
      isAuthenticated: Boolean(auth?.isAuthenticated),
      getToken: auth?.getToken,
    }).then((res) => {
      setReturnForecastSyncPending(res.pending);
    });
  }, [isLegacyPack, pack.id, auth]);

  const acceptReturnAsk = useCallback(
    (ask: ReturnAskKind) => {
      if (isLegacyPack || effectiveReturnStage !== "first_session") return;
      setReturnAsksAccepted((prev) => (prev.includes(ask) ? prev : [...prev, ask]));
      saveFirstSessionAskAccepted(pack.id, ask);
      void recordReturnForecastSelection(pack.id, { ask_accepted: ask });
    },
    [isLegacyPack, effectiveReturnStage, pack.id],
  );

  const answerNotifyChannel = useCallback(
    (answerValue: "app_notification" | "email" | "dont") => {
      if (isComeBackAskHiddenForPack(notifyChannelState, pack.id)) return;
      const effectiveAnswer = effectiveComeBackAskAnswer(notifyChannelState, pack.id);
      if (
        effectiveAnswer !== null &&
        notifyChannelState.status === "answered" &&
        effectiveAnswer === answerValue &&
        notifyChannelState.day === pack.id
      ) {
        return;
      }
      const alreadyCountedApp =
        notifyChannelState.status === "answered" &&
        (Boolean(notifyChannelState.appCounted) || notifyChannelState.answer === "app_notification");
      const nextState = {
        status: "answered" as const,
        answer: answerValue,
        day: pack.id,
        ...(alreadyCountedApp || answerValue === "app_notification" ? { appCounted: true } : {}),
      };
      setNotifyChannelState(nextState);
      saveNotifyChannelState(nextState);
      if (answerValue === "app_notification" && alreadyCountedApp) {
        return;
      }
      if (answerValue !== "dont" && effectiveAnswer === answerValue) {
        return;
      }
      const tellStep =
        answerValue === "app_notification"
          ? "tell_app"
          : answerValue === "email"
            ? "tell_email"
            : "tell_none";
      recordFunnelStep("G", tellStep, { flushImmediately: true });
      trackGuessDailyPrompt({
        guess_day: pack.id,
        prompt_topic: NOTIFY_CHANNEL_SPEC.topic,
        prompt_answer: answerValue,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [notifyChannelState, pack.id, groupCode, isLegacyPack],
  );

  const answerDailyCheckIn = useCallback(
    (answerValue: string) => {
      if (checkInState.status !== "open") return;
      const nextState: DailyCheckInState = { status: "answered", answer: answerValue };
      setCheckInState(nextState);
      saveDailyCheckInState(pack.id, dailyCheckIn, nextState);
      trackGuessDailyPrompt({
        guess_day: pack.id,
        prompt_topic: dailyCheckIn.topic,
        prompt_answer: answerValue,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [checkInState.status, pack.id, dailyCheckIn, groupCode, isLegacyPack],
  );

  const skipDailyCheckIn = useCallback(() => {
    if (checkInState.status !== "open") return;
    const nextState: DailyCheckInState = { status: "skipped" };
    setCheckInState(nextState);
    saveDailyCheckInState(pack.id, dailyCheckIn, nextState);
  }, [checkInState.status, pack.id, dailyCheckIn]);

  const handleGetAppTap = useCallback(
    (surface: "checklist" | "results_card") => {
      setChecklistDoneState(saveChecklistDone(pack.id, { getApp: true }));
      recordFunnelStep("G", "get_app_tap", { flushImmediately: true });
      trackGuessGetAppTap({
        guess_day: pack.id,
        surface,
        campaign: APP_STORE_CAMPAIGNS.gameGetTheApp,
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    },
    [pack.id, groupCode, isLegacyPack],
  );

  const markPackChanged = useCallback(
    (_options?: { hideScores?: boolean }) => {
      submitGenRef.current += 1;
      renameReqGenRef.current += 1;
      setRenameBusy(false);
      saveStatusRef.current = "pack_changed";
      setSaveStatus("pack_changed");
      setSaveError(DAILY_PACK_CHANGED_COPY);
      packChangedRef.current = true;
      setPackChanged(true);
      setPendingJoinBoard(false);
      restoreVersionMismatchRef.current = true;
      setRestoreVersionMismatch(true);
      if (!isLegacyPack && gameRef.current.phase !== "home") {
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          packChanged: true,
          groupCode: groupCodeRef.current,
          joinedGroups: joinedGroupsRef.current,
          groupEntries: groupEntriesRef.current,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
          boardNickname: boardNicknameRef.current,
          boardEntryId: boardEntryIdRef.current,
          boardEntryKey: boardEntryKeyRef.current,
          linkSenderName: linkSenderNameRef.current,
          linkSenderEntryId: linkSenderEntryIdRef.current,
          ...gameRef.current,
        });
      }
    },
    [isLegacyPack, pack.id],
  );

  const applyStoredBoardResponse = useCallback(
    (entries: GroupBoardEntry[], respPackVersion?: string | null) => {
      const normalizedVersion = normalizePackVersion(respPackVersion);
      const nextMeta = new Map<
        number,
        { points: number; stepPoints: number[] | null; packVersion: string | null }
      >();
      for (const entry of entries) {
        if (
          typeof entry.entry_id === "number" &&
          entry.entry_id > 0 &&
          typeof entry.points === "number" &&
          Number.isFinite(entry.points)
        ) {
          const stepPoints =
            Array.isArray(entry.step_points) &&
            entry.step_points.length === pack.steps.length &&
            entry.step_points.every((v) => typeof v === "number" && Number.isFinite(v))
              ? entry.step_points.slice()
              : null;
          nextMeta.set(entry.entry_id, { points: entry.points, stepPoints, packVersion: normalizedVersion });
        }
      }
      storedServerRowsRef.current = nextMeta;
      setStoredEntries(entries.map((entry) => groupEntryToPlayerEntry(pack, entry)));
    },
    [pack],
  );

  const storedEntryConflictsWithLocal = useCallback(
    (entry: PlayerEntry, localPlayer: PlayerEntry): boolean => {
      const meta = typeof entry.entryId === "number" && entry.entryId > 0 ? storedServerRowsRef.current.get(entry.entryId) : undefined;
      if (!meta) return Boolean(playedPackVersionRef.current);
      if (packVersionsConflict(playedPackVersionRef.current, meta.packVersion)) return true;
      if (playedPackVersionRef.current && !meta.packVersion) return true;
      if (Boolean(playedPackVersionRef.current || meta.packVersion)) {
        if (meta.points !== totalPoints(pack, localPlayer)) return true;
        if (
          !meta.stepPoints ||
          meta.stepPoints.length !== pack.steps.length ||
          meta.stepPoints.some((val, idx) => val !== stepScore(pack, localPlayer, idx).points)
        ) {
          return true;
        }
      }
      return false;
    },
    [pack],
  );

  const hasGroupBoardDisagreement = useCallback(
    (
      entries: GroupBoardEntry[],
      respVersion: string | null,
      herePlayers: PlayerEntry[],
      codeMeta: SavedGroupBoardEntry | undefined,
      fallbackEntryId: number | null,
    ): boolean => {
      if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
        return true;
      }
      const checkEntryDisagreement = Boolean(playedPackVersionRef.current || respVersion);
      if (!checkEntryDisagreement || herePlayers.length === 0) return false;
      for (const player of herePlayers) {
        const pComplete =
          player.guesses.length === pack.cards.length &&
          player.guesses.every((g) => typeof g === "number");
        if (!pComplete) continue;
        const isUnnamed = player.name.trim().toLowerCase() === "you";
        const targetEntryId = isUnnamed
          ? (codeMeta?.entryId ?? fallbackEntryId ?? player.entryId ?? null)
          : (player.entryId ?? null);
        if (!targetEntryId) continue;
        const ownRow = entries.find((e) => e.entry_id === targetEntryId);
        if (!ownRow) continue;
        const pAnswers = player.guesses.map((g) => (typeof g === "number" ? g : 0));
        const pScore = totalPoints(pack, player);
        const pStepPoints = pack.steps.map((_, s) => stepScore(pack, player, s).points);
        if (boardEntryDisagrees(pack, ownRow, pAnswers, pScore, pStepPoints)) {
          return true;
        }
      }
      return false;
    },
    [pack],
  );

  const loadBoard = useCallback(
    async (code: string) => {
      if (isLegacyPack) return;
      const reqGen = ++boardReqGenRef.current;
      setBoardLoading(true);
      setBoardError(null);
      try {
        const resp = await fetchGroupBoard(code, pack.id);
        if (reqGen !== boardReqGenRef.current) return;
        const respVersion = normalizePackVersion(resp.pack_version);
        lastLoadedGroupBoardRef.current = {
          groupCode: code,
          entries: resp.entries,
          packVersion: respVersion,
        };
        if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
          markPackChanged({ hideScores: true });
          return;
        }
        const currentGame = gameRef.current;
        const activeMeta = groupEntriesRef.current[code];
        const currentOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        const foreignOrPendingAuthReceipt = Boolean(
          activeMeta?.ownerUid &&
            (activeMeta.ownerUid !== currentOwnerUid ||
              (resultOwnerUidRef.current !== null && activeMeta.ownerUid !== resultOwnerUidRef.current)),
        );
        if (
          !foreignOrPendingAuthReceipt &&
          currentGame.phase === "results" &&
          hasGroupBoardDisagreement(
            resp.entries,
            respVersion,
            currentGame.here,
            activeMeta,
            boardEntryIdRef.current,
          )
        ) {
          markPackChanged({ hideScores: true });
          return;
        }
        applyStoredBoardResponse(resp.entries, resp.pack_version);
      } catch (err) {
        if (reqGen !== boardReqGenRef.current) return;
        setBoardError(describeGroupBoardError(err));
      } finally {
        if (reqGen === boardReqGenRef.current) setBoardLoading(false);
      }
    },
    [pack, isLegacyPack, applyStoredBoardResponse, markPackChanged, hasGroupBoardDisagreement],
  );

  const leaveFailedGroup = useCallback(() => {
    const leavingCode = groupCodeRef.current ?? initialGroupCode ?? "__left__";
    const suppress = gameRef.current.phase === "results";
    clearPendingGroup(pack.id);
    if (!isLegacyPack) {
      saveLeftFailedGroup(pack.id, leavingCode, suppress);
    }
    suppressAutoSubmitAfterExitRef.current = suppress;
    setSuppressAutoSubmitAfterExit(suppress);
    groupCodeRef.current = null;
    setGroupCode(null);
    setPendingJoinBoard(false);
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    setBoardError(null);
    setBoardLoading(false);
    if (typeof window !== "undefined" && window.history?.replaceState) {
      try {
        const nextParams = new URLSearchParams(window.location.search);
        nextParams.delete("group");
        const nextSearch = nextParams.toString();
        window.history.replaceState(
          null,
          "",
          `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ""}${window.location.hash}`,
        );
      } catch {
        // Restricted history environments still exit the failed group cleanly in state.
      }
    }
  }, [initialGroupCode, isLegacyPack, pack.id]);

  // Read the link, the group board, and anything kept on this phone synchronously before first paint.
  useIsomorphicLayoutEffect(() => {
    const decoded = decodeGroup(pack, window.location.hash);
    const fromLink = decoded.ok ? decoded.players : [];
    const searchParams = new URLSearchParams(window.location.search);
    const rawSender = searchParams.get("n");
    const cleanedSender = rawSender ? cleanDailyNickname(rawSender) : "";
    const validSender =
      cleanedSender && cleanedSender.toLowerCase() !== "you" ? cleanedSender : null;
    setInviteSenderFromUrl(validSender);
    const rawSenderEntry = searchParams.get("e");
    const parsedSenderEntry =
      rawSenderEntry && /^\d+$/.test(rawSenderEntry.trim()) ? Number(rawSenderEntry.trim()) : null;
    const validSenderEntryId =
      parsedSenderEntry !== null && Number.isSafeInteger(parsedSenderEntry) && parsedSenderEntry > 0
        ? parsedSenderEntry
        : null;
    if (!decoded.ok && decoded.reason !== "none") setLinkNote(decoded.reason);
    const urlSender = initialGroupCode ? validSender : null;
    const urlSenderEntryId = initialGroupCode ? validSenderEntryId : null;
    const local = loadGame(pack);
    const leftFailed = !isLegacyPack ? loadLeftFailedGroup(pack.id) : null;
    const effectiveLocalGroupCode =
      local?.groupCode && leftFailed?.code && local.groupCode === leftFailed.code
        ? null
        : (local?.groupCode ?? null);
    const effectiveLocal = local ? { ...local, groupCode: effectiveLocalGroupCode } : null;
    const suppressAfterExit = Boolean(
      !initialGroupCode && leftFailed?.suppressAutoSubmit && effectiveLocal?.phase === "results",
    );
    suppressAutoSubmitAfterExitRef.current = suppressAfterExit;
    setSuppressAutoSubmitAfterExit(suppressAfterExit);
    const rawRestoredGroupEntries = effectiveLocal?.groupEntries ?? {};
    const restoredGroupEntries: Record<string, SavedGroupBoardEntry> = {};
    const confirmedGroupCodes = new Set<string>();
    const confirmedGroupEntries: Record<string, SavedGroupBoardEntry> = {};
    const localHere = effectiveLocal?.here ?? [];
    const completeLocalHere = localHere.filter(
      (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
    );
    const isPositiveIntId = (value: unknown): value is number =>
      typeof value === "number" && Number.isInteger(value) && value > 0;
    const sanitizeGroupEntryForHere = (rawEntry: SavedGroupBoardEntry): SavedGroupBoardEntry => {
      if (completeLocalHere.length <= 1 || !rawEntry.playerEntryIds) {
        return rawEntry;
      }
      const nextPlayerEntryIds: Record<string, number> = {};
      const seenIds = new Set<number>();
      let changed = false;
      const orderedKeys: string[] = [];
      for (const p of localHere) {
        const k = p.name.trim().toLowerCase();
        if (k && !orderedKeys.includes(k)) orderedKeys.push(k);
      }
      for (const k of Object.keys(rawEntry.playerEntryIds)) {
        if (!orderedKeys.includes(k)) orderedKeys.push(k);
      }
      const firstPlayer = localHere[0];
      const firstKey = firstPlayer?.name.trim().toLowerCase() ?? "";
      const firstHasExplicit = Boolean(firstKey && isPositiveIntId(rawEntry.playerEntryIds[firstKey]));
      if (
        !firstHasExplicit &&
        firstPlayer &&
        completeLocalHere.includes(firstPlayer) &&
        isPositiveIntId(rawEntry.entryId) &&
        (firstKey === "you" || !rawEntry.nickname || rawEntry.nickname.trim().toLowerCase() === firstKey)
      ) {
        seenIds.add(rawEntry.entryId);
      }
      for (const k of orderedKeys) {
        if (!(k in rawEntry.playerEntryIds)) continue;
        const val = rawEntry.playerEntryIds[k];
        if (!isPositiveIntId(val) || seenIds.has(val)) {
          changed = true;
          continue;
        }
        seenIds.add(val);
        nextPlayerEntryIds[k] = val;
      }
      return changed ? { ...rawEntry, playerEntryIds: nextPlayerEntryIds } : rawEntry;
    };
    for (const [code, rawEntry] of Object.entries(rawRestoredGroupEntries)) {
      restoredGroupEntries[code] = sanitizeGroupEntryForHere(rawEntry);
    }
    const hasConfirmedHereEntryId =
      completeLocalHere.length > 1
        ? completeLocalHere.every((p) => isPositiveIntId(p.entryId)) &&
          new Set(completeLocalHere.map((p) => p.entryId)).size === completeLocalHere.length
        : localHere.some((p) => isPositiveIntId(p.entryId));
    const playerEntryIdInEntry = (
      player: PlayerEntry,
      idx: number,
      entry: SavedGroupBoardEntry,
    ): number | null => {
      const pKey = player.name.trim().toLowerCase();
      const mapped = entry.playerEntryIds?.[pKey];
      if (isPositiveIntId(mapped)) return mapped;
      if (
        idx === 0 &&
        isPositiveIntId(entry.entryId) &&
        (pKey === "you" || !entry.nickname || entry.nickname.trim().toLowerCase() === pKey)
      ) {
        return entry.entryId;
      }
      return null;
    };
    const entryHasConfirmedReceipt = (entry: SavedGroupBoardEntry | undefined): boolean => {
      if (!entry) return false;
      if (completeLocalHere.length > 1) {
        const usedIds = new Set<number>();
        for (const p of completeLocalHere) {
          const id = playerEntryIdInEntry(p, localHere.indexOf(p), entry);
          if (!isPositiveIntId(id) || usedIds.has(id)) return false;
          usedIds.add(id);
        }
        return true;
      }
      if (isPositiveIntId(entry.entryId)) return true;
      if (entry.playerEntryIds && Object.values(entry.playerEntryIds).some(isPositiveIntId)) {
        return true;
      }
      return false;
    };
    for (const [code, entry] of Object.entries(restoredGroupEntries)) {
      if (entryHasConfirmedReceipt(entry)) {
        confirmedGroupCodes.add(code);
        confirmedGroupEntries[code] = entry;
      }
    }
    if (
      effectiveLocalGroupCode &&
      (completeLocalHere.length > 1
        ? hasConfirmedHereEntryId
        : isPositiveIntId(effectiveLocal?.boardEntryId) || hasConfirmedHereEntryId)
    ) {
      confirmedGroupCodes.add(effectiveLocalGroupCode);
    }
    const priorJoined = Array.from(confirmedGroupCodes);
    setJoinedGroups(priorJoined);
    joinedGroupsRef.current = priorJoined;
    setGroupEntries(restoredGroupEntries);
    groupEntriesRef.current = restoredGroupEntries;
    const restoredByOwner = new Map<string, Record<string, SavedGroupBoardEntry>>(
      Object.entries(effectiveLocal?.groupEntriesByOwner ?? {}),
    );
    for (const [gCode, entry] of Object.entries(restoredGroupEntries)) {
      if (entry.ownerUid) {
        const prevBucket = restoredByOwner.get(entry.ownerUid) ?? {};
        restoredByOwner.set(entry.ownerUid, withSavedGroupBoardEntry(prevBucket, gCode, entry));
      }
    }
    ownerGroupEntriesRef.current = Object.fromEntries(restoredByOwner);
    const fallbackOwnedEntry = effectiveLocalGroupCode
      ? restoredGroupEntries[effectiveLocalGroupCode]
      : Object.values(restoredGroupEntries).find(
          (e) =>
            Boolean(e.ownerUid) &&
            (e.entryId === effectiveLocal?.boardEntryId ||
              (effectiveLocal?.here[0]?.entryId && e.entryId === effectiveLocal.here[0].entryId)),
        );
    const restoredResultOwner = effectiveLocal?.resultOwnerUid ?? fallbackOwnedEntry?.ownerUid ?? null;
    resultOwnerUidRef.current = restoredResultOwner;
    setResultOwnerUid(restoredResultOwner);
    setShowStartBoard(false);
    setSendNameAsked(hasAnsweredSendNameAsk());

    if (effectiveLocal) {
      rememberOwnEntryIdsRef.current([
        effectiveLocal.boardEntryId,
        ...Object.values(restoredGroupEntries).flatMap((e) => [
          e.entryId,
          ...Object.values(e.playerEntryIds ?? {}),
        ]),
        ...effectiveLocal.here.map((p) => p.entryId),
        ...effectiveLocal.link.map((p) => p.entryId),
      ]);
    }
    if (effectiveLocal && effectiveLocal.phase !== "home") {
      const savedVersion = normalizePackVersion(effectiveLocal.packVersion);
      const currentVersion = normalizePackVersion(packVersion);
      const versionMismatch = !isLegacyPack && packVersionsConflict(savedVersion, currentVersion);
      playedPackVersionRef.current = savedVersion;
      if (versionMismatch || effectiveLocal.packChanged) {
        saveStatusRef.current = "pack_changed";
        setSaveStatus("pack_changed");
        setSaveError(DAILY_PACK_CHANGED_COPY);
        packChangedRef.current = true;
        setPackChanged(true);
        setPendingJoinBoard(false);
        restoreVersionMismatchRef.current = true;
        setRestoreVersionMismatch(true);
      }
      if (versionMismatch && effectiveLocal.phase !== "results") {
        setSaved(null);
        setLinkSenderName(urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null)));
        setLinkSenderEntryId(
          urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null)),
        );
        setGame((g) => ({ ...g, link: fromLink }));
      } else {
        const extra = mergeFromLink([...effectiveLocal.here, ...effectiveLocal.link], fromLink);
        const localLinks = [...effectiveLocal.link, ...extra];
        const isPartialGroupReceipt = Boolean(
          initialGroupCode &&
            restoredGroupEntries[initialGroupCode] &&
            !confirmedGroupCodes.has(initialGroupCode),
        );
        const preserveUnconfirmedForVisit = Boolean(
          initialGroupCode &&
            !isPartialGroupReceipt &&
            (effectiveLocal.refusedBoardName?.groupCode === initialGroupCode ||
              ((effectiveLocal.joinedGroups ?? []).length === 0 &&
                effectiveLocalGroupCode === initialGroupCode &&
                effectiveLocal.here.some((p) => p.name.trim().toLowerCase() !== "you"))),
        );
        const effectiveLocalForVisit = preserveUnconfirmedForVisit
          ? effectiveLocal
          : {
              ...effectiveLocal,
              groupCode:
                effectiveLocalGroupCode && confirmedGroupCodes.has(effectiveLocalGroupCode)
                  ? effectiveLocalGroupCode
                  : null,
              joinedGroups: priorJoined,
              groupEntries: confirmedGroupEntries,
            };
        const visit = evaluateGroupVisitOnResults(isLegacyPack, effectiveLocalForVisit, initialGroupCode);
        if (visit.restoreResults) {
          const targetGroupCode = initialGroupCode ?? effectiveLocalGroupCode ?? null;
          const targetGroupMeta = targetGroupCode ? restoredGroupEntries[targetGroupCode] : undefined;
          const matchesSameGroup =
            Boolean(targetGroupCode) &&
            (!effectiveLocalGroupCode || effectiveLocalGroupCode === targetGroupCode);
          const matchesSingleGroupFallback = !visit.needsAddTap
            ? matchesSameGroup
            : Boolean(targetGroupCode && effectiveLocalGroupCode && effectiveLocalGroupCode === targetGroupCode);
          const restoredNick =
            targetGroupMeta?.nickname ?? (matchesSingleGroupFallback ? (effectiveLocal.boardNickname ?? null) : null);
          const restoredEntryId =
            targetGroupMeta?.entryId ?? (matchesSingleGroupFallback ? (effectiveLocal.boardEntryId ?? null) : null);
          const restoredEntryKey =
            targetGroupMeta?.entryKey ?? (matchesSingleGroupFallback ? (effectiveLocal.boardEntryKey ?? null) : null);
          const seenHereIds = new Set<number>();
          const restoredHere = effectiveLocal.here.map((p, idx) => {
            const pKey = p.name.trim().toLowerCase();
            let resolvedId: number | undefined;
            if (idx === 0 && pKey === "you") {
              resolvedId = restoredEntryId ?? undefined;
            } else {
              const groupPlayerId = targetGroupMeta?.playerEntryIds?.[pKey];
              if (typeof groupPlayerId === "number" && Number.isInteger(groupPlayerId) && groupPlayerId > 0) {
                resolvedId = groupPlayerId;
              } else if (
                idx === 0 &&
                targetGroupMeta?.entryId &&
                targetGroupMeta.nickname?.trim().toLowerCase() === pKey
              ) {
                resolvedId = targetGroupMeta.entryId;
              } else {
                resolvedId = matchesSingleGroupFallback ? p.entryId : undefined;
              }
            }
            if (typeof resolvedId === "number" && Number.isInteger(resolvedId) && resolvedId > 0) {
              if (seenHereIds.has(resolvedId)) {
                return { ...p, entryId: undefined };
              }
              seenHereIds.add(resolvedId);
              return { ...p, entryId: resolvedId };
            }
            return { ...p, entryId: undefined };
          });
          const restoredResultsGame: Game = {
            phase: "results",
            index: effectiveLocal.index,
            turn: effectiveLocal.turn,
            here: restoredHere,
            link: localLinks,
          };
          gameRef.current = restoredResultsGame;
          setGame(restoredResultsGame);
          setRefusedBoardName(effectiveLocal.refusedBoardName ?? null);
          const nextPendingJoin = versionMismatch || effectiveLocal.packChanged ? false : visit.needsAddTap;
          pendingJoinBoardRef.current = nextPendingJoin;
          setPendingJoinBoard(nextPendingJoin);
          setBoardNickname(restoredNick);
          boardNicknameRef.current = restoredNick;
          setBoardEntryId(restoredEntryId);
          boardEntryIdRef.current = restoredEntryId;
          setBoardEntryKey(restoredEntryKey);
          boardEntryKeyRef.current = restoredEntryKey;
          if (restoredEntryId) {
            const nickKey = restoredNick?.trim().toLowerCase();
            setSavedEntryIds((prev) => ({
              ...prev,
              you: restoredEntryId,
              ...(nickKey ? { [nickKey]: restoredEntryId } : {}),
            }));
          }
          const nextSenderName = urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null));
          const nextSenderEntryId =
            urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null));
          setLinkSenderName(nextSenderName);
          setLinkSenderEntryId(nextSenderEntryId);
          if (!versionMismatch && !effectiveLocal.packChanged && !initialGroupCode && effectiveLocalGroupCode) {
            setGroupCode(effectiveLocalGroupCode);
            replaceGroupShareAddress(effectiveLocalGroupCode, pack.id, !isTodayRef.current);
            void loadBoard(effectiveLocalGroupCode);
          }
        } else {
          setSaved({ ...effectiveLocal, link: localLinks });
          const nextSenderName = urlSender ?? (urlSenderEntryId ? null : (effectiveLocal.linkSenderName ?? null));
          const nextSenderEntryId =
            urlSenderEntryId ??
            (urlSender && urlSender !== effectiveLocal.linkSenderName ? null : (effectiveLocal.linkSenderEntryId ?? null));
          setLinkSenderName(nextSenderName);
          setLinkSenderEntryId(nextSenderEntryId);
          setGame((g) => ({ ...g, link: fromLink }));
        }
      }
    } else {
      resultOwnerUidRef.current = null;
      setResultOwnerUid(null);
      playedPackVersionRef.current = normalizePackVersion(packVersion);
      setLinkSenderName(urlSender);
      setLinkSenderEntryId(urlSenderEntryId);
      if (autoStartFromDoor && !initialGroupCode && fromLink.length === 0) {
        if (!isLegacyPack) clearLeftFailedGroup(pack.id);
        suppressAutoSubmitAfterExitRef.current = false;
        setSuppressAutoSubmitAfterExit(false);
        setBetCheckAnswer(null);
        setBetCheckStage(hasAnsweredBetCheck() ? "hidden" : "ask");
        if (!autoStartedRef.current) {
          autoStartedRef.current = true;
          trackGuessGameStart({
            guess_day: pack.id,
            player_count: 1,
            has_group: false,
            is_legacy_pack: isLegacyPack,
          });
        }
        setGame({ phase: "play", index: 0, turn: 0, here: [emptyEntry(pack, "You", "here")], link: fromLink });
      } else {
        setGame((g) => ({ ...g, link: fromLink }));
      }
    }
    if (initialGroupCode && !isLegacyPack) {
      void loadBoard(initialGroupCode);
    }
    const rememberedName = loadLastPlayerName();
    if (rememberedName) {
      setNameDraft((prev) => prev || rememberedName);
    }
    setCanShare(typeof navigator !== "undefined" && typeof navigator.share === "function");
    setHydrated(true);
  }, [pack, packVersion, initialGroupCode, isLegacyPack, loadBoard, autoStartFromDoor]);

  useEffect(() => {
    if (
      !resultAnnouncedRef.current &&
      (game.phase === "reveal" || game.phase === "round" || game.phase === "results")
    ) {
      resultAnnouncedRef.current = true;
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event(GUESS_FIRST_RESULT_EVENT));
      }
    }
  }, [game.phase]);

  useEffect(() => {
    if (game.phase !== "home") {
      const unconfirmedResultsGroup =
        game.phase === "results" &&
        Boolean(groupCode) &&
        !joinedGroups.includes(groupCode as string) &&
        !groupEntries[groupCode as string]?.entryId &&
        refusedBoardName?.groupCode !== groupCode;
      setBrowserSaved(
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          ...(packChanged ? { packChanged: true } : {}),
          groupCode: pendingJoinBoard || unconfirmedResultsGroup ? (joinedGroups[0] ?? null) : groupCode,
          joinedGroups,
          groupEntries,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUid ? { resultOwnerUid } : {}),
          ...(refusedBoardName ? { refusedBoardName } : {}),
          boardNickname,
          boardEntryId,
          boardEntryKey,
          linkSenderName,
          linkSenderEntryId,
          ...game,
        }),
      );
    } else {
      setBrowserSaved(false);
    }
  }, [game, pack.id, packChanged, groupCode, joinedGroups, groupEntries, resultOwnerUid, refusedBoardName, pendingJoinBoard, boardNickname, boardEntryId, boardEntryKey, linkSenderName, linkSenderEntryId]);

  const card: PackCard = pack.cards[Math.min(game.index, total - 1)];
  const step = stepOf(pack, Math.min(game.index, total - 1));
  const isUnnamedSolo = !isLegacyPack && game.here.length === 1 && game.here[0]?.name === "You";
  const hiddenIdSet = useMemo(() => new Set(hiddenEntries.map((e) => e.entry_id)), [hiddenEntries]);
  const entriesShareAllGuesses = useCallback(
    (a: PlayerEntry | undefined, b: PlayerEntry): boolean =>
      Boolean(
        a &&
          a.guesses.length > 0 &&
          a.guesses.length === b.guesses.length &&
          a.guesses.every((g, idx) => typeof g === "number" && g === b.guesses[idx]),
      ),
    [],
  );
  const legacyMatchedOwnServerIds = useMemo(() => {
    const ids = new Set<number>();
    for (const l of game.link) {
      if (l.from !== "link" || l.name.trim().toLowerCase() !== "you") continue;
      for (const s of storedEntries) {
        if (typeof s.entryId === "number" && s.entryId > 0 && entriesShareAllGuesses(l, s)) {
          ids.add(s.entryId);
        }
      }
    }
    return ids;
  }, [game.link, storedEntries, entriesShareAllGuesses]);
  const { accountMatchedOwnServerIds, accountMatchedOwnNames } = useMemo(() => {
    const ids = new Set<number>();
    const names = new Set<string>();
    const primary = game.here[0];
    if (!primary) return { accountMatchedOwnServerIds: ids, accountMatchedOwnNames: names };
    const knownPrimaryId =
      primary.entryId ?? (isUnnamedSolo && typeof boardEntryId === "number" && boardEntryId > 0 ? boardEntryId : null);
    const storedHasKnownPrimaryId =
      typeof knownPrimaryId === "number" &&
      knownPrimaryId > 0 &&
      storedEntries.some((s) => s.entryId === knownPrimaryId);
    // Only fall back to exact-answer matching when the restored ID is absent from this group board,
    // and require a unique match so another player with identical guesses is never absorbed.
    // Never recover while a group join is pending or after a name refusal.
    const currentAttributionUid = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
    const isAuthBusy = Boolean(auth?.isLoading);
    const explicitOwnSubForAttr =
      !hydratedFromAccount && groupCode && !isAuthBusy && primary.guesses.length === pack.cards.length && primary.guesses.every((g) => typeof g === "number")
        ? (() => {
            const ans = primary.guesses.map((g) => (typeof g === "number" ? g : 0));
            const rTimes = pack.steps.map((_, s) =>
              Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(primary.times[s] ?? 0))),
            );
            const sub = loadSavedDailySubmission(
              pack.id,
              buildDailySubmissionFingerprint(ans, rTimes, playedPackVersionRef.current),
              currentAttributionUid,
            );
            return sub?.groupCode === groupCode ? sub : null;
          })()
        : null;
    const canGuessMatch =
      hydratedFromAccount ||
      (isUnnamedSolo &&
        !boardNickname &&
        !isAuthBusy &&
        saveStatus !== "saving" &&
        saveStatus !== "error" &&
        !saveInFlightRef.current &&
        (Boolean(explicitOwnSubForAttr) ||
          (currentAttributionUid === null && groupCode !== null && joinedGroups.includes(groupCode))));
    const shouldRecoverByGuesses =
      (!knownPrimaryId || !storedHasKnownPrimaryId) &&
      !pendingJoinBoard &&
      !refusedBoardName &&
      canGuessMatch;
    const exactGuessMatches = shouldRecoverByGuesses
      ? storedEntries.filter((s) => {
          if (
            !hydratedFromAccount &&
            explicitOwnSubForAttr?.entryId &&
            s.entryId !== explicitOwnSubForAttr.entryId
          ) {
            return false;
          }
          if (!entriesShareAllGuesses(primary, s)) return false;
          if (storedEntryConflictsWithLocal(s, primary)) return false;
          return pack.steps.every((_, idx) => {
            const localT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(primary.times[idx] ?? 0)));
            const rowT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(s.times[idx] ?? 0)));
            return localT === rowT;
          });
        })
      : [];
    const uniqueGuessMatch = exactGuessMatches.length === 1 ? exactGuessMatches[0] : null;

    for (const s of storedEntries) {
      const idMatch = typeof s.entryId === "number" && typeof knownPrimaryId === "number" && s.entryId === knownPrimaryId;
      const nickMatch =
        isUnnamedSolo && Boolean(boardNickname) && s.name.trim().toLowerCase() === boardNickname!.trim().toLowerCase();
      const guessMatch = uniqueGuessMatch !== null && s === uniqueGuessMatch;
      if (idMatch || nickMatch || guessMatch) {
        if (typeof s.entryId === "number" && s.entryId > 0) ids.add(s.entryId);
        const cleanName = s.name.trim().toLowerCase();
        if (cleanName) names.add(cleanName);
      }
    }
    return { accountMatchedOwnServerIds: ids, accountMatchedOwnNames: names };
  }, [game.here, storedEntries, hydratedFromAccount, isUnnamedSolo, boardEntryId, boardNickname, refusedBoardName, pendingJoinBoard, pack, storedEntryConflictsWithLocal, entriesShareAllGuesses, auth?.isAuthenticated, auth?.isLoading, auth?.user?.uid, groupCode, joinedGroups, saveStatus]);
  const ownEntryIdSet = useMemo(() => {
    const ids = new Set<number>(ownBoardEntryIds);
    for (const id of legacyMatchedOwnServerIds) ids.add(id);
    for (const id of accountMatchedOwnServerIds) ids.add(id);
    if (typeof boardEntryId === "number" && boardEntryId > 0) ids.add(boardEntryId);
    for (const p of game.here) {
      const key = p.name.trim().toLowerCase();
      const id = key === "you" && boardEntryId ? boardEntryId : (p.entryId ?? savedEntryIds[key]);
      if (typeof id === "number" && id > 0) ids.add(id);
    }
    return ids;
  }, [ownBoardEntryIds, legacyMatchedOwnServerIds, accountMatchedOwnServerIds, boardEntryId, game.here, savedEntryIds]);
  const people = useMemo(() => {
    const hereIds = new Set<number>(accountMatchedOwnServerIds);
    for (const p of game.here) {
      if (typeof p.entryId === "number" && p.entryId > 0) hereIds.add(p.entryId);
    }
    if (isUnnamedSolo && typeof boardEntryId === "number" && boardEntryId > 0) {
      hereIds.add(boardEntryId);
    }
    const priorFilteredStored = storedEntries.filter((s) => {
      if (typeof s.entryId === "number" && hereIds.has(s.entryId)) return false;
      if (isUnnamedSolo && boardNickname && s.name.trim().toLowerCase() === boardNickname.trim().toLowerCase()) {
        return false;
      }
      return true;
    });
    const orderedStored =
      linkSenderEntryId !== null
        ? [
            ...priorFilteredStored.filter((s) => s.entryId === linkSenderEntryId),
            ...priorFilteredStored.filter((s) => s.entryId !== linkSenderEntryId),
          ]
        : priorFilteredStored;
    const storedIds = new Set(
      orderedStored.map((s) => s.entryId).filter((id): id is number => typeof id === "number" && id > 0),
    );
    const filteredLink = game.link.filter((l) => {
      if (typeof l.entryId === "number" && (hereIds.has(l.entryId) || storedIds.has(l.entryId))) {
        return false;
      }
      if (l.from === "link" && l.name.trim().toLowerCase() === "you") {
        const sameGuessesOnServer = orderedStored.some((s) => entriesShareAllGuesses(s, l));
        if (sameGuessesOnServer) return false;
      }
      if (
        (hydratedFromAccount || isUnnamedSolo) &&
        accountMatchedOwnNames.has(l.name.trim().toLowerCase()) &&
        entriesShareAllGuesses(game.here[0], l)
      ) {
        return false;
      }
      return true;
    });
    // When a board loads late, do not let an earlier stored entry with the same nickname
    // replace a `#g=` link entry unless it matches the sender's `entry_id` or answered picks.
    const shadowedNickKeys = new Set<string>();
    for (const l of filteredLink) {
      const lKey = l.name.trim().toLowerCase();
      if (!lKey) continue;
      const sameNickStored = orderedStored.find((s) => s.name.trim().toLowerCase() === lKey);
      if (!sameNickStored) continue;
      const storedMatchesLinkByEntry =
        linkSenderEntryId !== null && sameNickStored.entryId === linkSenderEntryId;
      const storedMatchesLinkByPicks =
        linkSenderEntryId === null &&
        l.guesses.every((val, idx) => typeof val !== "number" || val === sameNickStored.guesses[idx]);
      if (!storedMatchesLinkByEntry && !storedMatchesLinkByPicks) {
        shadowedNickKeys.add(lKey);
      }
    }
    const filteredStored =
      shadowedNickKeys.size > 0
        ? orderedStored.filter((s) => !shadowedNickKeys.has(s.name.trim().toLowerCase()))
        : orderedStored;
    const merged = mergeGroupPlayers(game.here, filteredStored, filteredLink);
    if (!adminToken || hiddenIdSet.size === 0) return merged;
    return merged.filter((p) => {
      if (p.from === "house") return true;
      const eid = p.entryId ?? savedEntryIds[p.name.trim().toLowerCase()];
      return !(typeof eid === "number" && hiddenIdSet.has(eid));
    });
  }, [
    game.here,
    storedEntries,
    game.link,
    isUnnamedSolo,
    boardEntryId,
    boardNickname,
    linkSenderEntryId,
    hydratedFromAccount,
    accountMatchedOwnServerIds,
    accountMatchedOwnNames,
    entriesShareAllGuesses,
    adminToken,
    hiddenIdSet,
    savedEntryIds,
  ]);
  const { visiblePeople, hiddenGroupBlockedNames } = useMemo(() => {
    if (isLegacyPack || blockedNameKeySet.size === 0) {
      return { visiblePeople: people, hiddenGroupBlockedNames: [] as string[] };
    }
    const kept: PlayerEntry[] = [];
    const hiddenNames: string[] = [];
    const hiddenKeys = new Set<string>();
    for (const p of people) {
      const nameKey = normalizeBlockedBoardName(p.name);
      if (p.from !== "here" && p.from !== "house" && nameKey && blockedNameKeySet.has(nameKey)) {
        if (!hiddenKeys.has(nameKey)) {
          hiddenKeys.add(nameKey);
          hiddenNames.push(p.name.trim());
        }
        continue;
      }
      kept.push(p);
    }
    return { visiblePeople: kept, hiddenGroupBlockedNames: hiddenNames };
  }, [people, isLegacyPack, blockedNameKeySet]);
  const coinOn = visiblePeople.length <= 2;
  const board = useMemo(() => (coinOn ? [...visiblePeople, coin] : visiblePeople), [coinOn, visiblePeople, coin]);
  const done = game.phase === "play" || game.phase === "home" ? game.index : game.phase === "results" ? total : game.index + 1;

  const dotOf = useCallback(
    (name: string) => {
      const i = visiblePeople.findIndex((p) => p.name === name);
      return i < 0 ? HOUSE_DOT : DOTS[i % DOTS.length];
    },
    [visiblePeople],
  );

  const boardSkills = useMemo(() => {
    if (!skillProfile || game.here.length > 1) return undefined;
    return board.map((entry) => {
      if (entry.from === "house") return null;
      if (entry.from === "here") return skillProfile;
      if (entry.entryId !== undefined && ownEntryIdSet.has(entry.entryId)) return skillProfile;
      return null;
    });
  }, [board, game.here.length, ownEntryIdSet, skillProfile]);

  const chances = useMemo(() => winChances(pack, board, done, boardSkills), [pack, board, done, boardSkills]);

  const rows: BoardRow[] = useMemo(() => {
    const chanceOf = new Map(board.map((entry, i) => [entry.name, chances[i]]));
    return standings(pack, board, done).map((s) => {
      const pureLuckPose: PureLuckPose | undefined =
        s.entry.from === "house"
          ? game.phase === "play"
            ? "picking"
            : game.phase === "reveal"
              ? cardMarkOutcome(card, s.entry.guesses[game.index] ?? null) === "right"
                ? "right"
                : "wrong"
              : "idle"
          : undefined;
      return {
        name: s.entry.name,
        points: s.points,
        chance: done > 0 && board.length > 1 && done < total ? (chanceOf.get(s.entry.name) ?? null) : null,
        dot: s.entry.from === "house" ? HOUSE_DOT : dotOf(s.entry.name),
        pureLuckPose,
        turn: game.phase === "play" && game.here.length > 1 && game.here[game.turn]?.name === s.entry.name,
      };
    });
  }, [pack, board, chances, done, dotOf, total, game.phase, game.here, game.turn, card, game.index]);

  // Every player's score step by step, in the order of the board.
  const stepRows: StepRow[] = useMemo(() => {
    const chanceOf = new Map(rows.map((row) => [row.name, row.chance]));
    return standings(pack, board, done).map((s) => {
      const isMeUnnamed = s.entry.from === "here" && s.entry.name === "You" && Boolean(boardNickname);
      const resolvedId =
        s.entry.from === "house"
          ? null
          : isMeUnnamed && boardEntryId
            ? boardEntryId
            : (s.entry.entryId ?? savedEntryIds[s.entry.name.trim().toLowerCase()] ?? null);
      const isMine =
        s.entry.from === "here" ||
        (resolvedId !== null && ownEntryIdSet.has(resolvedId));
      const rawName = isMeUnnamed ? (boardNickname as string) : s.entry.name;
      const displayName =
        s.entry.from !== "house" && isMine && (rawName === "You" || /^Player\s+\d+$/i.test(rawName.trim()))
          ? "You"
          : rawName;
      const isEarlier = s.entry.from === "link" || s.entry.from === "server";
      const isSender = Boolean(
        isEarlier &&
          (linkSenderEntryId !== null
            ? resolvedId === linkSenderEntryId ||
              (s.entry.from === "link" &&
                Boolean(linkSenderName) &&
                displayName.trim().toLowerCase() === linkSenderName!.trim().toLowerCase())
            : linkSenderName &&
              displayName.trim().toLowerCase() === linkSenderName.trim().toLowerCase()),
      );
      return {
        entryId: resolvedId,
        isMine,
        isHouse: s.entry.from === "house",
        name: displayName,
        dot: s.entry.from === "house" ? HOUSE_DOT : dotOf(s.entry.name),
        earlier: isEarlier,
        isSender,
        labels: pack.steps.map((_, i) => stepScoreLabel(pack, s.entry, i)),
        stepPoints: pack.steps.map((_, i) => {
          const sc = stepScore(pack, s.entry, i);
          return sc.answered === 0 ? null : sc.points;
        }),
        times: pack.steps.map((_, i) => s.entry.times[i] ?? 0),
        total: s.points,
        chance: chanceOf.get(s.entry.name) ?? null,
      };
    });
  }, [pack, board, done, dotOf, rows, savedEntryIds, ownEntryIdSet, boardNickname, boardEntryId, linkSenderName, linkSenderEntryId]);

  const line: RoastLine | null = useMemo(() => {
    if (game.phase !== "reveal") return null;
    const history = roastHistory(pack, game.index, visiblePeople, coinOn ? coin : null);
    return history[game.index] ?? null;
  }, [pack, game.phase, game.index, visiblePeople, coinOn, coin]);

  // A slider starts in the middle and a tap card with nothing tapped. The guess
  // being made belongs to one card and one turn, so a new card or a new player
  // never inherits the last one.
  const draftAt = `${card.id}:${game.turn}`;
  const draft = draftState.at === draftAt ? draftState.value : startGuess(card);
  const setDraft = useCallback((value: number) => setDraftState({ at: draftAt, value }), [draftAt]);
  const ready = isValidGuess(card, draft);

  // The clock for a decision starts when the card is in front of the player.
  useEffect(() => {
    if (game.phase === "play" && betCheckStage === "hidden" && shownAt.current.at !== draftAt) {
      shownAt.current = { at: draftAt, time: Date.now() };
    }
  }, [game.phase, betCheckStage, draftAt]);

  // ---- actions -------------------------------------------------------------

  const addName = useCallback(() => {
    const clean = cleanDraftName(nameDraft);
    if (!clean || (!isLegacyPack && !isAllowedNicknameChars(nameDraft)) || names.length >= MAX_HERE) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) => n.toLowerCase()),
    );
    // Compute before calling setNames so React StrictMode double-invoking the updater
    // never sees `taken` already mutated and appends a spurious "Ann 2".
    const nextName = uniqueName(clean, taken);
    setNames((all) =>
      all.length >= MAX_HERE || all.some((n) => n.toLowerCase() === nextName.toLowerCase())
        ? all
        : [...all, nextName],
    );
    setNameDraft("");
  }, [cleanDraftName, isLegacyPack, nameDraft, names, storedEntries, game.link]);

  const firstNameSuggestion = useMemo(() => {
    if (!auth?.isAuthenticated || !auth.user?.displayName || names.length >= MAX_HERE) {
      return null;
    }
    const firstToken = auth.user.displayName.trim().split(/\s+/)[0] ?? "";
    const candidate = cleanDraftName(firstToken);
    if (!candidate || candidate.toLowerCase() === "you") {
      return null;
    }
    if (names.some((n) => n.toLowerCase() === candidate.toLowerCase())) {
      return null;
    }
    if (cleanDraftName(nameDraft).toLowerCase() === candidate.toLowerCase()) {
      return null;
    }
    return candidate;
  }, [auth?.isAuthenticated, auth?.user?.displayName, cleanDraftName, nameDraft, names]);

  const acceptFirstNameSuggestion = useCallback(() => {
    if (!firstNameSuggestion || names.length >= MAX_HERE) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) => n.toLowerCase()),
    );
    const nextName = uniqueName(firstNameSuggestion, taken);
    setNames((all) =>
      all.length >= MAX_HERE || all.some((n) => n.toLowerCase() === nextName.toLowerCase())
        ? all
        : [...all, nextName],
    );
  }, [firstNameSuggestion, names, storedEntries, game.link]);

  const start = useCallback(() => {
    if (packChangedRef.current) return;
    localInteractionGenRef.current += 1;
    const pending = cleanDraftName(nameDraft);
    if (!isLegacyPack && nameDraft.trim().length > 0 && (!pending || !isAllowedNicknameChars(nameDraft))) return;
    const taken = new Set(
      [...names, ...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME, "you"].map((n) => n.toLowerCase()),
    );
    const named = pending && names.length < MAX_HERE ? [...names, uniqueName(pending, taken)] : names;
    const all = named.length > 0 ? named : ["You"];
    if (named.length > 0 && named[0].toLowerCase() !== "you") {
      saveLastPlayerName(named[0]);
    }
    if (effectiveReturnStage === "first_return") setSettledOnHomeThisVisit(true);
    setNameDraft("");
    setRefusedBoardName(null);
    setBoardNameDraft("");
    setBoardNickname(null);
    boardNicknameRef.current = null;
    setBoardEntryId(null);
    boardEntryIdRef.current = null;
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setBoardEntryKey(null);
    boardEntryKeyRef.current = null;
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    setSavedEntryIds({});
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setRenameBusy(false);
    setRenameError(null);
    savedKeysRef.current.clear();
    autoSubmittedRef.current = null;
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    if (!isLegacyPack) clearLeftFailedGroup(pack.id);
    suppressAutoSubmitAfterExitRef.current = false;
    setSuppressAutoSubmitAfterExit(false);
    setSaveStatus("idle");
    setSaveError(null);
    if (!hasAnsweredBetCheck()) {
      setBetCheckAnswer(null);
      setBetCheckStage("ask");
    } else {
      setBetCheckStage("hidden");
    }
    trackGuessGameStart({
      guess_day: pack.id,
      player_count: all.length,
      has_group: Boolean(groupCode),
      is_legacy_pack: isLegacyPack,
    });
    setGame((g) => ({ phase: "play", index: 0, turn: 0, here: all.map((n) => emptyEntry(pack, n, "here")), link: g.link }));
  }, [cleanDraftName, nameDraft, names, storedEntries, game.link, pack, groupCode, isLegacyPack, effectiveReturnStage, rememberOwnedGroupReceipt]);

  const carryOn = useCallback(() => {
    if (!saved) return;
    const savedVersion = normalizePackVersion(saved.packVersion);
    const currentVersion = normalizePackVersion(packVersion);
    if (
      saved.packChanged ||
      (!isLegacyPack && packVersionsConflict(savedVersion, currentVersion))
    ) {
      setSaved(null);
      markPackChanged({ hideScores: true });
      return;
    }
    localInteractionGenRef.current += 1;
    playedPackVersionRef.current = savedVersion;
    if (effectiveReturnStage === "first_return") setSettledOnHomeThisVisit(true);
    if (!isLegacyPack && saved.groupCode && !groupCode) {
      setGroupCode(saved.groupCode);
      void loadBoard(saved.groupCode);
    }
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    if (saved.phase !== "results") {
      if (!isLegacyPack) clearLeftFailedGroup(pack.id);
      suppressAutoSubmitAfterExitRef.current = false;
      setSuppressAutoSubmitAfterExit(false);
    }
    if (saved.phase === "play" && saved.index === 0 && !hasAnsweredBetCheck()) {
      setBetCheckAnswer(null);
      setBetCheckStage("ask");
    } else {
      setBetCheckStage("hidden");
    }
    setGame({ phase: saved.phase, index: saved.index, turn: saved.turn, here: saved.here, link: saved.link });
    setSaved(null);
  }, [saved, packVersion, isLegacyPack, groupCode, loadBoard, effectiveReturnStage, markPackChanged]);

  const startOver = useCallback(() => {
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
    saveInFlightRef.current = false;
    packChangedRef.current = false;
    setPackChanged(false);
    restoreVersionMismatchRef.current = false;
    setRestoreVersionMismatch(false);
    saveStatusRef.current = "idle";
    playedPackVersionRef.current = normalizePackVersion(packVersion);
    clearGame(pack.id);
    setSaved(null);
    setNames([]);
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setSavedEntryIds({});
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    savedKeysRef.current.clear();
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    autoSubmittedRef.current = null;
    setBoardNickname(null);
    setBoardEntryId(null);
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    setBoardEntryKey(null);
    setRenameBusy(false);
    setRenameError(null);
    setSaveStatus("idle");
    setSaveError(null);
    setBetCheckStage("hidden");
    setBetCheckAnswer(null);
    setGame((g) => ({ ...FRESH, link: g.link }));
  }, [pack.id, packVersion, rememberOwnedGroupReceipt]);

  const restartAfterPackChange = useCallback(() => {
    startOver();
    onPackChangedRestart?.();
  }, [startOver, onPackChangedRestart]);

  // From the results: the people who just played become "played earlier", so a
  // second group at the same table plays against the first.
  const playAgain = useCallback(() => {
    if (!isToday && !isLegacyPack) return;
    if (packChangedRef.current || restoreVersionMismatchRef.current) {
      restartAfterPackChange();
      return;
    }
    submitGenRef.current += 1;
    renameReqGenRef.current += 1;
    boardReqGenRef.current += 1;
    localInteractionGenRef.current += 1;
    saveInFlightRef.current = false;
    packChangedRef.current = false;
    setPackChanged(false);
    restoreVersionMismatchRef.current = false;
    setRestoreVersionMismatch(false);
    saveStatusRef.current = "idle";
    playedPackVersionRef.current = normalizePackVersion(packVersion);
    const prevNickname = boardNickname;
    const prevEntryId = boardEntryId;
    rememberOwnEntryIds([prevEntryId, ...game.here.map((p) => p.entryId)]);
    clearGame(pack.id);
    setSaved(null);
    setNames([]);
    setJoinedGroups([]);
    joinedGroupsRef.current = [];
    for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
      if (entry.ownerUid) {
        rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
      }
    }
    setGroupEntries({});
    groupEntriesRef.current = {};
    const starterUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    resultOwnerUidRef.current = starterUid;
    setResultOwnerUid(starterUid);
    setSavedEntryIds({});
    publicBoardContextRef.current = null;
    setPublicBoard(null);
    setShowStartBoard(false);
    setPublicPage(1);
    setPendingJoinBoard(false);
    savedKeysRef.current.clear();
    storedServerRowsRef.current.clear();
    lastLoadedGroupBoardRef.current = null;
    setStoredEntries([]);
    autoSubmittedRef.current = null;
    setBoardNickname(null);
    setBoardEntryId(null);
    setAccountPublicEntryId(null);
    accountPublicEntryIdRef.current = null;
    setBoardEntryKey(null);
    setRenameBusy(false);
    setRenameError(null);
    setSaveStatus("idle");
    setSaveError(null);
    setGame((g) => ({
      ...FRESH,
      link: [
        ...g.link,
        ...g.here
          .filter((p) => p.guesses.some((v) => v !== null))
          .map((p) => {
            const isUnnamed = p.name.trim().toLowerCase() === "you";
            return {
              ...p,
              name: isUnnamed && prevNickname ? prevNickname : p.name,
              entryId: p.entryId ?? (isUnnamed ? (prevEntryId ?? undefined) : undefined),
              from: "link" as const,
            };
          }),
      ],
    }));
    window.scrollTo(0, 0);
  }, [isToday, isLegacyPack, boardNickname, boardEntryId, game.here, rememberOwnEntryIds, rememberOwnedGroupReceipt, pack.id, packVersion, restartAfterPackChange]);

  const lockIn = useCallback(() => {
    if (draft === null || !isValidGuess(card, draft)) return;
    localInteractionGenRef.current += 1;
    const waited = shownAt.current.at === draftAt ? (Date.now() - shownAt.current.time) / 1000 : 0;
    const seconds = Math.max(0, Math.min(MAX_CARD_SECONDS, Math.round(waited * 10) / 10));
    if (game.turn === game.here.length - 1) {
      if (game.index === 0) {
        recordFunnelStep("G", "first_card_answered");
      }
      trackGuessStepCardAnswer({
        guess_day: pack.id,
        card_index: game.index + 1,
        step_index: stepOf(pack, game.index) + 1,
        card_kind: card.kind,
        seconds_spent: seconds,
        player_count: game.here.length,
        is_legacy_pack: isLegacyPack,
      });
    }
    if (game.index === 0 && game.turn >= game.here.length - 1) {
      setBetCheckAnswer(null);
    }
    setGame((g) => {
      const inStep = stepOf(pack, g.index);
      const here = g.here.map((p, i) =>
        i === g.turn
          ? {
              ...p,
              guesses: p.guesses.map((v, c) => (c === g.index ? draft : v)),
              times: p.times.map((t, s) => (s === inStep ? t + seconds : t)),
            }
          : p,
      );
      if (g.turn < g.here.length - 1) return { ...g, here, turn: g.turn + 1 };
      return { ...g, here, turn: 0, phase: "reveal" };
    });
  }, [draft, card, draftAt, pack, game.turn, game.here.length, game.index, isLegacyPack]);

  const voteKey = useCallback((cardId: string, target: CardRatingTarget) => `${pack.id}:${cardId}:${target}`, [pack.id]);

  useEffect(() => {
    if (isLegacyPack) return;
    void flushPendingCardRatings(pack.id);
  }, [isLegacyPack, pack.id]);

  const submitRating = useCallback(
    (cardId: string, target: CardRatingTarget, vote: CardRatingVote) => {
      const k = voteKey(cardId, target);
      if (cardVotes[k] || loadCardVote(pack.id, cardId, target)) return;
      setCardVotes((prev) => ({ ...prev, [k]: vote }));
      if (isLegacyPack) {
        saveCardVote(pack.id, cardId, target, vote);
        return;
      }
      void submitCardRating({ day: pack.id, cardId, target, vote })
        .then(() => {
          saveCardVote(pack.id, cardId, target, vote);
          clearFailedCardRating(pack.id, cardId, target);
        })
        .catch(() => {
          enqueueFailedCardRating({ day: pack.id, cardId, target, vote });
        });
    },
    [cardVotes, isLegacyPack, pack.id, voteKey],
  );

  const submitDownReason = useCallback(
    (cardId: string, reason: CardDownReason) => {
      const k = voteKey(cardId, "card");
      if (cardDownReasons[k] || loadCardDownReason(pack.id, cardId) || dismissedDownCards[k]) return;
      saveCardVote(pack.id, cardId, "card", "down");
      saveCardDownReason(pack.id, cardId, reason);
      setDismissedDownCards((prev) => ({ ...prev, [k]: true }));
      setCardDownReasons((prev) => ({ ...prev, [k]: reason }));
      if (isLegacyPack) {
        return;
      }
      void submitCardRating({ day: pack.id, cardId, target: "card", vote: "down", reason })
        .then(() => {
          clearFailedCardRating(pack.id, cardId, "card");
        })
        .catch(() => {
          enqueueFailedCardRating({ day: pack.id, cardId, target: "card", vote: "down", reason });
        });
    },
    [cardDownReasons, dismissedDownCards, isLegacyPack, pack.id, voteKey],
  );

  const recordAllFifteenFinished = useCallback(() => {
    const primary = game.here[0];
    const scorePoints = primary ? totalPoints(pack, primary) : 0;
    const totalSeconds = primary ? Math.round(primary.times.reduce((sum, t) => sum + t, 0)) : 0;
    justFinishedRef.current = true;
    recordFunnelStep("G", "all_fifteen_finished", { flushImmediately: true });
    trackGuessGameFinish({
      guess_day: pack.id,
      total_cards: total,
      total_seconds: totalSeconds,
      score_points: scorePoints,
      player_count: game.here.length,
      has_group: Boolean(groupCode),
      is_legacy_pack: isLegacyPack,
    });
  }, [total, game.here, pack, groupCode, isLegacyPack]);

  const next = useCallback(
    (rating: number) => {
      localInteractionGenRef.current += 1;
      if (game.index + 1 === pack.perRound) {
        recordFunnelStep("G", "easy_finished", { flushImmediately: true });
      }
      if (game.index + 1 >= total) {
        if (!isLegacyPack) clearLeftFailedGroup(pack.id);
        suppressAutoSubmitAfterExitRef.current = false;
        setSuppressAutoSubmitAfterExit(false);
        recordAllFifteenFinished();
      }
      setGame((g) => {
        const here = g.here.map((p, i) => (i === 0 && rating > 0 ? { ...p, ratings: p.ratings.map((v, c) => (c === g.index ? rating : v)) } : p));
        if (g.index + 1 >= total) return { ...g, here, phase: "results" };
        if ((g.index + 1) % pack.perRound === 0) return { ...g, here, phase: "round" };
        return { ...g, here, index: g.index + 1, phase: "play", turn: 0 };
      });
      window.scrollTo(0, 0);
    },
    [game.index, pack.perRound, total, recordAllFifteenFinished],
  );

  const leaveRound = useCallback(() => {
    localInteractionGenRef.current += 1;
    if (game.index + 1 >= total) {
      if (!isLegacyPack) clearLeftFailedGroup(pack.id);
      suppressAutoSubmitAfterExitRef.current = false;
      setSuppressAutoSubmitAfterExit(false);
      recordAllFifteenFinished();
    }
    setGame((g) => {
      if (g.index + 1 >= total) return { ...g, phase: "results" };
      return { ...g, index: g.index + 1, phase: "play", turn: 0 };
    });
    window.scrollTo(0, 0);
  }, [total, game.index, recordAllFifteenFinished]);

  useEffect(() => {
    if (game.phase !== "results") {
      resultsBoardTrackedRef.current = false;
      return;
    }
    if (resultsBoardTrackedRef.current) return;
    resultsBoardTrackedRef.current = true;
    const boardTrigger = justFinishedRef.current ? "after_finish" : "revisit";
    justFinishedRef.current = false;
    trackGuessBoardOpen({
      guess_day: pack.id,
      board_surface: "results",
      board_trigger: boardTrigger,
      has_group: Boolean(groupCodeRef.current),
      is_legacy_pack: isLegacyPack,
    });
  }, [game.phase, pack.id, isLegacyPack]);

  const isResultOwnerMismatchForCurrentAuth = useCallback((): boolean => {
    const currentAuth = latestAuthRef.current;
    if (currentAuth?.isLoading && resultOwnerUidRef.current !== null) return true;
    const currentOwnerUid = currentAuth?.isAuthenticated
      ? (currentAuth.user?.uid || "signed-in")
      : null;
    return (
      resultOwnerUidRef.current !== null &&
      resultOwnerUidRef.current !== currentOwnerUid &&
      (currentOwnerUid !== null || hydratedFromAccountRef.current)
    );
  }, []);

  const submitFinishedPlayers = useCallback(
    async (
      code: string,
      herePlayers: PlayerEntry[],
      conflictReplacement?: { oldName: string; newName: string },
    ) => {
      if (saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
      if (isResultOwnerMismatchForCurrentAuth()) {
        return;
      }
      const startOwnerUid = latestAuthRef.current?.isAuthenticated
        ? (latestAuthRef.current.user?.uid || "signed-in")
        : null;
      const reqGen = ++submitGenRef.current;
      const complete = herePlayers.filter(
        (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
      );
      if (complete.length === 0) return;

      const codeSavedEntry = groupEntriesRef.current[code];
      const codeAlreadyJoined = joinedGroupsRef.current.includes(code);
      const answersMatch = (guessesA: (number | null)[], guessesB?: (number | null)[]): boolean =>
        Boolean(
          guessesB &&
            guessesA.length === guessesB.length &&
            guessesA.every((val, idx) => typeof val === "number" && val === guessesB[idx]),
        );
      const playerAnswers = (entry: PlayerEntry): number[] =>
        entry.guesses.map((g) => (typeof g === "number" ? g : 0));
      const playerRoundedTimes = (entry: PlayerEntry): number[] =>
        pack.steps.map((_, s) =>
          Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(entry.times[s] ?? 0))),
        );
      const timesMatch = (entry: PlayerEntry, targetTimes: number[]): boolean =>
        pack.steps.every(
          (_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(entry.times[s] ?? 0))) ===
            targetTimes[s],
        );

      let adoptedUnnamed: { entry: PlayerEntry; answers: number[]; roundedTimes: number[] } | null = null;

      const unsaved = complete.filter((p) => {
        const isConflictTarget = Boolean(conflictReplacement && p.name === conflictReplacement.oldName);
        const targetName = isConflictTarget ? conflictReplacement!.newName : p.name;
        const key = targetName.toLowerCase();
        const perGroupKey = `${code}:${key}`;
        if (savedKeysRef.current.has(perGroupKey)) return false;
        const isUnnamed = !isConflictTarget && p.name.trim().toLowerCase() === "you";
        const isPrimary = p === gameRef.current.here[0];
        const effectiveEntryId = isUnnamed
          ? isPrimary
            ? (codeSavedEntry?.entryId ?? (groupCodeRef.current === code ? boardEntryIdRef.current : null))
            : null
          : p.entryId;
        const effectiveNickname = isUnnamed
          ? isPrimary
            ? (codeSavedEntry?.nickname ?? (groupCodeRef.current === code ? boardNicknameRef.current : null))
            : null
          : p.name;
        if (
          isUnnamed &&
          isPrimary &&
          (codeAlreadyJoined || Boolean(codeSavedEntry?.entryId)) &&
          (!codeSavedEntry?.answers || answersMatch(p.guesses, codeSavedEntry.answers))
        ) {
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        const savedPlayerEntryId =
          !isUnnamed && !isConflictTarget ? codeSavedEntry?.playerEntryIds?.[key] : undefined;
        if (
          typeof savedPlayerEntryId === "number" &&
          Number.isInteger(savedPlayerEntryId) &&
          savedPlayerEntryId > 0 &&
          (!codeSavedEntry?.answers ||
            key !== gameRef.current.here[0]?.name.trim().toLowerCase() ||
            answersMatch(p.guesses, codeSavedEntry.answers))
        ) {
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        const pAnswers = playerAnswers(p);
        const pTimes = playerRoundedTimes(p);
        const alreadyStored = storedEntries.find((s) => {
          if (effectiveEntryId) {
            return s.entryId === effectiveEntryId;
          }
          const targetNick = isUnnamed ? effectiveNickname : key;
          if (!targetNick) return false;
          return s.name.toLowerCase() === targetNick.toLowerCase() && timesMatch(s, pTimes);
        });
        if (
          !isConflictTarget &&
          alreadyStored &&
          alreadyStored.guesses.every((val, idx) => val === p.guesses[idx]) &&
          !storedEntryConflictsWithLocal(alreadyStored, p)
        ) {
          const matchedStoredId =
            typeof alreadyStored.entryId === "number" && alreadyStored.entryId > 0
              ? alreadyStored.entryId
              : null;
          if (matchedStoredId) {
            const prevGroupMeta = groupEntriesRef.current[code];
            const firstHere = gameRef.current.here[0];
            const primaryNameKey = firstHere?.name.trim().toLowerCase() ?? "";
            const isPrimaryMatch =
              p === firstHere || (primaryNameKey.length > 0 && key === primaryNameKey);
            const nextPlayerEntryIds: Record<string, number> = {
              ...(prevGroupMeta?.playerEntryIds ?? {}),
              [key]: matchedStoredId,
            };
            const nextGroupMeta: SavedGroupBoardEntry = {
              entryId: isPrimaryMatch ? matchedStoredId : (prevGroupMeta?.entryId ?? null),
              entryKey: prevGroupMeta?.entryKey ?? (isPrimaryMatch ? boardEntryKeyRef.current : null),
              nickname: isPrimaryMatch ? alreadyStored.name : (prevGroupMeta?.nickname ?? ""),
              ...(isPrimaryMatch
                ? { answers: pAnswers }
                : prevGroupMeta?.answers
                  ? { answers: prevGroupMeta.answers }
                  : {}),
              playerEntryIds: nextPlayerEntryIds,
              ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
            };
            const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
            groupEntriesRef.current = nextGroupEntries;
            setGroupEntries(nextGroupEntries);
            if (isPrimaryMatch) {
              setBoardEntryId(matchedStoredId);
              boardEntryIdRef.current = matchedStoredId;
              setBoardNickname(alreadyStored.name);
              boardNicknameRef.current = alreadyStored.name;
            }
            rememberOwnEntryIds([matchedStoredId]);
            setSavedEntryIds((prev) =>
              prev[key] === matchedStoredId ? prev : { ...prev, [key]: matchedStoredId },
            );
          }
          savedKeysRef.current.add(perGroupKey);
          return false;
        }
        if (
          isUnnamed &&
          !effectiveEntryId &&
          !effectiveNickname &&
          !hydratedFromAccountRef.current
        ) {
          const explicitOwnSub = loadSavedDailySubmission(
            pack.id,
            buildDailySubmissionFingerprint(pAnswers, pTimes, playedPackVersionRef.current),
            startOwnerUid ?? null,
          );
          const sameGameStored =
            explicitOwnSub?.groupCode === code
              ? storedEntries.find(
                  (s) =>
                    (explicitOwnSub.entryId ? s.entryId === explicitOwnSub.entryId : true) &&
                    answersMatch(p.guesses, s.guesses) &&
                    timesMatch(s, pTimes) &&
                    !storedEntryConflictsWithLocal(s, p),
                )
              : undefined;
          if (sameGameStored) {
            adoptedUnnamed = { entry: sameGameStored, answers: pAnswers, roundedTimes: pTimes };
            savedKeysRef.current.add(perGroupKey);
            return false;
          }
        }
        return true;
      });
      if (unsaved.length === 0) {
        if (adoptedUnnamed) {
          const { entry: matchedStored, answers, roundedTimes } = adoptedUnnamed as {
            entry: PlayerEntry;
            answers: number[];
            roundedTimes: number[];
          };
          const adoptedId = matchedStored.entryId ?? null;
          const adoptedNick = matchedStored.name;
          const prevGroupMeta = groupEntriesRef.current[code];
          const sameGroupStoredKey =
            prevGroupMeta && (prevGroupMeta.entryId === null || adoptedId === null || prevGroupMeta.entryId === adoptedId)
              ? prevGroupMeta.entryKey
              : null;
          const sameActiveGroupKey =
            groupCodeRef.current === code &&
            (boardEntryIdRef.current === null || adoptedId === null || boardEntryIdRef.current === adoptedId)
              ? boardEntryKeyRef.current
              : null;
          const preservedKey = sameGroupStoredKey ?? sameActiveGroupKey ?? null;
          const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, {
            entryId: adoptedId,
            entryKey: preservedKey,
            nickname: adoptedNick,
            answers,
          });
          groupEntriesRef.current = nextGroupEntries;
          setGroupEntries(nextGroupEntries);
          setBoardNickname(adoptedNick);
          boardNicknameRef.current = adoptedNick;
          setBoardEntryId(adoptedId);
          boardEntryIdRef.current = adoptedId;
          setBoardEntryKey(preservedKey);
          boardEntryKeyRef.current = preservedKey;
          if (adoptedId) {
            rememberOwnEntryIds([adoptedId]);
            setSavedEntryIds((prev) => ({
              ...prev,
              you: adoptedId,
              [adoptedNick.trim().toLowerCase()]: adoptedId,
            }));
          }
          saveSavedDailySubmission(pack.id, {
            fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
            groupCode: code,
            entryId: adoptedId,
            nickname: adoptedNick,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            ownerUid: startOwnerUid ?? null,
          });
        }
        const nextJoined = joinedGroupsRef.current.includes(code)
          ? joinedGroupsRef.current
          : [...joinedGroupsRef.current, code];
        if (!joinedGroupsRef.current.includes(code)) {
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        if (adoptedUnnamed && !isLegacyPack && gameRef.current.phase === "results") {
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: nextJoined,
            groupEntries: groupEntriesRef.current,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
        }
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        return;
      }

      const startRecoveryGen = boardRecoveryGenRef.current;
      const playerRecoveredByRead = (playerKey: string) =>
        boardRecoveryGenRef.current !== startRecoveryGen &&
        savedKeysRef.current.has(`${code}:${playerKey}`);
      saveInFlightRef.current = true;
      inFlightSaveOwnerRef.current = startOwnerUid;
      setSaveStatus("saving");
      setSaveError(null);
      const getPrimarySubmitToken = async (): Promise<string | null> => {
        if (!startOwnerUid) return null;
        const live = latestAuthRef.current;
        if (!live?.isAuthenticated) return null;
        if ((live.user?.uid || "signed-in") !== startOwnerUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) return null;
        if (reqGen !== submitGenRef.current) return null;
        const tok = await live.getToken().catch(() => null);
        const after = latestAuthRef.current;
        if (!after?.isAuthenticated) return null;
        if ((after.user?.uid || "signed-in") !== startOwnerUid) return null;
        if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) return null;
        if (reqGen !== submitGenRef.current) return null;
        const trimmed = typeof tok === "string" ? tok.trim() : "";
        return trimmed || null;
      };
      try {
        for (const player of unsaved) {
          const isReplacement = Boolean(conflictReplacement && player.name === conflictReplacement.oldName);
          const isPrimarySlot = herePlayers.indexOf(player) === 0;
          const isUnnamed = !isReplacement && isPrimarySlot && player.name.trim().toLowerCase() === "you";
          const roundedTimes = pack.steps.map((_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(player.times[s] ?? 0))),
          );
          const answers = player.guesses.map((g) => (typeof g === "number" ? g : 0));

          if (isUnnamed) {
            const existingGroupEntry = groupEntriesRef.current[code];
            const taken = new Set(
              [
                ...storedEntries.map((p) => p.name),
                ...game.link.map((p) => p.name),
                COIN_NAME,
                TOGETHER_NAME,
                "you",
              ].map((n) => n.toLowerCase()),
            );
            const liveAuth = latestAuthRef.current;
            const rawSignedInName =
              liveAuth?.isAuthenticated && liveAuth.user?.displayName
                ? liveAuth.user.displayName.trim()
                : "";
            const reservedNames = new Set(["you", COIN_NAME.toLowerCase(), TOGETHER_NAME.toLowerCase()]);
            const signedInDefaultName = (() => {
              if (!rawSignedInName || rawSignedInName.includes("@")) return null;
              const normalizedFull = rawSignedInName
                .replace(/[\x00-\x1f\x7f]+/g, " ")
                .normalize("NFC")
                .replace(/[’‘ʼ]/g, "'")
                .replace(/\s+/g, " ")
                .trim();
              if (!normalizedFull || reservedNames.has(normalizedFull.toLowerCase())) return null;
              const firstToken = normalizedFull.split(/\s+/)[0] ?? "";
              if (!firstToken) return null;
              const allCharsAllowed = Array.from(firstToken).every(
                (ch) => ch === " " || ch === "." || ch === "'" || ch === "-" || isAllowedNicknameChars(ch),
              );
              if (!allCharsAllowed) return null;
              const cleaned = cleanDailyNickname(firstToken);
              if (!cleaned || !isAllowedNicknameChars(cleaned)) return null;
              if (reservedNames.has(cleaned.toLowerCase())) return null;
              return cleaned;
            })();
            const priorExplicitNick = (existingGroupEntry?.nickname ?? boardNicknameRef.current ?? "").trim();
            let usingInferredSignedInName = false;
            let candidateNick: string;
            if (priorExplicitNick && !taken.has(priorExplicitNick.toLowerCase())) {
              candidateNick = priorExplicitNick;
            } else if (signedInDefaultName && !taken.has(signedInDefaultName.toLowerCase())) {
              candidateNick = signedInDefaultName;
              usingInferredSignedInName = true;
            } else {
              candidateNick = pickAvailableDefaultBoardName(
                priorExplicitNick || loadOrCreateDeviceDefaultPlayerName(),
                taken,
              );
            }
            let savedOk = false;
            for (let attempt = 0; attempt < 5; attempt += 1) {
              try {
                const resp = await submitGroupEntry(
                  code,
                  {
                    day: pack.id,
                    nickname: candidateNick,
                    answers,
                    step_times: roundedTimes,
                    ...(playedPackVersionRef.current ? { pack_version: playedPackVersionRef.current } : {}),
                  },
                  startOwnerUid ? { getToken: getPrimarySubmitToken } : undefined,
                );
                const completionOwnerUid = latestAuthRef.current?.isAuthenticated
                  ? (latestAuthRef.current.user?.uid || "signed-in")
                  : null;
                if (
                  reqGen !== submitGenRef.current ||
                  completionOwnerUid !== startOwnerUid
                ) {
                  return;
                }
                if (playerRecoveredByRead("you")) {
                  savedOk = true;
                  break;
                }
                const respVersion = normalizePackVersion(resp.pack_version);
                const matched =
                  resp.entries.find((e) => typeof resp.entry_id === "number" && e.entry_id === resp.entry_id) ??
                  resp.entries.find((e) => e.nickname.toLowerCase() === candidateNick.toLowerCase());
                if (
                  packVersionsConflict(playedPackVersionRef.current, respVersion) ||
                  (Boolean(playedPackVersionRef.current || respVersion) &&
                    matched &&
                    boardEntryDisagrees(
                      pack,
                      matched,
                      answers,
                      totalPoints(pack, player),
                      pack.steps.map((_, s) => stepScore(pack, player, s).points),
                    ))
                ) {
                  markPackChanged({ hideScores: true });
                  return;
                }
                lastLoadedGroupBoardRef.current = {
                  groupCode: code,
                  entries: resp.entries,
                  packVersion: respVersion,
                };
                applyStoredBoardResponse(resp.entries, resp.pack_version);
                const finalNick = matched?.nickname ?? candidateNick;
                const finalId = resp.entry_id ?? matched?.entry_id ?? null;
                const incomingKey =
                  typeof resp.entry_key === "string" && resp.entry_key.trim() ? resp.entry_key.trim() : null;
                const prevGroupMeta = groupEntriesRef.current[code];
                const alreadyOwnedId = Boolean(
                  finalId &&
                    (prevGroupMeta?.entryId === finalId ||
                      Object.values(prevGroupMeta?.playerEntryIds ?? {}).includes(finalId) ||
                      (groupCodeRef.current === code && boardEntryIdRef.current === finalId)),
                );
                const returnedDifferentNickname = Boolean(
                  matched?.nickname &&
                    matched.nickname.trim().toLowerCase() !== candidateNick.trim().toLowerCase(),
                );
                const unverifiedDuplicateReceipt = Boolean(
                  !incomingKey &&
                    finalId &&
                    !alreadyOwnedId &&
                    (returnedDifferentNickname || !matched),
                );
                if (unverifiedDuplicateReceipt) {
                  setSaveStatus("error");
                  setSaveError(
                    "Could not confirm a separate board row for your game with the exact same answers and timing. Try saving again.",
                  );
                  return;
                }
                const sameGroupStoredKey =
                  prevGroupMeta && (prevGroupMeta.entryId === null || finalId === null || prevGroupMeta.entryId === finalId)
                    ? prevGroupMeta.entryKey
                    : null;
                const sameActiveGroupKey =
                  groupCodeRef.current === code &&
                  (boardEntryIdRef.current === null || finalId === null || boardEntryIdRef.current === finalId)
                    ? boardEntryKeyRef.current
                    : null;
                const preservedKey = incomingKey ?? sameGroupStoredKey ?? sameActiveGroupKey ?? null;
                const nextPlayerEntryIds: Record<string, number> = {
                  ...(prevGroupMeta?.playerEntryIds ?? {}),
                  ...(finalId ? { you: finalId } : {}),
                };
                const nextGroupMeta: SavedGroupBoardEntry = {
                  entryId: finalId,
                  entryKey: preservedKey,
                  nickname: finalNick,
                  answers,
                  ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
                  ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
                };
                const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
                groupEntriesRef.current = nextGroupEntries;
                setGroupEntries(nextGroupEntries);
                if (startOwnerUid) {
                  rememberOwnedGroupReceipt(startOwnerUid, code, nextGroupMeta);
                }
                recordConfirmedPrimaryGroupSubmission({
                  ownerUid: startOwnerUid,
                  groupCode: code,
                  entryId: finalId,
                  nickname: finalNick,
                  answers,
                  stepTimes: roundedTimes,
                  packVersion: playedPackVersionRef.current,
                });
                setBoardNickname(finalNick);
                boardNicknameRef.current = finalNick;
                setBoardEntryId(finalId);
                boardEntryIdRef.current = finalId;
                setBoardEntryKey(preservedKey);
                boardEntryKeyRef.current = preservedKey;
                const nextJoined =
                  complete.length <= 1
                    ? joinedGroupsRef.current.includes(code)
                      ? joinedGroupsRef.current
                      : [...joinedGroupsRef.current, code]
                    : joinedGroupsRef.current;
                joinedGroupsRef.current = nextJoined;
                setJoinedGroups(nextJoined);
                saveSavedDailySubmission(pack.id, {
                  fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
                  groupCode: code,
                  entryId: finalId,
                  nickname: finalNick,
                  ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                  ownerUid: startOwnerUid ?? null,
                });
                if (finalId) {
                  localInteractionGenRef.current += 1;
                  rememberOwnEntryIds([finalId]);
                  setSavedEntryIds((prev) => ({
                    ...prev,
                    you: finalId,
                    [finalNick.trim().toLowerCase()]: finalId,
                  }));
                  const nextHere = gameRef.current.here.map((p, idx) =>
                    idx === 0 ? { ...p, entryId: finalId } : p,
                  );
                  gameRef.current = { ...gameRef.current, here: nextHere };
                  setGame((g) => ({
                    ...g,
                    here: g.here.map((p, idx) => (idx === 0 ? { ...p, entryId: finalId } : p)),
                  }));
                }
                if (!isLegacyPack && gameRef.current.phase === "results") {
                  saveGame({
                    packId: pack.id,
                    ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                    groupCode: code,
                    joinedGroups: nextJoined,
                    groupEntries: nextGroupEntries,
                    ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
                    ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
                    boardNickname: finalNick,
                    boardEntryId: finalId,
                    boardEntryKey: preservedKey,
                    linkSenderName,
                    linkSenderEntryId,
                    ...gameRef.current,
                  });
                }
                savedKeysRef.current.add(`${code}:you`);
                savedOk = true;
                break;
              } catch (err) {
                const errOwnerUid = latestAuthRef.current?.isAuthenticated
                  ? (latestAuthRef.current.user?.uid || "signed-in")
                  : null;
                if (
                  reqGen !== submitGenRef.current ||
                  errOwnerUid !== startOwnerUid
                ) {
                  return;
                }
                if (isDailyPackChangedError(err)) {
                  markPackChanged();
                  return;
                }
                if (playerRecoveredByRead("you")) {
                  savedOk = true;
                  break;
                }
                if (err instanceof GuessApiError && err.status === 409 && attempt < 4) {
                  taken.add(candidateNick.toLowerCase());
                  candidateNick = pickAvailableDefaultBoardName(
                    usingInferredSignedInName ? loadOrCreateDeviceDefaultPlayerName() : candidateNick,
                    taken,
                  );
                  usingInferredSignedInName = false;
                  continue;
                }
                setSaveStatus("error");
                setSaveError(readerSafeBoardError(err, "Could not save your finished game right now."));
                return;
              }
            }
            if (!savedOk) {
              setSaveStatus("error");
              setSaveError("Could not save your finished game right now.");
              return;
            }
            continue;
          }

          const isReplacementTarget = Boolean(conflictReplacement && player.name === conflictReplacement.oldName);
          const submittedNick = isReplacementTarget ? conflictReplacement!.newName : player.name;
          const submittedKey = submittedNick.trim().toLowerCase();
          try {
            const resp = await submitGroupEntry(
              code,
              {
                day: pack.id,
                nickname: submittedNick,
                answers,
                step_times: roundedTimes,
                ...(playedPackVersionRef.current ? { pack_version: playedPackVersionRef.current } : {}),
              },
              isPrimarySlot && startOwnerUid ? { getToken: getPrimarySubmitToken } : undefined,
            );
            const completionOwnerUid = latestAuthRef.current?.isAuthenticated
              ? (latestAuthRef.current.user?.uid || "signed-in")
              : null;
            if (
              reqGen !== submitGenRef.current ||
              completionOwnerUid !== startOwnerUid
            ) {
              return;
            }
            if (playerRecoveredByRead(submittedKey)) {
              continue;
            }
            const respVersion = normalizePackVersion(resp.pack_version);
            const matched =
              resp.entries.find((e) => typeof resp.entry_id === "number" && e.entry_id === resp.entry_id) ??
              resp.entries.find((e) => e.nickname.toLowerCase() === submittedKey);
            if (
              packVersionsConflict(playedPackVersionRef.current, respVersion) ||
              (Boolean(playedPackVersionRef.current || respVersion) &&
                matched &&
                boardEntryDisagrees(
                  pack,
                  matched,
                  answers,
                  totalPoints(pack, player),
                  pack.steps.map((_, s) => stepScore(pack, player, s).points),
                ))
            ) {
              markPackChanged({ hideScores: true });
              return;
            }
            applyStoredBoardResponse(resp.entries, resp.pack_version);
            const matchedEntryId =
              matched &&
              typeof matched.entry_id === "number" &&
              matched.entry_id > 0 &&
              Array.isArray(matched.answers) &&
              matched.answers.length === answers.length &&
              matched.answers.every((val, idx) => val === answers[idx])
                ? matched.entry_id
                : null;
            const savedEntryId =
              typeof resp.entry_id === "number" && resp.entry_id > 0 ? resp.entry_id : matchedEntryId;
            if (savedEntryId) {
              const prevMetaForReuse = groupEntriesRef.current[code];
              const existingIdsForCode = prevMetaForReuse?.playerEntryIds ?? {};
              const oldReplaceKey = isReplacementTarget ? player.name.trim().toLowerCase() : "";
              const assignedToOtherSavedKey = Object.entries(existingIdsForCode).some(
                ([existingKey, existingId]) =>
                  existingId === savedEntryId &&
                  existingKey !== submittedKey &&
                  (!oldReplaceKey || existingKey !== oldReplaceKey),
              );
              const assignedToOtherHerePlayer = gameRef.current.here.some((p) => {
                const otherKey = p.name.trim().toLowerCase();
                return (
                  p !== player &&
                  otherKey !== submittedKey &&
                  (!oldReplaceKey || otherKey !== oldReplaceKey) &&
                  p.entryId === savedEntryId
                );
              });
              const returnedDifferentNickname = Boolean(
                matched?.nickname &&
                  matched.nickname.trim().toLowerCase() !== submittedKey,
              );
              const primaryIdCollides =
                !isReplacementTarget &&
                prevMetaForReuse?.entryId === savedEntryId &&
                Boolean(
                  prevMetaForReuse?.nickname &&
                    prevMetaForReuse.nickname.trim().toLowerCase() !== submittedKey,
                );
              const namedIncomingKey =
                typeof resp.entry_key === "string" && resp.entry_key.trim() ? resp.entry_key.trim() : null;
              const namedAlreadyOwnedId = Boolean(
                prevMetaForReuse?.entryId === savedEntryId ||
                  Object.values(existingIdsForCode).includes(savedEntryId) ||
                  (groupCodeRef.current === code && boardEntryIdRef.current === savedEntryId),
              );
              const namedUnverifiedDuplicateReceipt = Boolean(
                !namedIncomingKey && !namedAlreadyOwnedId && !matched,
              );
              if (
                assignedToOtherSavedKey ||
                assignedToOtherHerePlayer ||
                primaryIdCollides ||
                returnedDifferentNickname ||
                namedUnverifiedDuplicateReceipt
              ) {
                setSaveStatus("error");
                setSaveError(
                  "Could not confirm a separate board row for every player with the exact same answers and timing. Try saving again.",
                );
                return;
              }
              saveSavedDailySubmission(pack.id, {
                fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes, playedPackVersionRef.current),
                groupCode: code,
                entryId: savedEntryId,
                nickname: submittedNick,
                ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                ownerUid: startOwnerUid ?? null,
              });
              rememberOwnEntryIds([savedEntryId]);
              setSavedEntryIds((prev) =>
                prev[submittedKey] === savedEntryId ? prev : { ...prev, [submittedKey]: savedEntryId },
              );
              const prevGroupMeta = groupEntriesRef.current[code];
              const primaryNameKey = gameRef.current.here[0]?.name.trim().toLowerCase() ?? "";
              const isPrimaryPlayer = gameRef.current.here[0]
                ? player === gameRef.current.here[0] ||
                  (primaryNameKey.length > 0 && player.name.trim().toLowerCase() === primaryNameKey)
                : false;
              const nextPlayerEntryIds: Record<string, number> = {
                ...(prevGroupMeta?.playerEntryIds ?? {}),
                [submittedKey]: savedEntryId,
              };
              const nextGroupMeta: SavedGroupBoardEntry = {
                entryId: isPrimaryPlayer ? savedEntryId : (prevGroupMeta?.entryId ?? null),
                entryKey: prevGroupMeta?.entryKey ?? null,
                nickname: isPrimaryPlayer ? submittedNick : (prevGroupMeta?.nickname ?? ""),
                ...(isPrimaryPlayer ? { answers } : prevGroupMeta?.answers ? { answers: prevGroupMeta.answers } : {}),
                playerEntryIds: nextPlayerEntryIds,
                ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
              };
              const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, nextGroupMeta);
              groupEntriesRef.current = nextGroupEntries;
              setGroupEntries(nextGroupEntries);
              if (startOwnerUid) {
                rememberOwnedGroupReceipt(startOwnerUid, code, nextGroupMeta);
              }
              if (isPrimaryPlayer) {
                setBoardEntryId(savedEntryId);
                boardEntryIdRef.current = savedEntryId;
                setBoardNickname(submittedNick);
                boardNicknameRef.current = submittedNick;
                recordConfirmedPrimaryGroupSubmission({
                  ownerUid: startOwnerUid,
                  groupCode: code,
                  entryId: savedEntryId,
                  nickname: submittedNick,
                  answers,
                  stepTimes: roundedTimes,
                  packVersion: playedPackVersionRef.current,
                });
              }
            }
            if (isReplacementTarget) {
              saveLastPlayerName(submittedNick);
              setConflictOldName("");
              setConflictName("");
              setRefusedBoardName(null);
              const oldKey = player.name.trim().toLowerCase();
              setGame((g) => ({
                ...g,
                here: g.here.map((p) =>
                  p.name.trim().toLowerCase() === oldKey
                    ? { ...p, name: submittedNick, entryId: savedEntryId ?? p.entryId }
                    : p,
                ),
              }));
            } else if (savedEntryId) {
              setRefusedBoardName(null);
              const nextHere = gameRef.current.here.map((p) =>
                p.name.trim().toLowerCase() === submittedKey ? { ...p, entryId: savedEntryId } : p,
              );
              gameRef.current = { ...gameRef.current, here: nextHere };
              setGame((g) => ({
                ...g,
                here: g.here.map((p) =>
                  p.name.trim().toLowerCase() === submittedKey ? { ...p, entryId: savedEntryId } : p,
                ),
              }));
            }
            if (savedEntryId && !isLegacyPack && gameRef.current.phase === "results") {
              saveGame({
                packId: pack.id,
                ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
                groupCode: groupCodeRef.current ?? code,
                joinedGroups: joinedGroupsRef.current,
                groupEntries: groupEntriesRef.current,
                ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
                ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
                boardNickname: boardNicknameRef.current,
                boardEntryId: boardEntryIdRef.current,
                boardEntryKey: boardEntryKeyRef.current,
                linkSenderName,
                linkSenderEntryId,
                ...gameRef.current,
              });
            }
            savedKeysRef.current.add(`${code}:${submittedKey}`);
          } catch (err) {
            const errOwnerUid = latestAuthRef.current?.isAuthenticated
              ? (latestAuthRef.current.user?.uid || "signed-in")
              : null;
            if (
              reqGen !== submitGenRef.current ||
              errOwnerUid !== startOwnerUid
            ) {
              return;
            }
            if (isDailyPackChangedError(err)) {
              markPackChanged();
              return;
            }
            if (playerRecoveredByRead(submittedKey)) {
              continue;
            }
            if (err instanceof GuessApiError && (err.status === 409 || (err.status < 500 && err.reason === "nickname_refused"))) {
              clearLastPlayerNameIfMatches(player.name);
              const safeConflictError = readerSafeBoardError(
                err,
                "Pick another name to put this score on the board.",
              );
              const isRefusedPrimary = herePlayers.indexOf(player) === 0;
              const fallbackName =
                !isReplacementTarget &&
                isRefusedPrimary &&
                !gameRef.current.here.some(
                  (p) => p !== player && p.name.trim().toLowerCase() === "you",
                )
                  ? "You"
                  : player.name;
              if (!isReplacementTarget && fallbackName !== player.name) {
                const refusedKey = player.name.trim().toLowerCase();
                const nextHere = gameRef.current.here.map((p) =>
                  p.name.trim().toLowerCase() === refusedKey ? { ...p, name: fallbackName } : p,
                );
                gameRef.current = { ...gameRef.current, here: nextHere };
                setGame((g) => ({
                  ...g,
                  here: g.here.map((p) =>
                    p.name.trim().toLowerCase() === refusedKey ? { ...p, name: fallbackName } : p,
                  ),
                }));
              }
              const refusedPayload: RefusedBoardName = {
                groupCode: code,
                name: fallbackName,
                error: safeConflictError,
                ownerUid: startOwnerUid,
              };
              ownerRefusedBoardNameRef.current[startOwnerUid ?? "__guest__"] = refusedPayload;
              setRefusedBoardName(refusedPayload);
              setSaveStatus("conflict");
              setSaveError(safeConflictError);
              setConflictOldName(fallbackName);
              setConflictName("");
            } else {
              setSaveStatus("error");
              setSaveError(readerSafeBoardError(err, "Could not save your finished game right now."));
            }
            return;
          }
        }
        const finalMeta = groupEntriesRef.current[code];
        const finalIds = finalMeta?.playerEntryIds ?? {};
        const usedFinalIds = new Set<number>();
        let allCompletePlayersConfirmed = true;
        for (let cpIdx = 0; cpIdx < complete.length; cpIdx++) {
          const cp = complete[cpIdx];
          const liveCp = gameRef.current.here[cpIdx];
          const isCpReplaced = Boolean(conflictReplacement && cp.name === conflictReplacement.oldName);
          const cpKey = (isCpReplaced ? conflictReplacement!.newName : cp.name).trim().toLowerCase();
          const cpIsPrimaryUnnamed = !isCpReplaced && cpIdx === 0 && cpKey === "you";
          const cpId =
            (cpIsPrimaryUnnamed
              ? (finalMeta?.entryId ?? finalIds.you ?? boardEntryIdRef.current)
              : finalIds[cpKey]) ??
            (liveCp?.entryId && liveCp.entryId > 0 ? liveCp.entryId : null) ??
            (cp.entryId && cp.entryId > 0 ? cp.entryId : null);
          if (typeof cpId !== "number" || cpId <= 0 || usedFinalIds.has(cpId)) {
            allCompletePlayersConfirmed = false;
            break;
          }
          usedFinalIds.add(cpId);
        }
        if (!allCompletePlayersConfirmed) {
          setSaveStatus("error");
          setSaveError(
            "Could not confirm a separate board row for every player with the exact same answers and timing. Try saving again.",
          );
          return;
        }
        if (!joinedGroupsRef.current.includes(code)) {
          const nextJoined = [...joinedGroupsRef.current, code];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        if (!isLegacyPack && gameRef.current.phase === "results") {
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: joinedGroupsRef.current,
            groupEntries: groupEntriesRef.current,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
        }
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        setPublicRefreshTick((t) => t + 1);
      } finally {
        if (reqGen === submitGenRef.current) {
          saveInFlightRef.current = false;
          inFlightSaveOwnerRef.current = null;
        }
      }
    },
    [pack, storedEntries, game.link, isLegacyPack, linkSenderName, linkSenderEntryId, applyStoredBoardResponse, storedEntryConflictsWithLocal, rememberOwnEntryIds, markPackChanged, isResultOwnerMismatchForCurrentAuth],
  );

  const primaryEntryId = useMemo(() => {
    const firstEntry = game.here[0];
    if (!firstEntry) return null;
    const first = firstEntry.name.trim().toLowerCase();
    if (first === "you" && boardEntryId) return boardEntryId;
    const direct = firstEntry.entryId ?? savedEntryIds[first] ?? null;
    if (direct) return direct;
    const firstMatchedAccountId = accountMatchedOwnServerIds.values().next().value;
    return typeof firstMatchedAccountId === "number" && firstMatchedAccountId > 0
      ? firstMatchedAccountId
      : null;
  }, [game.here, savedEntryIds, boardEntryId, accountMatchedOwnServerIds]);

  const myEntryIds = ownEntryIdSet;

  const currentAuthUidForPublic = auth?.isAuthenticated ? (auth.user?.uid || "signed-in") : null;
  const authIsLoading = Boolean(auth?.isLoading);
  const activeGroupMetaForPublic = groupCode ? groupEntries[groupCode] : undefined;
  const activeGroupReceiptIsForeign = Boolean(
    activeGroupMetaForPublic?.ownerUid &&
      (activeGroupMetaForPublic.ownerUid !== currentAuthUidForPublic ||
        (resultOwnerUidRef.current !== null &&
          activeGroupMetaForPublic.ownerUid !== resultOwnerUidRef.current)),
  );
  const foreignOrPendingJoinedOwner = Boolean(
    (authIsLoading && resultOwnerUid !== null) ||
      (auth?.isAuthenticated &&
        ((resultOwnerUid !== null && resultOwnerUid !== authUserKey) ||
          activeGroupReceiptIsForeign)),
  );
  const publicBoardRequestEntryId =
    game.phase === "results" &&
    !activeGroupReceiptIsForeign &&
    !(authIsLoading && resultOwnerUid !== null) &&
    !(auth?.isAuthenticated && resultOwnerUid !== null && resultOwnerUid !== currentAuthUidForPublic)
      ? (primaryEntryId ?? accountPublicEntryId)
      : null;

  useEffect(() => {
    if (isLegacyPack || packChanged || restoreVersionMismatch || (game.phase !== "results" && !(game.phase === "home" && showStartBoard))) return;
    let cancelled = false;
    const reqOwner = currentAuthUidForPublic;
    const reqResultOwner = resultOwnerUidRef.current;
    const reqEntryId = publicBoardRequestEntryId;
    const prevBoardCtx = publicBoardContextRef.current;
    if (
      prevBoardCtx &&
      (prevBoardCtx.day !== pack.id ||
        prevBoardCtx.authUid !== reqOwner ||
        prevBoardCtx.resultOwnerUid !== reqResultOwner ||
        prevBoardCtx.entryId !== reqEntryId)
    ) {
      publicBoardContextRef.current = null;
      setPublicBoard(null);
    }
    setPublicBoardLoading(true);
    setPublicBoardError(null);
    fetchPublicBoard(pack.id, publicPage, 20, reqEntryId)
      .then((res) => {
        const hasBadEntry =
          Array.isArray(res?.entries) &&
          res.entries.some((entry) => {
            if (!entry || typeof entry !== "object") return true;
            return typeof (entry as { nickname?: unknown }).nickname !== "string";
          });
        const countZeroMismatch =
          publicPage === 1 &&
          typeof res?.total_count === "number" &&
          res.total_count > 0 &&
          Array.isArray(res.entries) &&
          res.entries.length === 0 &&
          !res.pure_luck &&
          !res.me;
        if (
          !res ||
          typeof res.total_count !== "number" ||
          !Array.isArray(res.entries) ||
          hasBadEntry ||
          countZeroMismatch
        ) {
          throw new Error("Unreadable public board response.");
        }
        if (cancelled) return;
        const latestAuth = latestAuthRef.current;
        const currentOwnerForPublic = latestAuth?.isAuthenticated
          ? (latestAuth.user?.uid || "signed-in")
          : null;
        if (
          (latestAuth?.isLoading && (reqOwner !== null || resultOwnerUidRef.current !== null)) ||
          reqOwner !== currentOwnerForPublic ||
          resultOwnerUidRef.current !== reqResultOwner
        ) {
          return;
        }
        const activeCodeForPublic = groupCodeRef.current;
        const activeMetaForPublic = activeCodeForPublic ? groupEntriesRef.current[activeCodeForPublic] : undefined;
        const foreignOrPendingForPublic = Boolean(
          (activeMetaForPublic?.ownerUid &&
            (activeMetaForPublic.ownerUid !== currentOwnerForPublic ||
              (resultOwnerUidRef.current !== null &&
                activeMetaForPublic.ownerUid !== resultOwnerUidRef.current))) ||
            (resultOwnerUidRef.current !== null &&
              currentOwnerForPublic !== null &&
              resultOwnerUidRef.current !== currentOwnerForPublic),
        );
        if (
          !foreignOrPendingForPublic &&
          gameRef.current.phase === "results" &&
          reqEntryId &&
          Boolean(playedPackVersionRef.current || normalizePackVersion(packVersion))
        ) {
          const meRow =
            res.me ?? res.entries.find((e) => e.entry_id === reqEntryId) ?? null;
          const primaryLocal = gameRef.current.here[0];
          if (
            meRow &&
            primaryLocal &&
            primaryLocal.guesses.length === pack.cards.length &&
            primaryLocal.guesses.every((g) => typeof g === "number")
          ) {
            const expectedScore = totalPoints(pack, primaryLocal);
            const expectedSteps = pack.steps.map((_, s) => stepScore(pack, primaryLocal, s).points);
            const stepMismatch =
              !Array.isArray(meRow.step_points) ||
              meRow.step_points.length !== pack.steps.length ||
              meRow.step_points.some(
                (v, idx) => typeof v !== "number" || !Number.isFinite(v) || v !== expectedSteps[idx],
              );
            if (meRow.points !== expectedScore || stepMismatch) {
              markPackChanged();
              return;
            }
          }
        }
        publicBoardContextRef.current = {
          day: pack.id,
          authUid: reqOwner,
          resultOwnerUid: reqResultOwner,
          entryId: reqEntryId,
        };
        setPublicBoard(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setPublicBoardError(describePublicBoardError(err, dayPossessive));
        }
      })
      .finally(() => {
        if (!cancelled) setPublicBoardLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isLegacyPack, packChanged, restoreVersionMismatch, game.phase, showStartBoard, pack, packVersion, dayPossessive, publicPage, publicBoardRequestEntryId, currentAuthUidForPublic, resultOwnerUid, authIsLoading, publicRefreshTick, markPackChanged]);

  const refreshAdminHidden = useCallback(
    async (token: string) => {
      const resp = await fetchAdminHiddenEntries(pack.id, token, groupCode);
      if (resp.authorized) {
        setHiddenEntries(resp.entries);
      }
    },
    [pack.id, groupCode],
  );

  useEffect(() => {
    if (isLegacyPack || (game.phase !== "results" && !(game.phase === "home" && showStartBoard))) return;
    if (!hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) return;
    let cancelled = false;
    (async () => {
      try {
        const token = await (await import("@/lib/firebase")).getIdTokenAfterAuthReady();
        if (!token || cancelled) return;
        const resp = await fetchAdminHiddenEntries(pack.id, token, groupCode);
        if (!cancelled && resp.authorized) {
          setAdminToken(token);
          setHiddenEntries(resp.entries);
        }
      } catch {
        // Non-admin reader or unavailable auth check: stay hidden from readers cleanly.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isLegacyPack, game.phase, showStartBoard, pack.id, groupCode]);

  const handleConfirmHide = useCallback(async () => {
    if (!adminToken || !pendingHide) return;
    setHideBusy(true);
    setModerationError(null);
    try {
      await adminHideGuessEntry(pendingHide.entryId, adminToken);
      setPendingHide(null);
      if (groupCode) await loadBoard(groupCode);
      setPublicRefreshTick((t) => t + 1);
      await refreshAdminHidden(adminToken);
    } catch (err) {
      setModerationError(readerSafeBoardError(err, "Could not hide that entry right now."));
    } finally {
      setHideBusy(false);
    }
  }, [adminToken, pendingHide, groupCode, loadBoard, refreshAdminHidden]);

  const handleUnhideEntry = useCallback(
    async (entryId: number) => {
      if (!adminToken) return;
      setUnhideBusyId(entryId);
      setModerationError(null);
      try {
        await adminUnhideGuessEntry(entryId, adminToken);
        if (groupCode) await loadBoard(groupCode);
        setPublicRefreshTick((t) => t + 1);
        await refreshAdminHidden(adminToken);
      } catch (err) {
        setModerationError(readerSafeBoardError(err, "Could not put that entry back right now."));
      } finally {
        setUnhideBusyId(null);
      }
    },
    [adminToken, groupCode, loadBoard, refreshAdminHidden],
  );

  useEffect(() => {
    setReportedEntryIds([]);
    setOwnBoardEntryIds(isLegacyPack ? [] : loadOwnBoardEntryIds(pack.id));
    setBlockedNames(isLegacyPack ? [] : loadBlockedBoardNames());
    setPendingReport(null);
    setReportConfirmedBoard(null);
    setReportError(null);
  }, [pack.id, isLegacyPack]);

  const handleBlockName = useCallback(
    (name: string) => {
      if (isLegacyPack) return;
      const updated = addBlockedBoardName(name);
      setBlockedNames(updated);
      const blockedKey = normalizeBlockedBoardName(name);
      if (pendingReport && normalizeBlockedBoardName(pendingReport.nickname) === blockedKey) {
        setPendingReport(null);
        setReportError(null);
      }
    },
    [isLegacyPack, pendingReport],
  );

  const handleUnblockName = useCallback(
    (name: string) => {
      if (isLegacyPack) return;
      setBlockedNames(removeBlockedBoardName(name));
    },
    [isLegacyPack],
  );

  const reportedEntryIdSet = useMemo(() => new Set(reportedEntryIds), [reportedEntryIds]);

  const handleConfirmReport = useCallback(async () => {
    if (!pendingReport) return;
    setReportBusy(true);
    setReportError(null);
    try {
      const target = pendingReport;
      await reportGuessBoardName({
        day: pack.id,
        board: target.board,
        entryId: target.entryId,
        groupCode: target.board === "group" ? groupCode : null,
      });
      setReportedEntryIds((prev) => (prev.includes(target.entryId) ? prev : [...prev, target.entryId]));
      setReportConfirmedBoard(target.board);
      setPendingReport(null);
      setPublicRefreshTick((prev) => prev + 1);
      if (groupCode) {
        void loadBoard(groupCode);
      }
    } catch (err) {
      setReportError(readerSafeBoardError(err, "Could not send that report right now. Try again."));
    } finally {
      setReportBusy(false);
    }
  }, [pendingReport, pack.id, groupCode, loadBoard]);

  // If the stored board already contains this phone's identical answers, no add button is needed.
  useEffect(() => {
    if (isLegacyPack || saveStatus === "conflict" || refusedBoardName || (!pendingJoinBoard && saveStatus !== "error") || !groupCode || storedEntries.length === 0) return;
    if (auth?.isLoading || latestAuthRef.current?.isLoading) return;
    const codeSavedMeta = groupEntries[groupCode];
    const firstPlayer = game.here[0];
    const recoveryOwnerUid = latestAuthRef.current?.isAuthenticated
      ? (latestAuthRef.current.user?.uid || "signed-in")
      : null;
    const savedSub =
      !codeSavedMeta &&
      firstPlayer &&
      firstPlayer.guesses.length === pack.cards.length &&
      firstPlayer.guesses.every((g) => typeof g === "number")
        ? (() => {
            const ans = firstPlayer.guesses.map((g) => (typeof g === "number" ? g : 0));
            const rTimes = pack.steps.map((_, s) =>
              Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(firstPlayer.times[s] ?? 0))),
            );
            const sub = loadSavedDailySubmission(
              pack.id,
              buildDailySubmissionFingerprint(ans, rTimes, playedPackVersionRef.current),
              recoveryOwnerUid,
            );
            return sub?.groupCode === groupCode ? sub : null;
          })()
        : null;
    const matchedEntries: Array<{ local: PlayerEntry; server: PlayerEntry }> = [];
    const usedServerEntryIds = new Set<number>();
    const allStored =
      game.here.length > 0 &&
      game.here.every((p, idx) => {
        const key = p.name.trim().toLowerCase();
        const isUnnamed = key === "you";
        const isPrimary = idx === 0;
        const targetEntryId =
          p.entryId ??
          (isPrimary && isUnnamed
            ? (codeSavedMeta?.entryId ?? savedSub?.entryId ?? boardEntryId)
            : codeSavedMeta?.playerEntryIds?.[key] ?? null);
        const targetNickname =
          isPrimary && isUnnamed
            ? (codeSavedMeta?.nickname ?? savedSub?.nickname ?? boardNickname)
            : isUnnamed
              ? null
              : p.name;
        const match = storedEntries.find((s) => {
          if (typeof s.entryId === "number" && usedServerEntryIds.has(s.entryId)) {
            return false;
          }
          if (targetEntryId) {
            return s.entryId === targetEntryId;
          }
          if (!targetNickname) return false;
          if (s.name.toLowerCase() !== targetNickname.trim().toLowerCase()) return false;
          return pack.steps.every((_, stepIdx) => {
            const localT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(p.times[stepIdx] ?? 0)));
            const matchT = Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(s.times[stepIdx] ?? 0)));
            return localT === matchT;
          });
        });
        if (!match || !match.guesses.every((val, gIdx) => val === p.guesses[gIdx])) return false;
        if (storedEntryConflictsWithLocal(match, p)) return false;
        if (typeof match.entryId === "number") {
          usedServerEntryIds.add(match.entryId);
        }
        matchedEntries.push({ local: p, server: match });
        return true;
      });
    if (allStored) {
      const nextPlayerEntryIds: Record<string, number> = {
        ...(codeSavedMeta?.playerEntryIds ?? {}),
      };
      const discoveredIds: number[] = [];
      let nextPrimaryId = codeSavedMeta?.entryId ?? boardEntryIdRef.current ?? null;
      let nextPrimaryNick = codeSavedMeta?.nickname ?? boardNicknameRef.current ?? null;
      const nextHere = gameRef.current.here.map((p, idx) => {
        const found = matchedEntries.find((m) => m.local === p);
        const serverId = found?.server.entryId;
        if (typeof serverId === "number" && Number.isInteger(serverId) && serverId > 0) {
          const pKey = p.name.trim().toLowerCase();
          nextPlayerEntryIds[pKey] = serverId;
          discoveredIds.push(serverId);
          if (idx === 0) {
            nextPrimaryId = serverId;
            if (!nextPrimaryNick && found?.server.name) {
              nextPrimaryNick = found.server.name;
            }
          }
          return { ...p, entryId: serverId };
        }
        return p;
      });
      if (discoveredIds.length > 0) {
        rememberOwnEntryIds(discoveredIds);
        const nextGroupMeta: SavedGroupBoardEntry = {
          entryId: nextPrimaryId,
          entryKey: codeSavedMeta?.entryKey ?? null,
          nickname: nextPrimaryNick,
          ...(codeSavedMeta?.answers ? { answers: codeSavedMeta.answers } : {}),
          ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
          ...(codeSavedMeta?.ownerUid ? { ownerUid: codeSavedMeta.ownerUid } : {}),
        };
        const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, groupCode, nextGroupMeta);
        groupEntriesRef.current = nextGroupEntries;
        setGroupEntries(nextGroupEntries);
        if (nextGroupMeta.ownerUid) {
          rememberOwnedGroupReceipt(nextGroupMeta.ownerUid, groupCode, nextGroupMeta);
        }
        if (nextPrimaryId) {
          setBoardEntryId(nextPrimaryId);
          boardEntryIdRef.current = nextPrimaryId;
        }
        if (nextPrimaryNick) {
          setBoardNickname(nextPrimaryNick);
          boardNicknameRef.current = nextPrimaryNick;
        }
        gameRef.current = { ...gameRef.current, here: nextHere };
        setGame((g) => ({ ...g, here: nextHere }));
      }
      const nextJoined = joinedGroupsRef.current.includes(groupCode)
        ? joinedGroupsRef.current
        : [...joinedGroupsRef.current, groupCode];
      joinedGroupsRef.current = nextJoined;
      setJoinedGroups(nextJoined);
      for (const m of matchedEntries) {
        savedKeysRef.current.add(`${groupCode}:${m.local.name.trim().toLowerCase()}`);
      }
      boardRecoveryGenRef.current += 1;
      if (!isLegacyPack && gameRef.current.phase === "results") {
        saveGame({
          packId: pack.id,
          ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
          groupCode,
          joinedGroups: nextJoined,
          groupEntries: groupEntriesRef.current,
          ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
          ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
          boardNickname: boardNicknameRef.current,
          boardEntryId: boardEntryIdRef.current,
          boardEntryKey: boardEntryKeyRef.current,
          linkSenderName,
          linkSenderEntryId,
          ...gameRef.current,
        });
      }
      setSaveError(null);
      setSaveStatus("saved");
      saveStatusRef.current = "saved";
      pendingJoinBoardRef.current = false;
      setPendingJoinBoard(false);
    }
  }, [isLegacyPack, pendingJoinBoard, saveStatus, refusedBoardName, auth?.isLoading, groupCode, groupEntries, boardEntryId, boardNickname, storedEntries, game.here, pack, storedEntryConflictsWithLocal, rememberOwnEntryIds, rememberOwnedGroupReceipt, linkSenderName, linkSenderEntryId]);

  useEffect(() => {
    if (!hydrated || isLegacyPack || !auth || auth.isLoading) return;
    if (!auth.isAuthenticated || !authUserKey) {
      hydratedAuthUserKeyRef.current = null;
      setAccountHydrateDone(false);
      setAccountStreak(0);
      setAccountPublicEntryId(null);
      return;
    }
    let cancelled = false;
    const startInteractionGen = localInteractionGenRef.current;
    const startedOnHome = gameRef.current.phase === "home";
    hydratedAuthUserKeyRef.current = null;
    setAccountHydrateDone(false);
    setAccountSyncError(null);

    const applyAccountDaily = (synced: NonNullable<Awaited<ReturnType<typeof fetchMyGuessGames>>>["daily_game"]) => {
      if (!synced) return;
      const syncedVersion = normalizePackVersion(
        typeof synced.meta_json?.pack_version === "string" ? synced.meta_json.pack_version : null,
      );
      const currentVersion = normalizePackVersion(packVersion);
      if (packVersionsConflict(syncedVersion, currentVersion)) return;
      const hydratedDaily = hydrateDailyFromSyncedGame(pack, synced);
      if (Boolean(syncedVersion || currentVersion)) {
        if (!Array.isArray(synced.answers) || synced.answers.length !== pack.cards.length) {
          return;
        }
        const seenIndices = new Set<number>();
        for (const ans of synced.answers) {
          if (
            !ans ||
            typeof ans.card_index !== "number" ||
            !Number.isInteger(ans.card_index) ||
            ans.card_index < 0 ||
            ans.card_index >= pack.cards.length ||
            seenIndices.has(ans.card_index)
          ) {
            return;
          }
          seenIndices.add(ans.card_index);
          const targetCard = pack.cards[ans.card_index];
          if (!targetCard) return;
          const expectedCardId = (targetCard.id || `card-${ans.card_index}`).trim().slice(0, 80);
          if (typeof ans.card_id === "string" && ans.card_id.trim() && ans.card_id.trim() !== expectedCardId) {
            return;
          }
          const restoredGuess = hydratedDaily.entry.guesses[ans.card_index];
          if (!isValidGuess(targetCard, restoredGuess)) {
            return;
          }
          if (
            typeof ans.points !== "number" ||
            !Number.isFinite(ans.points) ||
            ans.points !== pointsFor(targetCard, restoredGuess)
          ) {
            return;
          }
        }
        if (seenIndices.size !== pack.cards.length) return;
        if (typeof synced.score === "number" && synced.score !== totalPoints(pack, hydratedDaily.entry)) {
          return;
        }
      }
      playedPackVersionRef.current = syncedVersion;
      const activeGroupCode = groupCodeRef.current || initialGroupCodeRef.current || null;
      const accountGroupCode = hydratedDaily.groupCode;
      const accountEntryId = hydratedDaily.boardEntryId;
      const activeCurrentMeta = activeGroupCode ? groupEntriesRef.current[activeGroupCode] : undefined;
      const activeOwnedBackup = activeGroupCode
        ? (ownerGroupEntriesRef.current[authUserKey]?.[activeGroupCode] ?? null)
        : null;
      const existingActiveMeta =
        activeCurrentMeta?.ownerUid === authUserKey
          ? activeCurrentMeta
          : (activeOwnedBackup ?? activeCurrentMeta);
      const sameAccountIndependentReceipt = Boolean(
        activeGroupCode &&
          existingActiveMeta &&
          typeof existingActiveMeta.entryId === "number" &&
          Number.isInteger(existingActiveMeta.entryId) &&
          existingActiveMeta.entryId > 0 &&
          existingActiveMeta.ownerUid &&
          existingActiveMeta.ownerUid === authUserKey,
      );
      const activeGroupAlreadyJoined = Boolean(
        activeGroupCode &&
          ((accountGroupCode !== null &&
            accountGroupCode === activeGroupCode &&
            accountEntryId !== null) ||
            sameAccountIndependentReceipt),
      );
      const needsAddToActiveGroup = Boolean(activeGroupCode && !activeGroupAlreadyJoined);

      if (saveInFlightRef.current && inFlightSaveOwnerRef.current !== authUserKey) {
        submitGenRef.current += 1;
        saveInFlightRef.current = false;
        inFlightSaveOwnerRef.current = null;
      }
      if (
        (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) ||
        (inFlightRenameOwnerRef.current !== null && inFlightRenameOwnerRef.current !== authUserKey)
      ) {
        renameReqGenRef.current += 1;
        inFlightRenameOwnerRef.current = null;
        setRenameBusy(false);
        setRenameError(null);
        setBoardNameDraft("");
        setSendNameDraft("");
        setSendNameError(null);
        setSendNamePromptOpen(false);
      }
      resultOwnerUidRef.current = authUserKey;
      setResultOwnerUid(authUserKey);
      setAccountSyncError(null);
      hydratedFromAccountRef.current = true;
      setHydratedFromAccount(true);
      setSaved(null);
      if (accountGroupCode && accountEntryId !== null) {
        savedKeysRef.current.add(`${accountGroupCode}:you`);
        if (!joinedGroupsRef.current.includes(accountGroupCode)) {
          const nextJoined = [...joinedGroupsRef.current, accountGroupCode];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
        const prevMeta = groupEntriesRef.current[accountGroupCode];
        const ownedBackupMeta = ownerGroupEntriesRef.current[authUserKey]?.[accountGroupCode];
        const sameEntryMeta =
          (prevMeta && prevMeta.entryId === accountEntryId && (!prevMeta.ownerUid || prevMeta.ownerUid === authUserKey) ? prevMeta : undefined) ??
          (ownedBackupMeta && ownedBackupMeta.entryId === accountEntryId ? ownedBackupMeta : undefined);
        const nextMeta: SavedGroupBoardEntry = {
          entryId: accountEntryId,
          entryKey: sameEntryMeta?.entryKey ?? null,
          nickname: sameEntryMeta?.nickname ?? null,
          ...(sameEntryMeta?.answers ? { answers: sameEntryMeta.answers } : {}),
          ...(sameEntryMeta?.playerEntryIds ? { playerEntryIds: sameEntryMeta.playerEntryIds } : {}),
          ownerUid: authUserKey,
        };
        groupEntriesRef.current = { ...groupEntriesRef.current, [accountGroupCode]: nextMeta };
        setGroupEntries((prev) => ({ ...prev, [accountGroupCode]: nextMeta }));
        rememberOwnedGroupReceipt(authUserKey, accountGroupCode, nextMeta);
      }
      if (sameAccountIndependentReceipt && activeGroupCode && existingActiveMeta) {
        groupEntriesRef.current = withSavedGroupBoardEntry(groupEntriesRef.current, activeGroupCode, existingActiveMeta);
        setGroupEntries((prev) => withSavedGroupBoardEntry(prev, activeGroupCode, existingActiveMeta));
        savedKeysRef.current.add(`${activeGroupCode}:you`);
        if (!joinedGroupsRef.current.includes(activeGroupCode)) {
          const nextJoined = [...joinedGroupsRef.current, activeGroupCode];
          joinedGroupsRef.current = nextJoined;
          setJoinedGroups(nextJoined);
        }
      }
      if (accountEntryId) {
        rememberOwnEntryIds([accountEntryId]);
        setAccountPublicEntryId(accountEntryId);
      } else {
        setAccountPublicEntryId(null);
      }

      let hydratedEntry: PlayerEntry;
      let activeGroupEntryId: number | null = null;
      if (needsAddToActiveGroup) {
        if (activeGroupCode) {
          savedKeysRef.current.delete(`${activeGroupCode}:you`);
          if (joinedGroupsRef.current.includes(activeGroupCode)) {
            const prunedJoined = joinedGroupsRef.current.filter((g) => g !== activeGroupCode);
            joinedGroupsRef.current = prunedJoined;
            setJoinedGroups(prunedJoined);
          }
          if (activeGroupCode in groupEntriesRef.current) {
            const doomed = groupEntriesRef.current[activeGroupCode];
            if (doomed?.ownerUid) {
              rememberOwnedGroupReceipt(doomed.ownerUid, activeGroupCode, doomed);
            }
            const prunedEntries = { ...groupEntriesRef.current };
            delete prunedEntries[activeGroupCode];
            groupEntriesRef.current = prunedEntries;
            setGroupEntries(prunedEntries);
          }
        }
        if (refusedBoardNameRef.current) {
          const prevRefused = refusedBoardNameRef.current;
          ownerRefusedBoardNameRef.current[prevRefused.ownerUid ?? "__guest__"] = prevRefused;
          if (prevRefused.ownerUid !== authUserKey) {
            setRefusedBoardName(null);
            setConflictOldName("");
            setConflictName("");
            setSaveError(null);
          }
        }
        pendingJoinBoardRef.current = true;
        setPendingJoinBoard(true);
        setSaveStatus("idle");
        setBoardNickname(null);
        boardNicknameRef.current = null;
        setBoardEntryKey(null);
        boardEntryKeyRef.current = null;
        setBoardEntryId(null);
        boardEntryIdRef.current = null;
        setSavedEntryIds((prev) => {
          if (!("you" in prev)) return prev;
          const next = { ...prev };
          delete next.you;
          return next;
        });
        hydratedEntry = { ...hydratedDaily.entry, entryId: undefined };
      } else {
        const targetCode = activeGroupCode ?? accountGroupCode;
        const existingMeta = targetCode ? groupEntriesRef.current[targetCode] : undefined;
        activeGroupEntryId =
          (!activeGroupCode || accountGroupCode === activeGroupCode ? accountEntryId : null) ??
          existingMeta?.entryId ??
          null;
        pendingJoinBoardRef.current = false;
        setPendingJoinBoard(false);
        setSaveStatus("saved");
        setBoardNickname(existingMeta?.nickname ?? null);
        boardNicknameRef.current = existingMeta?.nickname ?? null;
        setBoardEntryKey(existingMeta?.entryKey ?? null);
        boardEntryKeyRef.current = existingMeta?.entryKey ?? null;
        setBoardEntryId(activeGroupEntryId);
        boardEntryIdRef.current = activeGroupEntryId;
        if (activeGroupEntryId) {
          setSavedEntryIds((prev) => ({ ...prev, you: activeGroupEntryId as number }));
        }
        hydratedEntry = { ...hydratedDaily.entry, entryId: activeGroupEntryId ?? undefined };
      }

      if (
        resultOwnerUidRef.current !== null &&
        resultOwnerUidRef.current !== authUserKey &&
        (gameRef.current.here.length > 1 || refusedBoardNameRef.current !== null)
      ) {
        ownerLocalGameSnapshotRef.current[resultOwnerUidRef.current] = {
          here: gameRef.current.here,
          refusedBoardName: refusedBoardNameRef.current,
          groupCode: groupCodeRef.current,
        };
      }
      const stashedForOwner = ownerLocalGameSnapshotRef.current[authUserKey];
      const restoreExtraHere =
        stashedForOwner &&
        (!activeGroupCode || !stashedForOwner.groupCode || stashedForOwner.groupCode === activeGroupCode) &&
        stashedForOwner.here.length > 1
          ? stashedForOwner.here.slice(1)
          : [];
      const nextGame: Game = {
        phase: "results",
        index: Math.max(0, pack.cards.length - 1),
        turn: 0,
        here: [hydratedEntry, ...restoreExtraHere],
        link: gameRef.current.link,
      };
      gameRef.current = nextGame;
      setGame(nextGame);
      if (
        stashedForOwner?.refusedBoardName &&
        activeGroupCode &&
        stashedForOwner.refusedBoardName.groupCode === activeGroupCode
      ) {
        const restoredRefKey = stashedForOwner.refusedBoardName.name.trim().toLowerCase();
        const stillUnconfirmed = nextGame.here.some(
          (p) =>
            p.name.trim().toLowerCase() === restoredRefKey &&
            !(groupEntriesRef.current[activeGroupCode]?.playerEntryIds?.[restoredRefKey]),
        );
        if (stillUnconfirmed) {
          setRefusedBoardName(stashedForOwner.refusedBoardName);
          setSaveStatus("conflict");
          setConflictOldName(stashedForOwner.refusedBoardName.name);
          setSaveError(
            stashedForOwner.refusedBoardName.error || "Pick another name to put this score on the board.",
          );
        }
      }

      if (
        activeGroupCode &&
        !needsAddToActiveGroup &&
        lastLoadedGroupBoardRef.current?.groupCode === activeGroupCode &&
        hasGroupBoardDisagreement(
          lastLoadedGroupBoardRef.current.entries,
          lastLoadedGroupBoardRef.current.packVersion,
          [hydratedEntry],
          groupEntriesRef.current[activeGroupCode],
          activeGroupEntryId,
        )
      ) {
        markPackChanged({ hideScores: true });
        return;
      }

      if (accountGroupCode && !initialGroupCodeRef.current && !groupCodeRef.current) {
        setGroupCode(accountGroupCode);
        if (accountEntryId !== null) {
          setJoinedGroups((prev) =>
            prev.includes(accountGroupCode) ? prev : [...prev, accountGroupCode],
          );
        }
        replaceGroupShareAddress(accountGroupCode, pack.id, !isTodayRef.current);
        void loadBoard(accountGroupCode);
      }
      setPublicRefreshTick((t) => t + 1);
    };

    (async () => {
      try {
        const pendingDaily = loadPendingGuessSaves(authUserKey).filter(
          (item) => item.game_kind === "daily" && item.day_pt === pack.id,
        );
        if (pendingDaily.length > 0) {
          setDailyAccountSyncPending(true);
          const flushRes = await flushPendingGuessSaves(authUserKey, {
            gameKind: "daily",
            getToken: auth.getToken,
          });
          for (const flushedGame of flushRes.flushed) {
            if (flushedGame.day_pt === pack.id) {
              await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, flushedGame);
            }
          }
          if (!cancelled) {
            const stillPending = flushRes.remaining.some((item) => item.day_pt === pack.id);
            setDailyAccountSyncPending(stillPending);
            if (stillPending) {
              syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:pending`;
            } else if (flushRes.flushed.some((g) => g.day_pt === pack.id)) {
              markCarriedInDay(authUserKey, pack.id);
            }
          }
        }
        let resp = await fetchMyGuessGames(pack.id, {
          includeAnswers: true,
          getToken: auth.getToken,
        });
        if (cancelled) return;
        if (!resp) {
          if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) {
            setAccountSyncError("Could not load your saved game right now. Please try again.");
          }
          return;
        }
        setAccountStreak(resp.daily_streak ?? 0);
        if (resp.daily_played && resp.daily_game) {
          const sameAccountSaveInFlight =
            saveInFlightRef.current && inFlightSaveOwnerRef.current === authUserKey;
          if (
            sameAccountSaveInFlight ||
            localInteractionGenRef.current !== startInteractionGen ||
            (startedOnHome && gameRef.current.phase !== "home")
          ) {
            return;
          }
          if (hasCompleteDailyGroupLink(resp.daily_game)) {
            clearPendingDailyGroupLink(authUserKey, pack.id);
          } else if (loadPendingDailyGroupLink(authUserKey, pack.id)) {
            await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, resp.daily_game);
            if (cancelled) return;
            const refreshedAfterRepair = await fetchMyGuessGames(pack.id, {
              includeAnswers: true,
              getToken: auth.getToken,
            });
            if (cancelled) return;
            if (refreshedAfterRepair?.daily_played && refreshedAfterRepair.daily_game) {
              resp = refreshedAfterRepair;
            }
          }
          if (!resp.daily_played || !resp.daily_game) return;
          syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${resp.daily_game.board_entry_id ?? 0}`;
          setDailyAccountSyncPending(false);
          const localMatches =
            gameRef.current.phase === "results" &&
            resp.daily_game.board_entry_id !== null &&
            boardEntryIdRef.current === resp.daily_game.board_entry_id;
          if (!localMatches) {
            applyAccountDaily(resp.daily_game);
          } else if (resultOwnerUidRef.current === null) {
            resultOwnerUidRef.current = authUserKey;
            setResultOwnerUid(authUserKey);
            const matchCode = groupCodeRef.current;
            if (
              matchCode &&
              groupEntriesRef.current[matchCode] &&
              !groupEntriesRef.current[matchCode].ownerUid
            ) {
              const ownedMeta: SavedGroupBoardEntry = {
                ...groupEntriesRef.current[matchCode],
                ownerUid: authUserKey,
              };
              const nextEntries = withSavedGroupBoardEntry(groupEntriesRef.current, matchCode, ownedMeta);
              groupEntriesRef.current = nextEntries;
              setGroupEntries(nextEntries);
              rememberOwnedGroupReceipt(authUserKey, matchCode, ownedMeta);
            }
          }
          return;
        }
        const currentGame = gameRef.current;
        if (
          resultOwnerUidRef.current !== null &&
          resultOwnerUidRef.current !== authUserKey
        ) {
          const freshHome: Game = {
            phase: "home",
            index: 0,
            turn: 0,
            here: [emptyEntry(pack, "You", "here")],
            link: currentGame.link,
          };
          for (const [gCode, entry] of Object.entries(groupEntriesRef.current)) {
            if (entry.ownerUid) {
              rememberOwnedGroupReceipt(entry.ownerUid, gCode, entry);
            }
          }
          groupEntriesRef.current = {};
          setGroupEntries({});
          joinedGroupsRef.current = [];
          setJoinedGroups([]);
          savedKeysRef.current.clear();
          setSavedEntryIds({});
          autoSubmittedRef.current = null;
          resultOwnerUidRef.current = null;
          setResultOwnerUid(null);
          hydratedFromAccountRef.current = false;
          setHydratedFromAccount(false);
          setSaved(null);
          pendingJoinBoardRef.current = false;
          setPendingJoinBoard(false);
          setBoardEntryId(null);
          boardEntryIdRef.current = null;
          setAccountPublicEntryId(null);
          accountPublicEntryIdRef.current = null;
          publicBoardContextRef.current = null;
          setPublicBoard(null);
          setBoardEntryKey(null);
          boardEntryKeyRef.current = null;
          setBoardNickname(null);
          boardNicknameRef.current = null;
          renameReqGenRef.current += 1;
          inFlightRenameOwnerRef.current = null;
          setRenameBusy(false);
          setRenameError(null);
          setBoardNameDraft("");
          setSendNameDraft("");
          setSendNameError(null);
          setSendNamePromptOpen(false);
          setSaveStatus("idle");
          setSaveError(null);
          setAccountSyncError(null);
          gameRef.current = freshHome;
          setGame(freshHome);
          return;
        }
        const primary = currentGame.here[0];
        if (
          currentGame.phase === "results" &&
          primary &&
          !packChangedRef.current &&
          !restoreVersionMismatchRef.current &&
          !(resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) &&
          !hasCarriedInDay(authUserKey, pack.id)
        ) {
          const candidateCarryGroup = pendingJoinBoardRef.current
            ? (joinedGroupsRef.current[0] ?? null)
            : groupCodeRef.current;
          const confirmedCarryGroup =
            candidateCarryGroup &&
            (groupEntriesRef.current[candidateCarryGroup]?.entryId ||
              (!pendingJoinBoardRef.current && boardEntryIdRef.current))
              ? candidateCarryGroup
              : null;
          const payload = buildDailySyncPayload(pack, primary, {
            editionCode: pack.code,
            packVersion: playedPackVersionRef.current,
            boardEntryId: boardEntryIdRef.current,
            groupCode: confirmedCarryGroup,
            source: "device",
          });
          const carryResp = await carryInMyGuessGames([payload], { getToken: auth.getToken });
          if (cancelled || !carryResp) return;
          markCarriedInDay(authUserKey, pack.id);
          syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${payload.board_entry_id ?? 0}`;
          const item = carryResp.results?.[0];
          if (item?.status === "saved" || item?.status === "already_saved") {
            void replayConfirmedGroupLinkAfterAccountWrite(authUserKey, item.game);
          }
          if (item?.status === "kept_existing_daily") {
            const refreshed = await fetchMyGuessGames(pack.id, {
              includeAnswers: true,
              getToken: auth.getToken,
            });
            if (
              !cancelled &&
              localInteractionGenRef.current === startInteractionGen &&
              refreshed?.daily_played &&
              refreshed.daily_game
            ) {
              setAccountStreak(refreshed.daily_streak ?? 0);
              applyAccountDaily(refreshed.daily_game);
            }
          } else if (item?.status === "saved") {
            if (resultOwnerUidRef.current === null) {
              resultOwnerUidRef.current = authUserKey;
              setResultOwnerUid(authUserKey);
            }
            if (
              confirmedCarryGroup &&
              groupEntriesRef.current[confirmedCarryGroup] &&
              !groupEntriesRef.current[confirmedCarryGroup].ownerUid
            ) {
              const ownedMeta: SavedGroupBoardEntry = {
                ...groupEntriesRef.current[confirmedCarryGroup],
                ownerUid: authUserKey,
              };
              const nextEntries = withSavedGroupBoardEntry(
                groupEntriesRef.current,
                confirmedCarryGroup,
                ownedMeta,
              );
              groupEntriesRef.current = nextEntries;
              setGroupEntries(nextEntries);
              rememberOwnedGroupReceipt(authUserKey, confirmedCarryGroup, ownedMeta);
            }
            void refreshAccountStreak();
            void refreshMyStats();
          }
        }
      } catch {
        // Offline or auth error: local game and board stay playable cleanly.
        if (
          !cancelled &&
          resultOwnerUidRef.current !== null &&
          resultOwnerUidRef.current !== authUserKey
        ) {
          setAccountSyncError("Could not load your saved game right now. Please try again.");
        }
      } finally {
        if (!cancelled) {
          hydratedAuthUserKeyRef.current = authUserKey;
          setAccountHydrateDone(true);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [hydrated, isLegacyPack, auth, authUserKey, pack, packVersion, loadBoard, refreshAccountStreak, refreshMyStats, rememberOwnEntryIds, rememberOwnedGroupReceipt, hasGroupBoardDisagreement, markPackChanged, accountHydrateTick]);

  useEffect(() => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) {
      myStatsReqRef.current += 1;
      setMyStats(null);
      setMyStatsLoading(false);
      setMyStatsError(null);
      return;
    }
    if (game.phase !== "results") return;
    void refreshMyStats();
  }, [isLegacyPack, auth?.isAuthenticated, authUserKey, game.phase, refreshMyStats]);

  const flushDailyAndForecastPending = useCallback(async () => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey) return;
    const flushRes = await flushPendingGuessSaves(authUserKey, {
      gameKind: "daily",
      getToken: auth.getToken,
    });
    const stillPending = flushRes.remaining.some((item) => item.day_pt === pack.id);
    setDailyAccountSyncPending(stillPending);
    if (flushRes.flushed.some((g) => g.day_pt === pack.id)) {
      markCarriedInDay(authUserKey, pack.id);
      syncedDailyKeyRef.current = `${authUserKey}:${pack.id}:${boardEntryIdRef.current ?? 0}`;
      for (const flushedGame of flushRes.flushed) {
        if (flushedGame.day_pt === pack.id) {
          await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, flushedGame);
        }
      }
      void refreshAccountStreak();
      void refreshMyStats();
    } else if (loadPendingDailyGroupLink(authUserKey, pack.id)) {
      const check = await fetchMyGuessGames(pack.id, {
        includeAnswers: false,
        getToken: auth.getToken,
      });
      await replayConfirmedGroupLinkAfterAccountWrite(authUserKey, check?.daily_game);
    }
    if (!isToday) return;
    const rfRes = await flushPendingReturnForecastSelection(pack.id, {
      isAuthenticated: true,
      getToken: auth.getToken,
    });
    setReturnForecastSyncPending(rfRes.pending);
  }, [isLegacyPack, isToday, auth, authUserKey, pack.id, refreshAccountStreak, refreshMyStats, replayConfirmedGroupLinkAfterAccountWrite]);

  useEffect(() => {
    if (isLegacyPack || !auth?.isAuthenticated || !authUserKey || typeof window === "undefined") return;
    const onOnline = () => {
      void flushDailyAndForecastPending();
    };
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("online", onOnline);
    };
  }, [isLegacyPack, auth?.isAuthenticated, authUserKey, flushDailyAndForecastPending]);

  useEffect(() => {
    if (!hydrated || isLegacyPack || !auth || auth.isLoading || !auth.isAuthenticated || !authUserKey) return;
    if (!accountHydrateDone || hydratedAuthUserKeyRef.current !== authUserKey || hydratedFromAccount || game.phase !== "results") return;
    if (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== authUserKey) return;
    const primary = game.here[0];
    if (!primary) return;
    if (
      packChangedRef.current ||
      restoreVersionMismatchRef.current ||
      saveStatus === "saving" ||
      (!pendingJoinBoard && saveStatus !== "saved" && saveStatus !== "error" && saveStatus !== "conflict")
    ) {
      return;
    }
    if (loadPendingGuessSaves(authUserKey).some((item) => item.game_kind === "daily" && item.day_pt === pack.id)) {
      return;
    }
    const syncKey = `${authUserKey}:${pack.id}:${boardEntryId ?? 0}`;
    if (syncedDailyKeyRef.current === syncKey) return;
    syncedDailyKeyRef.current = syncKey;
    const candidateSyncGroup = pendingJoinBoard ? (joinedGroups[0] ?? null) : groupCode;
    const confirmedSyncGroup =
      candidateSyncGroup &&
      (groupEntries[candidateSyncGroup]?.entryId || (!pendingJoinBoard && boardEntryId))
        ? candidateSyncGroup
        : null;
    const payload = buildDailySyncPayload(pack, primary, {
      editionCode: pack.code,
      packVersion: playedPackVersionRef.current,
      boardEntryId,
      groupCode: confirmedSyncGroup,
      source: "live",
    });
    void saveOrQueueGuessGame(authUserKey, payload, { getToken: auth.getToken }).then((res) => {
      if (res.saved) {
        const liveUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (resultOwnerUidRef.current === null && liveUid === authUserKey) {
          resultOwnerUidRef.current = authUserKey;
          setResultOwnerUid(authUserKey);
          if (
            confirmedSyncGroup &&
            groupEntriesRef.current[confirmedSyncGroup] &&
            !groupEntriesRef.current[confirmedSyncGroup].ownerUid
          ) {
            const ownedMeta: SavedGroupBoardEntry = {
              ...groupEntriesRef.current[confirmedSyncGroup],
              ownerUid: authUserKey,
            };
            const nextEntries = withSavedGroupBoardEntry(
              groupEntriesRef.current,
              confirmedSyncGroup,
              ownedMeta,
            );
            groupEntriesRef.current = nextEntries;
            setGroupEntries(nextEntries);
            rememberOwnedGroupReceipt(authUserKey, confirmedSyncGroup, ownedMeta);
          }
        }
        markCarriedInDay(authUserKey, pack.id);
        void replayConfirmedGroupLinkAfterAccountWrite(authUserKey, res.game);
        setDailyAccountSyncPending(false);
        void refreshAccountStreak();
        void refreshMyStats();
      } else {
        setDailyAccountSyncPending(true);
      }
    });
  }, [
    hydrated,
    isLegacyPack,
    auth,
    authUserKey,
    accountHydrateDone,
    refreshAccountStreak,
    refreshMyStats,
    hydratedFromAccount,
    game.phase,
    game.here,
    pendingJoinBoard,
    joinedGroups,
    groupEntries,
    saveStatus,
    pack,
    boardEntryId,
    groupCode,
  ]);

  const persistOddlyFunReminder = useCallback(async (enabled: boolean) => {
    if (!showDailyEmailReminder || reminderBusyRef.current) return;
    reminderBusyRef.current = true;
    setReminderError(null);
    setReminderStatus("saving");
    try {
      const token = (await latestAuthRef.current?.getToken?.()) ?? null;
      const resp = await updateEmailPreferences({ oddly_fun: enabled }, token);
      if (enabled) {
        if (resp?.email_preferences?.oddly_fun === true) {
          setReminderStatus("on");
        } else {
          setReminderStatus("off");
          setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
        }
      } else if (resp?.email_preferences?.oddly_fun === false) {
        setReminderStatus("off");
      } else {
        setReminderStatus("on");
        setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
      }
    } catch {
      setReminderStatus(enabled ? "off" : "on");
      setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.failedError);
    } finally {
      reminderBusyRef.current = false;
    }
  }, [showDailyEmailReminder]);

  const startReminderSignIn = useCallback(async (provider: "apple" | "google") => {
    const activeAuth = latestAuthRef.current;
    if (!showDailyEmailReminder || !activeAuth || reminderBusyRef.current || pendingRemindOptInRef.current) return;
    setReminderError(null);
    setReminderStatus("saving");
    pendingRemindOptInRef.current = true;
    try {
      await (provider === "apple" ? activeAuth.signInWithApple() : activeAuth.signInWithGoogle());
      await Promise.resolve();
      await Promise.resolve();
      if (pendingRemindOptInRef.current && !latestAuthRef.current?.isAuthenticated) {
        pendingRemindOptInRef.current = false;
        setReminderStatus("off");
        setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.cancelledError);
      }
    } catch {
      pendingRemindOptInRef.current = false;
      setReminderStatus("off");
      setReminderError(BACK_TOMORROW_CHECKLIST_COPY.reminder.cancelledError);
    }
  }, [showDailyEmailReminder]);

  useEffect(() => {
    if (!showDailyEmailReminder || isLegacyPack || game.phase !== "results") return;
    if (!auth?.isAuthenticated) {
      if (!pendingRemindOptInRef.current) {
        setReminderStatus("off");
      }
      return;
    }
    if (pendingRemindOptInRef.current) {
      pendingRemindOptInRef.current = false;
      void persistOddlyFunReminder(true);
      return;
    }
    let cancelled = false;
    fetchUserPreferences()
      .then((prefs) => {
        if (cancelled) return;
        setReminderStatus(prefs?.email_preferences?.oddly_fun === true ? "on" : "off");
      })
      .catch(() => {
        if (!cancelled) {
          setReminderStatus((prev) => (prev === "unknown" ? "off" : prev));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [showDailyEmailReminder, isLegacyPack, game.phase, auth?.isAuthenticated, persistOddlyFunReminder]);

  const activeRefusedBoardName = useMemo(() => {
    if (!groupCode || !refusedBoardName || refusedBoardName.groupCode !== groupCode) {
      return null;
    }
    const ownerMatches =
      refusedBoardName.ownerUid === undefined
        ? resultOwnerUid === currentAuthUidForPublic
        : refusedBoardName.ownerUid === currentAuthUidForPublic;
    if (!ownerMatches) return null;
    const refusedKey = refusedBoardName.name.trim().toLowerCase();
    const refusedEntryId =
      groupEntries[groupCode]?.playerEntryIds?.[refusedKey] ?? savedEntryIds[refusedKey];
    const stillUnconfirmed = game.here.some(
      (p) => p.name.trim().toLowerCase() === refusedKey && !refusedEntryId,
    );
    return stillUnconfirmed ? refusedBoardName : null;
  }, [groupCode, refusedBoardName, resultOwnerUid, currentAuthUidForPublic, groupEntries, savedEntryIds, game.here]);

  // Wait for any initial group board read to settle before picking a default
  // `Player NNNN` nickname, so we avoid collisions with names already on that board.
  useEffect(() => {
    if (isLegacyPack || hydratedFromAccount || game.phase !== "results") return;
    if (packChanged || packChangedRef.current || saveStatusRef.current === "pack_changed") return;
    if (suppressAutoSubmitAfterExit || suppressAutoSubmitAfterExitRef.current) return;
    if (auth?.isLoading || latestAuthRef.current?.isLoading) return;
    if (initialGroupCode && boardLoading) return;
    if (groupCode && joinedGroups.includes(groupCode)) {
      return;
    }
    let code = groupCode;
    const completedPlayers = game.here.filter(
      (p) => p.guesses.length === pack.cards.length && p.guesses.every((g) => typeof g === "number"),
    );
    const firstPlayer = completedPlayers[0];
    if (groupCode && activeRefusedBoardName && activeRefusedBoardName.groupCode === groupCode) {
      const key = `${groupCode}:${game.here.map((p) => p.name).join(",")}`;
      autoSubmittedRef.current = key;
      if (saveStatusRef.current !== "conflict") {
        setSaveStatus("conflict");
        setConflictOldName(activeRefusedBoardName.name);
        setSaveError(activeRefusedBoardName.error || "Pick another name to put this score on the board.");
      }
      return;
    }
    if (firstPlayer) {
      const recoveryAuth = latestAuthRef.current;
      const recoveryOwnerUid = recoveryAuth?.isAuthenticated
        ? (recoveryAuth.user?.uid || "signed-in")
        : null;
      const firstAnswers = firstPlayer.guesses.map((g) => (typeof g === "number" ? g : 0));
      const firstRoundedTimes = pack.steps.map((_, s) =>
        Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(firstPlayer.times[s] ?? 0))),
      );
      const savedSub = loadSavedDailySubmission(
        pack.id,
        buildDailySubmissionFingerprint(firstAnswers, firstRoundedTimes, playedPackVersionRef.current),
        recoveryOwnerUid,
      );
      const existingMetaForCode = code ? groupEntries[code] : undefined;
      const firstPlayerIsUnnamed = firstPlayer.name.trim().toLowerCase() === "you";
      const savedSubMatchesFirst =
        savedSub?.groupCode &&
        (!code || savedSub.groupCode === code) &&
        (firstPlayerIsUnnamed ||
          Boolean(savedSub.nickname && savedSub.nickname.trim().toLowerCase() === firstPlayer.name.trim().toLowerCase()));
      if (savedSubMatchesFirst && savedSub?.groupCode) {
        code = savedSub.groupCode;
        const currentMeta = groupEntriesRef.current[code];
        const nextPlayerEntryIds: Record<string, number> = {
          ...(currentMeta?.playerEntryIds ?? {}),
        };
        const discoveredIds: number[] = [];
        const recoveredKeys: string[] = [];
        const usedConfirmedIds = new Set<number>();
        let primaryEntryId = currentMeta?.entryId ?? savedSub.entryId ?? null;
        let primaryNickname = currentMeta?.nickname ?? savedSub.nickname ?? null;
        let hasUnconfirmedPlayer = false;

        for (let idx = 0; idx < completedPlayers.length; idx += 1) {
          const p = completedPlayers[idx];
          const pKey = p.name.trim().toLowerCase();
          const pIsUnnamed = pKey === "you";
          const pAns = p.guesses.map((g) => (typeof g === "number" ? g : 0));
          const pTimes = pack.steps.map((_, s) =>
            Math.max(0, Math.min(pack.perRound * MAX_CARD_SECONDS, Math.round(p.times[s] ?? 0))),
          );
          const pSub =
            idx === 0
              ? savedSub
              : loadSavedDailySubmission(
                  pack.id,
                  buildDailySubmissionFingerprint(pAns, pTimes, playedPackVersionRef.current),
                  recoveryOwnerUid,
                );
          const pSubMatchesPlayer =
            pSub?.groupCode === code &&
            (idx === 0 && pIsUnnamed
              ? true
              : Boolean(pSub.nickname && pSub.nickname.trim().toLowerCase() === pKey));
          const confirmedId =
            p.entryId ??
            (pIsUnnamed && idx === 0 ? primaryEntryId : currentMeta?.playerEntryIds?.[pKey]) ??
            (pSubMatchesPlayer ? pSub.entryId : null);
          if (
            typeof confirmedId === "number" &&
            Number.isInteger(confirmedId) &&
            confirmedId > 0 &&
            !usedConfirmedIds.has(confirmedId)
          ) {
            usedConfirmedIds.add(confirmedId);
            nextPlayerEntryIds[pIsUnnamed && idx === 0 ? "you" : pKey] = confirmedId;
            if (pIsUnnamed && idx === 0 && savedSub.nickname) {
              nextPlayerEntryIds[savedSub.nickname.trim().toLowerCase()] = confirmedId;
            }
            discoveredIds.push(confirmedId);
            recoveredKeys.push(`${code}:${pIsUnnamed && idx === 0 ? "you" : pKey}`);
            if (idx === 0) {
              primaryEntryId = confirmedId;
              if (!primaryNickname && pSub?.nickname) primaryNickname = pSub.nickname;
            }
          } else {
            hasUnconfirmedPlayer = true;
          }
        }

        const alreadyRecorded =
          Boolean(existingMetaForCode) &&
          recoveredKeys.every((k) => savedKeysRef.current.has(k));
        if (!alreadyRecorded || !hasUnconfirmedPlayer) {
          const recoveredMeta: SavedGroupBoardEntry = {
            entryId: primaryEntryId,
            entryKey: currentMeta?.entryKey ?? null,
            nickname: primaryNickname,
            answers: currentMeta?.answers ?? firstAnswers,
            ...(Object.keys(nextPlayerEntryIds).length > 0 ? { playerEntryIds: nextPlayerEntryIds } : {}),
            ...(recoveryOwnerUid ? { ownerUid: recoveryOwnerUid } : {}),
          };
          const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, code, recoveredMeta);
          groupEntriesRef.current = nextGroupEntries;
          setGroupEntries(nextGroupEntries);
          if (primaryNickname) {
            setBoardNickname(primaryNickname);
            boardNicknameRef.current = primaryNickname;
          }
          if (primaryEntryId) {
            setBoardEntryId(primaryEntryId);
            boardEntryIdRef.current = primaryEntryId;
          }
          if (discoveredIds.length > 0) {
            rememberOwnEntryIds(discoveredIds);
          }
          for (const rk of recoveredKeys) {
            savedKeysRef.current.add(rk);
          }
          boardRecoveryGenRef.current += 1;
          setGroupCode(code);
          groupCodeRef.current = code;
          if (!hasUnconfirmedPlayer) {
            const nextJoined = joinedGroupsRef.current.includes(code)
              ? joinedGroupsRef.current
              : [...joinedGroupsRef.current, code];
            joinedGroupsRef.current = nextJoined;
            setJoinedGroups(nextJoined);
            setSaveError(null);
            setSaveStatus("saved");
            saveStatusRef.current = "saved";
            pendingJoinBoardRef.current = false;
            setPendingJoinBoard(false);
          }
          saveGame({
            packId: pack.id,
            ...(playedPackVersionRef.current ? { packVersion: playedPackVersionRef.current } : {}),
            groupCode: code,
            joinedGroups: joinedGroupsRef.current,
            groupEntries: nextGroupEntries,
            ...(Object.keys(ownerGroupEntriesRef.current).length > 0 ? { groupEntriesByOwner: ownerGroupEntriesRef.current } : {}),
            ...(resultOwnerUidRef.current ? { resultOwnerUid: resultOwnerUidRef.current } : {}),
            boardNickname: boardNicknameRef.current,
            boardEntryId: boardEntryIdRef.current,
            boardEntryKey: boardEntryKeyRef.current,
            linkSenderName,
            linkSenderEntryId,
            ...gameRef.current,
          });
          replaceGroupShareAddress(code, pack.id, !isToday);
          if (!initialGroupCode || storedEntries.length === 0) {
            void loadBoard(code);
          }
        }
        return;
      }
      if (!code && savedSub) {
        return;
      }
      if (groupCode && Boolean(existingMetaForCode)) {
        return;
      }
    }
    if (pendingJoinBoard) return;
    if (!code) {
      code = generateGroupCode();
      setGroupCode(code);
      replaceGroupShareAddress(code, pack.id, !isToday);
    }
    const refusedForGroup =
      refusedBoardName &&
      refusedBoardName.groupCode === code &&
      game.here.some(
        (p) =>
          p.name.trim().toLowerCase() === refusedBoardName.name.trim().toLowerCase() &&
          !savedEntryIds[p.name.trim().toLowerCase()],
      )
        ? refusedBoardName
        : null;
    if (refusedForGroup) {
      const key = `${code}:${game.here.map((p) => p.name).join(",")}`;
      autoSubmittedRef.current = key;
      setSaveStatus("conflict");
      setConflictOldName(refusedForGroup.name);
      setSaveError(refusedForGroup.error || "Pick another name to put this score on the board.");
      return;
    }
    const key = `${code}:${game.here.map((p) => p.name).join(",")}`;
    if (autoSubmittedRef.current === key) return;
    autoSubmittedRef.current = key;
    void submitFinishedPlayers(code, game.here);
  }, [
    isLegacyPack,
    isToday,
    auth?.isLoading,
    hydratedFromAccount,
    packChanged,
    game.phase,
    game.here,
    groupCode,
    suppressAutoSubmitAfterExit,
    joinedGroups,
    groupEntries,
    refusedBoardName,
    savedEntryIds,
    pendingJoinBoard,
    initialGroupCode,
    boardLoading,
    storedEntries.length,
    pack.id,
    submitFinishedPlayers,
  ]);

  const commitUnnamedPlayerName = useCallback(
    async (
      rawName: string,
      options?: { optimisticLocal?: boolean; onError?: (message: string) => void },
    ): Promise<boolean> => {
      if (packChangedRef.current || restoreVersionMismatchRef.current) return false;
      const nextName = cleanDraftName(rawName);
      if (!nextName || nextName.toLowerCase() === "you" || (!isLegacyPack && !isAllowedNicknameChars(rawName))) {
        if (!isLegacyPack && rawName.trim().length > 0 && !isAllowedNicknameChars(rawName)) {
          options?.onError?.("Letters, numbers, spaces, periods, apostrophes, and hyphens only.");
        }
        return false;
      }
      const targetGroup = groupCode;
      const targetEntryId = boardEntryId;
      const targetEntryKey = boardEntryKey;
      const applyLocalName = (finalNick: string, entryIdOverride: number | null) => {
        saveLastPlayerName(finalNick);
        markSendNameAskAnswered();
        setSendNameAsked(true);
        setGame((g) => ({
          ...g,
          here: g.here.map((p, i) =>
            i === 0 ? { ...p, name: finalNick, ...(entryIdOverride ? { entryId: entryIdOverride } : {}) } : p,
          ),
        }));
      };
      if (isLegacyPack || !targetGroup || !targetEntryId || !targetEntryKey) {
        applyLocalName(nextName, null);
        return true;
      }
      if (renameBusy || packChangedRef.current || restoreVersionMismatchRef.current) return false;
      const startSubmitGen = submitGenRef.current;
      const startOwnerUid = latestAuthRef.current?.isAuthenticated
        ? (latestAuthRef.current.user?.uid || "signed-in")
        : null;
      const reqGen = ++renameReqGenRef.current;
      inFlightRenameOwnerRef.current = startOwnerUid;
      if (options?.optimisticLocal) {
        applyLocalName(nextName, targetEntryId);
      }
      setRenameBusy(true);
      try {
        const resp = await renameGroupEntry(targetGroup, targetEntryId, {
          entry_key: targetEntryKey,
          nickname: nextName,
        });
        const completionOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (
          reqGen !== renameReqGenRef.current ||
          startSubmitGen !== submitGenRef.current ||
          completionOwnerUid !== startOwnerUid ||
          (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid) ||
          packChangedRef.current ||
          restoreVersionMismatchRef.current
        ) {
          return false;
        }
        const respVersion = normalizePackVersion(resp.pack_version);
        if (packVersionsConflict(playedPackVersionRef.current, respVersion)) {
          markPackChanged({ hideScores: true });
          return false;
        }
        const matchedRow = resp.entries.find((e) => e.entry_id === targetEntryId);
        const primaryLocal = gameRef.current.here[0];
        if (
          Boolean(playedPackVersionRef.current || respVersion) &&
          matchedRow &&
          primaryLocal &&
          primaryLocal.guesses.length === pack.cards.length &&
          primaryLocal.guesses.every((g) => typeof g === "number") &&
          boardEntryDisagrees(
            pack,
            matchedRow,
            primaryLocal.guesses.map((g) => (typeof g === "number" ? g : 0)),
            totalPoints(pack, primaryLocal),
            pack.steps.map((_, s) => stepScore(pack, primaryLocal, s).points),
          )
        ) {
          markPackChanged({ hideScores: true });
          return false;
        }
        const updatedNick = matchedRow?.nickname ?? nextName;
        savedKeysRef.current.delete(`${targetGroup}:you`);
        savedKeysRef.current.add(`${targetGroup}:${updatedNick.toLowerCase()}`);
        autoSubmittedRef.current = `${targetGroup}:${updatedNick}`;
        applyStoredBoardResponse(resp.entries, resp.pack_version);
        const nextGroupEntries = withSavedGroupBoardEntry(groupEntriesRef.current, targetGroup, {
          entryId: targetEntryId,
          entryKey: null,
          nickname: updatedNick,
          ...(startOwnerUid ? { ownerUid: startOwnerUid } : {}),
        });
        groupEntriesRef.current = nextGroupEntries;
        setGroupEntries(nextGroupEntries);
        setBoardNickname(null);
        boardNicknameRef.current = null;
        setBoardEntryId(null);
        boardEntryIdRef.current = null;
        setBoardEntryKey(null);
        boardEntryKeyRef.current = null;
        setBoardNameDraft("");
        setSavedEntryIds((prev) => ({ ...prev, [updatedNick.trim().toLowerCase()]: targetEntryId }));
        applyLocalName(updatedNick, targetEntryId);
        setPublicRefreshTick((t) => t + 1);
        return true;
      } catch (err) {
        const completionOwnerUid = latestAuthRef.current?.isAuthenticated
          ? (latestAuthRef.current.user?.uid || "signed-in")
          : null;
        if (
          reqGen !== renameReqGenRef.current ||
          startSubmitGen !== submitGenRef.current ||
          completionOwnerUid !== startOwnerUid ||
          (resultOwnerUidRef.current !== null && resultOwnerUidRef.current !== startOwnerUid)
        ) {
          return false;
        }
        if (isDailyPackChangedError(err)) {
          markPackChanged();
          return false;
        }
        options?.onError?.(readerSafeBoardError(err, "Could not update your name right now."));
        return false;
      } finally {
        if (reqGen === renameReqGenRef.current && startSubmitGen === submitGenRef.current) {
          inFlightRenameOwnerRef.current = null;
          setRenameBusy(false);
        }
      }
    },
    [boardEntryId, boardEntryKey, cleanDraftName, groupCode, isLegacyPack, pack, applyStoredBoardResponse, markPackChanged, renameBusy],
  );

  const renameUnnamedBoardEntry = useCallback(async () => {
    setRenameError(null);
    await commitUnnamedPlayerName(boardNameDraft, {
      onError: (message) => setRenameError(message),
    });
  }, [boardNameDraft, commitUnnamedPlayerName]);

  const renameConflictAndSave = useCallback(() => {
    const nextName = cleanDraftName(conflictName);
    if (!nextName || !conflictOldName || !groupCode || (!isLegacyPack && !isAllowedNicknameChars(conflictName))) return;
    if (saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
    const taken = new Set(
      [...storedEntries.map((p) => p.name), ...game.link.map((p) => p.name), COIN_NAME, TOGETHER_NAME].map((n) =>
        n.toLowerCase(),
      ),
    );
    const safeName = taken.has(nextName.toLowerCase()) ? uniqueName(nextName, taken) : nextName;
    setPendingJoinBoard(false);
    setSaveError(null);
    void submitFinishedPlayers(groupCode, game.here, {
      oldName: conflictOldName,
      newName: safeName,
    });
  }, [
    cleanDraftName,
    conflictName,
    conflictOldName,
    groupCode,
    isLegacyPack,
    storedEntries,
    game.here,
    game.link,
    submitFinishedPlayers,
  ]);

  const retrySave = useCallback(() => {
    if (!groupCode || saveInFlightRef.current || saveStatusRef.current === "pack_changed") return;
    if (isResultOwnerMismatchForCurrentAuth()) return;
    if (activeRefusedBoardName) {
      // #15642: a refused name is still waiting for the player's own replacement, so ask for
      // it (as reopening the page does) and send nothing. A plain retry would save the score
      // under an automatic "Player NNNN" name. The message on screen stays as it is: the save
      // that just failed was not refused for its name.
      setConflictOldName(activeRefusedBoardName.name);
      setSaveError(
        (shown) => shown || activeRefusedBoardName.error || "Pick another name to put this score on the board.",
      );
      setSaveStatus("conflict");
      return;
    }
    localInteractionGenRef.current += 1;
    autoSubmittedRef.current = null;
    setSaveStatus("idle");
    setSaveError(null);
    void submitFinishedPlayers(groupCode, game.here);
  }, [groupCode, game.here, submitFinishedPlayers, isResultOwnerMismatchForCurrentAuth, activeRefusedBoardName]);

  const voteFun = useCallback((which: number) => {
    setGame((g) => ({ ...g, here: g.here.map((p, i) => (i === 0 ? { ...p, fun: p.fun === which ? 0 : which } : p)) }));
  }, []);

  const shareablePeople = people.filter(
    (p) => p.from === "house" || p.name.trim().toLowerCase() !== "you",
  );
  const hashPart = shareablePeople.some((p) => p.from !== "house" && p.guesses.some((g) => g !== null))
    ? `#${encodeGroup(pack, shareablePeople)}`
    : "";
  const shareCarriesOwnAnswers =
    game.here.some(
      (p) => p.name.trim().toLowerCase() !== "you" && p.guesses.some((g) => g !== null),
    ) ||
    (!isLegacyPack &&
      game.phase === "results" &&
      groupCode !== null &&
      groupCode.length > 0 &&
      !pendingJoinBoard &&
      saveStatus !== "saving" &&
      saveStatus !== "conflict" &&
      saveStatus !== "error" &&
      (joinedGroups.includes(groupCode) ||
        saveStatus === "saved" ||
        myEntryIds.size > 0 ||
        Boolean(boardEntryId)));
  const finishedNamedPlayer =
    game.phase === "results"
      ? game.here.find((p) => {
          const cleaned = cleanDraftName(p.name);
          return cleaned.length > 0 && cleaned.toLowerCase() !== "you";
        }) ?? null
      : null;
  const shareSenderName = finishedNamedPlayer
    ? cleanDraftName(finishedNamedPlayer.name)
    : !isLegacyPack && game.phase === "results" && isUnnamedSolo && boardNickname
      ? boardNickname
      : undefined;
  const shareSenderScorePlayer = finishedNamedPlayer ?? (shareSenderName ? game.here[0] : null);
  const shareSenderEntryId = pendingJoinBoard
    ? null
    : finishedNamedPlayer
      ? (finishedNamedPlayer.entryId ??
        savedEntryIds[cleanDraftName(finishedNamedPlayer.name).toLowerCase()] ??
        null)
      : !isLegacyPack && game.phase === "results" && isUnnamedSolo
        ? boardEntryId
        : null;
  const buildChallengeShareUrl = (senderNameOverride?: string) => {
    if (typeof window === "undefined") return "";
    const overrideClean = senderNameOverride ? cleanDraftName(senderNameOverride) : "";
    const hasOverride = overrideClean.length > 0 && overrideClean.toLowerCase() !== "you";
    const effectivePeople = hasOverride
      ? people.map((p) => (p.from === "here" && p.name.trim().toLowerCase() === "you" ? { ...p, name: overrideClean } : p))
      : shareablePeople;
    const effectiveHashPart = effectivePeople.some((p) => p.from !== "house" && p.guesses.some((g) => g !== null))
      ? `#${encodeGroup(pack, effectivePeople)}`
      : "";
    return buildOutgoingShareUrl({
      path: "/guess",
      surface: "game",
      contentType: "game",
      itemId: pack.id,
      params: {
        c: "invite",
        group: !isLegacyPack && groupCode ? groupCode : undefined,
        day: !isLegacyPack ? pack.id : undefined,
        n: hasOverride ? overrideClean : shareSenderName,
        e:
          !isLegacyPack && groupCode && typeof shareSenderEntryId === "number" && shareSenderEntryId > 0
            ? String(shareSenderEntryId)
            : undefined,
        s: shareSenderScorePlayer ? String(totalPoints(pack, shareSenderScorePlayer)) : undefined,
      },
      hash:
        !isLegacyPack && groupCode && game.phase === "results"
          ? undefined
          : effectiveHashPart || (isLegacyPack ? `#g=${pack.code}` : undefined),
    });
  };
  const url = buildChallengeShareUrl();

  const boardAdminModeration = useMemo<BoardAdminModerationProps | undefined>(
    () =>
      adminToken
        ? {
            confirmTarget: pendingHide,
            busy: hideBusy,
            error: moderationError,
            onRequestHide: (target) => {
              setModerationError(null);
              setPendingHide(target);
            },
            onConfirmHide: () => void handleConfirmHide(),
            onCancelHide: () => {
              setPendingHide(null);
              setModerationError(null);
            },
          }
        : undefined,
    [adminToken, pendingHide, hideBusy, moderationError, handleConfirmHide],
  );

  const boardReport = useMemo<BoardReportProps | undefined>(
    () =>
      !isLegacyPack
        ? {
            reportedEntryIds: reportedEntryIdSet,
            confirmTarget: pendingReport,
            confirmedBoard: reportConfirmedBoard,
            busy: reportBusy,
            error: reportError,
            onRequestReport: (target) => {
              setReportError(null);
              setReportConfirmedBoard(null);
              setPendingReport(target);
            },
            onConfirmReport: () => void handleConfirmReport(),
            onCancelReport: () => {
              setPendingReport(null);
              setReportError(null);
            },
          }
        : undefined,
    [
      isLegacyPack,
      reportedEntryIdSet,
      pendingReport,
      reportConfirmedBoard,
      reportBusy,
      reportError,
      handleConfirmReport,
    ],
  );

  const boardBlock = useMemo<BoardBlockProps | undefined>(
    () =>
      !isLegacyPack
        ? {
            blockedNames,
            blockedKeySet: blockedNameKeySet,
            onBlockName: handleBlockName,
            onUnblockName: handleUnblockName,
          }
        : undefined,
    [isLegacyPack, blockedNames, blockedNameKeySet, handleBlockName, handleUnblockName],
  );

  // ---- screens -------------------------------------------------------------

  if (autoStartFromDoor && !hydrated) {
    return null;
  }

  if (game.phase === "home") {
    const earlier = visiblePeople.filter((p) => p.from !== "here").map((p) => p.name);
    return (
      <div className="px-1 pb-4 lg:px-6">
        <div
          className="mx-auto flex max-w-md flex-col gap-4 lg:block lg:max-w-[1080px] lg:space-y-6"
          data-testid="guess-home-container"
        >
          <div>
            <FirstScreenHero
              examples={examples}
              taglineTestId="home-tagline"
              notBettingTestId="home-not-betting"
            />
            <p className="mt-1.5 text-center text-sm text-text-secondary">
              {total} cards in {pack.steps.length} steps.
            </p>
          </div>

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

          <EditionNotices
            earlierDayNotice={earlierDayNotice}
            expiredDayNotice={expiredDayNotice}
          />

          {boardLoading && !boardError && (
            <p className={`${PANEL} text-sm text-text-secondary`} data-testid="board-loading">
              Loading this group&apos;s board…
            </p>
          )}

          {isLegacyPack && pack.id !== LATEST_PACK.id && (
            <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="set-note">
              You are playing the set this link was made on, so you can compare with everyone in it.{" "}
              <a href="/guess?from=start" className="font-black text-accent-brand underline">
                Play today&apos;s cards
              </a>
            </p>
          )}
          {linkNote === "other-edition" && (
            <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="link-note">
              That link is from an earlier set of cards. This is the current set, so you start a new group.
            </p>
          )}
          {linkNote === "unreadable" && (
            <p className={`${PANEL} text-sm font-semibold text-text-primary`} data-testid="link-note">
              That link did not come through whole, so nobody else&apos;s guesses are loaded. Ask for it again, or play and send your own.
            </p>
          )}

          {earlier.length > 0 && (
            <div className={PANEL} data-testid="earlier-players">
              <div className="text-sm font-black text-text-primary">
                {joinNames(earlier)} {earlier.length === 1 ? "has" : "have"} already played.
              </div>
              <p className="mt-1 text-sm text-text-secondary">You see their guess on each card after you lock in yours.</p>
            </div>
          )}

          {!isLegacyPack && effectiveReturnStage === "first_return" && returnSettlementLine && (
            <div className={PANEL} data-testid="return-settlement">
              <div className="text-sm font-black text-text-primary">{returnSettlementLine}</div>
            </div>
          )}

          <div className="contents lg:grid lg:grid-cols-12 lg:items-start lg:gap-6">
            <div className="contents lg:block lg:space-y-4 lg:col-span-7">
              {!isLegacyPack && packChanged && (
                <section className={PANEL} data-testid="save-error" role="alert">
                  <div className="text-sm font-black text-text-primary">This daily game changed.</div>
                  <p className="mt-1 text-sm text-text-secondary">{saveError || DAILY_PACK_CHANGED_COPY}</p>
                  <button
                    type="button"
                    onClick={restartAfterPackChange}
                    data-testid="save-pack-changed-restart"
                    className={`${PRIMARY} mt-3`}
                  >
                    Start fresh
                  </button>
                </section>
              )}

              {!packChanged && saved && (
                <div className="contents lg:block lg:space-y-4" data-testid="saved-game">
                  <div className={FIRST_SCREEN_STICKY_CTA_CLASS} data-testid="carry-on-sticky">
                    <p className="mb-1.5 text-center text-sm font-bold text-text-primary" data-testid="saved-game-notice">
                      {saved.here.length === 1 && saved.here[0].name.trim().toLowerCase() === "you"
                        ? isDesktop
                          ? "Your game is waiting in this browser."
                          : "Your game is waiting on this phone."
                        : isDesktop
                          ? `A game for ${joinNames(saved.here.map((p) => p.name))} is waiting in this browser.`
                          : `A game for ${joinNames(saved.here.map((p) => p.name))} is waiting on this phone.`}
                    </p>
                    <button type="button" className={PRIMARY} onClick={carryOn} data-testid="carry-on">
                      Carry on
                    </button>
                  </div>
                  <div className={PANEL} data-testid="start-over-panel">
                    <button type="button" className={`${QUIET} w-full`} onClick={startOver} data-testid="start-over">
                      Start over
                    </button>
                  </div>
                </div>
              )}

              {!packChanged && !saved && (
                <>
                  <div className={FIRST_SCREEN_STICKY_CTA_CLASS} data-testid="start-button-sticky">
                    <button
                      type="button"
                      className={PRIMARY}
                      onClick={start}
                      disabled={!isLegacyPack && nameDraft.trim().length > 0 && !isAllowedNicknameChars(nameDraft)}
                      data-testid="start-button"
                    >
                      Start
                    </button>
                  </div>
                  <div className={PANEL} data-testid="start-panel">
                    <div>
                      <label htmlFor="guess-name" className="block text-sm font-bold text-text-secondary">
                        {!isLegacyPack && groupCode
                          ? "Your name on this group's board (optional)"
                          : "Your name on the board (optional)"}
                      </label>
                    {names.length > 0 && (
                      <ul className="mt-2 flex flex-wrap gap-2">
                        {names.map((n) => (
                          <li key={n} className="flex items-center gap-1 rounded-full bg-surface-elevated py-1 pl-3 pr-1 text-sm font-bold text-text-primary">
                            {n}
                            <button
                              type="button"
                              aria-label={`Remove ${n}`}
                              onClick={() => setNames((all) => all.filter((x) => x !== n))}
                              className="flex h-7 w-7 items-center justify-center rounded-full text-text-secondary"
                            >
                              ✕
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <input
                        id="guess-name"
                        data-testid="name-input"
                        value={nameDraft}
                        onChange={(e) => setNameDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") addName();
                        }}
                        maxLength={12}
                        autoComplete="given-name"
                        placeholder={names.length === 0 ? "Your first name" : "Add a second player (optional)"}
                        className="min-h-[48px] min-w-[132px] flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-base font-bold text-text-primary placeholder:text-sm placeholder:text-text-secondary"
                      />
                      {firstNameSuggestion && (
                        <button
                          type="button"
                          onClick={acceptFirstNameSuggestion}
                          data-testid="name-suggestion-chip"
                          aria-label={`Use ${firstNameSuggestion}`}
                          className="min-h-[44px] shrink-0 rounded-full border-2 border-surface-border bg-surface-elevated px-3.5 text-sm font-bold text-text-primary active:scale-95"
                        >
                          Use {firstNameSuggestion}
                        </button>
                      )}
                      <button type="button" className={QUIET} onClick={addName} disabled={!cleanDraftName(nameDraft) || (!isLegacyPack && !isAllowedNicknameChars(nameDraft)) || names.length >= MAX_HERE} data-testid="add-name-button">
                        Add
                      </button>
                    </div>
                    <p className="mt-2 text-sm text-text-primary" data-testid="name-board-notice">
                      {isLegacyPack
                        ? isDesktop
                          ? "One name to play alone. Add more to take turns."
                          : "One name to play alone. Add more to pass one phone around."
                        : `${groupCode ? "Finishing adds your score to this group's board. " : ""}${
                            boardVisibilityNotice ? `${boardVisibilityNotice} Up to 12 characters.` : "A nickname is fine."
                          } Add more names to ${isDesktop ? "take turns." : "pass one phone around."}`}
                    </p>
                    {!isLegacyPack && nameDraft.trim().length > 0 && !isAllowedNicknameChars(nameDraft) && (
                      <p className="mt-1 text-xs font-semibold text-accent-danger" data-testid="name-char-hint">
                        Letters, numbers, spaces, periods, apostrophes, and hyphens only.
                      </p>
                    )}
                  </div>
                </div>
                </>
              )}
            </div>

            <div className="space-y-4 lg:col-span-5">
              <SendTodaysGame
                message={shareMessage([], 0, url)}
                shareUrl={url}
                dayPossessive={dayPossessive}
                shareText={isToday ? "Think you can beat Pure Luck today?" : `Think you can beat Pure Luck on ${dayPossessive} game?`}
                canShare={canShare}
                carriesOwnAnswers={shareCarriesOwnAnswers}
                testId="home-send-game"
                onShared={(method) => {
                  recordFunnelStep("G", "invite_sent", { flushImmediately: true });
                  trackGuessLinkShare({
                    guess_day: pack.id,
                    share_method: method,
                    share_surface: "home",
                    has_group: Boolean(groupCode),
                    is_legacy_pack: isLegacyPack,
                  });
                }}
              />

              {!isLegacyPack && (
                <div className="space-y-3" data-testid="start-board-section">
                  <button
                    type="button"
                    className={`${QUIET} w-full`}
                    aria-expanded={showStartBoard}
                    onClick={() => {
                      const opening = !showStartBoard;
                      if (opening) {
                        setPublicPage(1);
                        trackGuessBoardOpen({
                          guess_day: pack.id,
                          board_surface: "start",
                          board_trigger: "toggle",
                          has_group: Boolean(groupCode),
                          is_legacy_pack: isLegacyPack,
                        });
                      }
                      setShowStartBoard(opening);
                    }}
                    data-testid="start-board-toggle"
                  >
                    {showStartBoard ? `Hide ${dayPossessive} board` : `See ${dayPossessive} board`}
                  </button>
                  {showStartBoard && (
                    <>
                      <PublicBoardPanel
                        pack={pack}
                        isToday={isToday}
                        board={publicBoard}
                        loading={publicBoardLoading}
                        error={publicBoardError}
                        myEntryIds={EMPTY_ENTRY_IDS}
                        primaryEntryId={null}
                        herePlayerCount={0}
                        onPageChange={(nextPage) => setPublicPage(nextPage)}
                        onRetry={() => setPublicRefreshTick((t) => t + 1)}
                        adminModeration={boardAdminModeration}
                        boardReport={boardReport}
                        boardBlock={boardBlock}
                      />
                      {adminToken && (
                        <AdminHiddenPanel
                          isToday={isToday}
                          dayLabel={dayLabel}
                          entries={hiddenEntries}
                          busyId={unhideBusyId}
                          error={moderationError}
                          onUnhide={(entryId) => void handleUnhideEntry(entryId)}
                        />
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          </div>

          <ol className="space-y-1.5 lg:grid lg:grid-cols-3 lg:gap-4 lg:space-y-0" data-testid="steps">
            {pack.steps.map((info, i) => (
              <li key={info.name} className="flex items-start gap-3 rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 lg:p-4">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-text-primary text-sm font-black text-white">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-black text-text-primary">{info.name}</span>
                  <span className="block text-sm text-text-secondary">{info.how}</span>
                </span>
              </li>
            ))}
          </ol>

          <ul className="space-y-2 text-sm text-text-primary lg:grid lg:grid-cols-3 lg:gap-4 lg:space-y-0" data-testid="home-notes">
            <li className="flex gap-2 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
              <span aria-hidden="true">🎯</span>
              <span>
                A right tap is worth {TWO_WAY_POINTS} when there are two to choose from and {FOUR_WAY_POINTS} when there are four. A slider is worth{" "}
                {FULL_POINTS} for dead on, and less the further off you are.
              </span>
            </li>
            <li className="flex items-start gap-2.5 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
              <PureLuckFace pose="idle" size={40} />
              <span>Pure Luck plays too. It picks at random on every card. Beat it.</span>
            </li>
            <li className="flex gap-2 lg:rounded-2xl lg:border-2 lg:border-surface-border lg:bg-surface-card lg:p-4">
              <span aria-hidden="true">🔗</span>
              <span>
                {names.length > 0
                  ? "After any step you can send a link. Whoever opens it plays the same cards against you."
                  : isLegacyPack
                    ? "Add your name above, then send a link so whoever opens it plays the same cards against you."
                    : "After you finish you can send a link. Whoever opens it plays the same cards against you."}
              </span>
            </li>
          </ul>
          <p className="pb-6 text-center text-sm text-text-secondary">Numbers as of {pack.asOf}.</p>
        </div>
      </div>
    );
  }

  const tint = tintFor(card.topic);
  const inStep = (game.index % pack.perRound) + 1;
  // The play screen has to fit a phone with the answer in view above the Lock in
  // button, so the head is kept short: tags, the place in the step, the sentence.
  const cardHead = (answered: boolean) => (
    <div>
      {!answered && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5" data-testid="card-head-row">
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
        className={`font-black leading-tight text-text-primary ${answered ? "text-lg" : card.prompt.length > 36 ? "text-xl" : "text-2xl"}`}
        data-testid="prompt"
      >
        {card.prompt}
      </h2>
      {card.sub && !answered && <p className="mt-1 text-sm font-semibold text-text-secondary">{card.sub}</p>}
      {card.context && (
        <p className="mt-1.5 text-sm leading-snug text-text-secondary" data-testid="context">
          {card.context}
        </p>
      )}
      {!answered &&
        game.here.length <= 1 &&
        (() => {
          const readout = estimatePreAnswerReadout({ kind: card.kind, topic: card.topic }, skillProfile);
          return readout ? (
            <p className="mt-1.5 text-xs font-semibold text-text-secondary" data-testid="personal-hit-chance">
              {readout.line}
            </p>
          ) : null;
        })()}
    </div>
  );

  if (game.phase === "play") {
    if (game.index === 0 && betCheckStage === "ask") {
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
          {game.index === 0 && (betCheckAnswer !== null || coinOn) && (
            <div
              className="rounded-2xl border-2 border-surface-border bg-surface-card px-4 py-3 space-y-1"
              data-testid="card1-intro-box"
            >
              {betCheckAnswer !== null && (
                <p
                  className="text-base font-bold text-text-primary"
                  data-testid="bet-check-reply"
                >
                  {formatBetCheckReply(betCheckAnswer, betCheckYesPct)}
                </p>
              )}
              {coinOn && (
                <p
                  className="flex items-center gap-2 text-sm font-normal text-text-primary"
                  data-testid="pure-luck-intro"
                >
                  <PureLuckFace pose="idle" size={40} />
                  <span>You&apos;re up against Pure Luck, which picks at random. Beat it.</span>
                </p>
              )}
            </div>
          )}
          <section className={`${PANEL} mt-2 space-y-3`} data-testid="card" data-kind={card.kind} data-flavor={card.flavor}>
            {game.index === 0 && game.here.length >= 2 && (
              <p className="rounded-2xl bg-surface-elevated px-3 py-2 text-sm font-bold text-text-primary" data-testid="pass-phone-notice">
                {isDesktop
                  ? `Take turns: ${game.here[0].name} goes first, then ${game.here[1].name}.`
                  : `Pass the phone: ${game.here[0].name} goes first, then ${game.here[1].name}.`}
              </p>
            )}
            {cardHead(false)}
            <CardFace key={`${card.id}:${game.turn}`} card={card} value={draft} onChange={setDraft} />
          </section>
          <div className={GAME_STICKY_CTA_CLASS} data-testid="lock-button-sticky">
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
          </div>
          {earlier.length > 0 && (
            <p className="mt-3 text-center text-sm text-text-secondary">
              {joinNames(earlier)} played this card earlier. You see {earlier.length === 1 ? "that guess" : "those guesses"} after you lock in.
            </p>
          )}
          {!isLegacyPack && effectiveReturnStage === "first_session" && (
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
      .sort((a, b) => b.points - a.points);
    const lastOfGame = game.index + 1 >= total;
    const lastOfRound = (game.index + 1) % pack.perRound === 0;
    const nextWord = lastOfGame ? `See ${dayPossessive} result` : lastOfRound ? `See how ${pack.steps[step].name} went` : "Next card";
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
    return (
      <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-4">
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
          <section className={`${PANEL} mt-2 space-y-3`} data-testid="reveal" data-kind={card.kind} data-flavor={card.flavor}>
            <RevealVerdictBar outcome={selfVerdictOutcome} points={selfVerdictPoints} label={selfVerdictMissLabel} />
            {cardHead(true)}
            <CardReveal card={card} slots={slots} />
            {note && (
              <p className="text-center text-base font-black text-text-primary" data-testid="tap-note">
                {note}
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
            <div className={GAME_STICKY_CTA_CLASS} data-testid="next-button-sticky">
              <button type="button" className={`${PRIMARY} shadow-lg`} onClick={() => next(0)} data-testid="next-button">
                {nextWord}
              </button>
            </div>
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
        </div>
      </div>
    );
  }

  if (game.phase === "round") {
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

  // ---- results -------------------------------------------------------------

  const final = standings(pack, board, total);
  const firstPlaceEntries = final.filter((s) => s.place === 1).map((s) => s.entry);
  const winners = firstPlaceEntries.map((e) => e.name);
  const isOwnResultEntry = (entry: PlayerEntry): boolean => {
    if (entry.from === "here") return true;
    const eid = entry.entryId ?? null;
    return eid !== null && ownEntryIdSet.has(eid);
  };
  const winnerLabels = firstPlaceEntries.map((entry) => {
    if (entry.from === "house") return entry.name;
    if (isOwnResultEntry(entry) && (entry.name === "You" || /^Player\s+\d+$/i.test(entry.name.trim()))) {
      return "You";
    }
    return entry.name;
  });
  const coinPoints = totalPoints(pack, coin);
  const report = togetherReport(pack, visiblePeople);
  const wins = topicWins(pack, visiblePeople);
  const byStep = stepWins(pack, visiblePeople);
  const solo = visiblePeople.length === 1;
  const me = game.here[0];

  const { pointSeries, chanceSeries, topPoints } = buildChartData(pack, visiblePeople, board, total, ownEntryIdSet, boardSkills);

  const challengeScore = me
    ? totalPoints(pack, me)
    : game.here.reduce((best, p) => Math.max(best, totalPoints(pack, p)), 0);
  const pureLuckChanceText = pureLuckBeatSentence(pack, challengeScore);

  const groupHumanEntryIds = new Set<number>();
  for (const r of stepRows) {
    if (!r.isHouse && typeof r.entryId === "number" && r.entryId > 0) groupHumanEntryIds.add(r.entryId);
  }
  for (const id of myEntryIds) {
    if (id > 0) groupHumanEntryIds.add(id);
  }

  const readyPublicBoard =
    !isLegacyPack &&
    publicBoard &&
    typeof publicBoard.total_count === "number" &&
    Array.isArray(publicBoard.entries)
      ? publicBoard
      : null;
  const dayHumanEntries = readyPublicBoard
    ? readyPublicBoard.entries.length > 0
      ? readyPublicBoard.entries
      : readyPublicBoard.me
        ? [readyPublicBoard.me]
        : []
    : [];
  const hasMatchedOwnDayEntry = Boolean(
    readyPublicBoard &&
      (Boolean(readyPublicBoard.me) || dayHumanEntries.some((e) => myEntryIds.has(e.entry_id))),
  );
  const fullDayOverlap = Boolean(
    readyPublicBoard &&
      hasMatchedOwnDayEntry &&
      readyPublicBoard.total_count > 1 &&
      dayHumanEntries.length > 0 &&
      readyPublicBoard.total_count === dayHumanEntries.length &&
      dayHumanEntries.every((e) => groupHumanEntryIds.has(e.entry_id)),
  );
  const overlapNoun = isToday ? "today" : `on ${dayLabel}`;
  const fullOverlapRankLine = (() => {
    if (!fullDayOverlap || !readyPublicBoard) return null;
    const totalN = readyPublicBoard.total_count;
    const ownEntries = dayHumanEntries.filter((e) => myEntryIds.has(e.entry_id));
    if (game.here.length <= 1 && (readyPublicBoard.me || ownEntries.length === 1)) {
      const meRank = readyPublicBoard.me?.rank ?? ownEntries[0]?.rank;
      if (typeof meRank === "number") {
        return `You are ${formatOrdinal(meRank)} of ${totalN} ${overlapNoun}.`;
      }
    }
    if (ownEntries.length > 0) {
      return `${ownEntries.map((e) => `${e.nickname} is ${formatOrdinal(e.rank)}`).join(", ")} of ${totalN} ${overlapNoun}.`;
    }
    return `${totalN} ${totalN === 1 ? "player" : "players"} ${overlapNoun}.`;
  })();
  const isOnlyPlayerOnDayBoard = Boolean(
    readyPublicBoard &&
      readyPublicBoard.total_count === 1 &&
      (Boolean(readyPublicBoard.me) || dayHumanEntries.some((e) => myEntryIds.has(e.entry_id))),
  );
  const firstToPlayLine = isOnlyPlayerOnDayBoard
    ? isToday
      ? "You are the first to play today."
      : `You were the first on ${dayLabel}.`
    : null;
  const everyoneTodayLinkLabel =
    readyPublicBoard && !isOnlyPlayerOnDayBoard && readyPublicBoard.total_count > 0
      ? readyPublicBoard.me
        ? `${formatOrdinal(readyPublicBoard.me.rank)} of ${readyPublicBoard.total_count} ${overlapNoun} · ${inlineLeaderboardOpen ? "Hide board" : "See board"}`
        : `See all ${readyPublicBoard.total_count} ${overlapNoun} · ${inlineLeaderboardOpen ? "Hide board" : "See board"}`
      : null;

  const message = shareMessage(
    game.here.map((p) => ({ name: p.name, points: totalPoints(pack, p) })),
    coinPoints,
    url,
    me ? pack.steps.map((info, i) => `${info.name} ${stepScoreLabel(pack, me, i)}`) : [],
  );

  const hasTypedOwnName =
    game.here.length !== 1 || cleanDraftName(game.here[0]?.name ?? "").toLowerCase() !== "you";
  const needsSendNameAsk = game.phase === "results" && !hasTypedOwnName && !sendNameAsked && !loadLastPlayerName();
  const buildChallengeShareText = () => {
    if (solo && me) {
      return `I scored ${challengeScore} on Oddly Fun. Can you beat me?`;
    }
    return winners.length === 1
      ? `${winners[0]} scored ${final[0].points} on Oddly Fun.`
      : `Play ${dayPossessive} Oddly Fun.`;
  };
  const resultShareText = buildChallengeShareText();

  const together = report.together;
  const togetherLine =
    report.together > report.best
      ? `Together you scored ${together}. That is better than any one of you.`
      : report.beat === 0
        ? `Together you scored ${together}. Every one of you did better alone.`
        : `Together you scored ${together}. That beats ${report.beat} of the ${visiblePeople.length} of you.`;
  const coinLine =
    together > report.coin
      ? `Pure Luck scored ${report.coin}. Together you beat it by ${together - report.coin}.`
      : together < report.coin
        ? `Pure Luck scored ${report.coin}. It beat the lot of you by ${report.coin - together}.`
        : `Pure Luck scored ${report.coin}. A tie.`;
  const withoutLine = report.without
    ? `Without ${report.without.name}, together you score ${report.without.score}.${
        together <= report.coin && report.without.score > report.coin ? " You would have beaten Pure Luck." : ""
      }`
    : "";

    const cleanUrlInviteSender = inviteSenderFromUrl?.trim().toLowerCase() ?? null;
    const urlSenderMatchesAccountName = Boolean(
      cleanUrlInviteSender &&
        auth?.user?.displayName &&
        cleanUrlInviteSender === cleanDailyNickname(auth.user.displayName).toLowerCase(),
    );
    const safeUrlInviteSender =
      inviteSenderFromUrl &&
      cleanUrlInviteSender &&
      Boolean(groupCode) &&
      !boardLoading &&
      !(linkSenderEntryId !== null && ownEntryIdSet.has(linkSenderEntryId)) &&
      !accountMatchedOwnNames.has(cleanUrlInviteSender) &&
      !(boardNickname && cleanUrlInviteSender === boardNickname.trim().toLowerCase()) &&
      !urlSenderMatchesAccountName &&
      !hydratedFromAccount &&
      !blockedNameKeySet.has(cleanUrlInviteSender)
        ? inviteSenderFromUrl
        : null;
    const otherPeople = visiblePeople.filter((p) => p.from !== "here" && p.from !== "house");
    const visibleLinks = game.link.filter(
      (l) => !blockedNameKeySet.has(normalizeBlockedBoardName(l.name)),
    );
    const cleanLinkSender = linkSenderName?.trim().toLowerCase() ?? null;
    const linkSenderIsSelf = Boolean(
      (linkSenderEntryId !== null && ownEntryIdSet.has(linkSenderEntryId)) ||
        (cleanLinkSender &&
          (accountMatchedOwnNames.has(cleanLinkSender) ||
            (boardNickname && cleanLinkSender === boardNickname.trim().toLowerCase()) ||
            (auth?.user?.displayName &&
              cleanLinkSender === cleanDailyNickname(auth.user.displayName).toLowerCase()))),
    );
    const hasNamedInviteSender = Boolean(
      (linkSenderName || linkSenderEntryId !== null) &&
        !linkSenderIsSelf &&
        !(cleanLinkSender && blockedNameKeySet.has(cleanLinkSender)),
    );
    const matchedInviteSender =
      linkSenderEntryId !== null
        ? (otherPeople.find((p) => p.entryId === linkSenderEntryId) ??
          otherPeople.find(
            (p) =>
              p.from === "link" &&
              (p.entryId == null) &&
              (!cleanLinkSender || p.name.trim().toLowerCase() === cleanLinkSender),
          ) ??
          null)
        : linkSenderName
          ? (otherPeople.find(
              (p) => p.name.trim().toLowerCase() === linkSenderName.trim().toLowerCase(),
            ) ?? null)
          : null;
    const senderEntry =
      game.here.length === 1 && me
        ? hasNamedInviteSender
          ? matchedInviteSender
          : (visibleLinks[0] ?? null)
        : null;
    const inviteSenderName = hasNamedInviteSender
      ? (matchedInviteSender?.name ?? safeUrlInviteSender)
      : (senderEntry?.name ?? visibleLinks[0]?.name ?? otherPeople[0]?.name ?? safeUrlInviteSender);
    const handleSendChallenge = async () => {
      setManualChallengeLink(undefined);
      let method: "native_share" | "copy" | null = null;
      if (canShare && typeof navigator !== "undefined" && typeof navigator.share === "function") {
        try {
          await navigator.share({
            url,
            text: resultShareText,
          });
          method = "native_share";
        } catch (error) {
          if (!(error instanceof Error && error.name === "AbortError")) setManualChallengeLink(url);
          return;
        }
      } else if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(url);
          method = "copy";
          setChecklistLinkCopied(true);
        } catch {
          setManualChallengeLink(url);
          return;
        }
      } else {
        setManualChallengeLink(url);
        return;
      }

      setChecklistDoneState(saveChecklistDone(pack.id, { challenge: true }));
      acceptReturnAsk("challenge");
      recordFunnelStep("G", "invite_sent", { flushImmediately: true });
      trackGuessLinkShare({
        guess_day: pack.id,
        share_method: method,
        share_surface: "results",
        has_group: Boolean(groupCode),
        is_legacy_pack: isLegacyPack,
      });
    };
    const selfConfirmedOnBoard =
      !isLegacyPack &&
      !pendingJoinBoard &&
      saveStatus !== "saving" &&
      saveStatus !== "conflict" &&
      saveStatus !== "pack_changed" &&
      saveStatus !== "error" &&
      (Boolean(publicBoard?.me) || (saveStatus === "saved" && (myEntryIds.size > 0 || Boolean(boardEntryId))));
    const boardContextLine = inviteSenderName
      ? `See how you and ${inviteSenderName} did.`
      : selfConfirmedOnBoard
        ? isToday
          ? "Your score is on today's board."
          : `Your score is on ${dayPossessive} board.`
        : null;

  if (!isLegacyPack && restoreVersionMismatch) {
    return (
      <div className="px-1 pb-4">
        <div className="mx-auto max-w-md space-y-4" data-testid="results">
          <Header pack={pack} right="" />
          <EditionNotices
            earlierDayNotice={isToday ? earlierDayNotice : null}
            expiredDayNotice={expiredDayNotice}
          />
          <section className={PANEL} data-testid="save-error" role="alert">
            <div className="text-sm font-black text-text-primary">Could not save to the group board.</div>
            <p className="mt-1 text-sm text-text-secondary">{saveError || DAILY_PACK_CHANGED_COPY}</p>
            <button
              type="button"
              onClick={restartAfterPackChange}
              data-testid="save-pack-changed-restart"
              className={`${QUIET} mt-3`}
            >
              Start fresh
            </button>
          </section>
        </div>
      </div>
    );
  }

  return (
    <div className="px-1 pb-4">
      <div className="mx-auto max-w-md space-y-4" data-testid="results">
        {!isToday && !isLegacyPack && (
          <div className={PANEL} data-testid="earlier-day-banner">
            <p className="text-base font-black text-text-primary">This is {dayLabel}&apos;s game.</p>
            <a
              href="/guess?from=start"
              className={`mt-3 flex items-center justify-center ${PRIMARY}`}
              data-testid="today-link"
            >
              Play today&apos;s cards
            </a>
          </div>
        )}
        <Header pack={pack} right="" />
        <EditionNotices
          earlierDayNotice={isToday || isLegacyPack ? earlierDayNotice : null}
          expiredDayNotice={expiredDayNotice}
        />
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
        {!isLegacyPack && groupCode && foreignOrPendingJoinedOwner && (
          accountSyncError ? (
            <section className={PANEL} data-testid="account-sync-error" role="alert">
              <div className="text-sm font-black text-text-primary">Could not check your saved game.</div>
              <p className="mt-1 text-sm text-text-secondary">{accountSyncError}</p>
              <button
                type="button"
                onClick={() => {
                  setAccountSyncError(null);
                  setAccountHydrateTick((t) => t + 1);
                }}
                data-testid="account-sync-retry"
                className={`${QUIET} mt-3`}
              >
                Try again
              </button>
            </section>
          ) : (
            <p className={`${PANEL} text-sm text-text-secondary`} data-testid="account-sync-loading">
              Loading your game…
            </p>
          )
        )}
        {!isLegacyPack &&
          pendingJoinBoard &&
          groupCode &&
          !foreignOrPendingJoinedOwner &&
          saveStatus !== "conflict" &&
          !activeRefusedBoardName && (
          <section className={PANEL} data-testid="add-my-game-panel">
              <div className="text-sm font-black text-text-primary">
                {isUnnamedSolo
                  ? "You already finished this day's cards."
                  : `You already finished this day's cards as ${joinNames(game.here.map((p) => p.name))}.`}
              </div>
              <p className="mt-1 text-sm text-text-secondary">
                Add your game to this group&apos;s board so everyone here sees your score.
              </p>
              <button
                type="button"
                onClick={() => {
                  if (isResultOwnerMismatchForCurrentAuth()) return;
                  localInteractionGenRef.current += 1;
                  void submitFinishedPlayers(groupCode, game.here);
                }}
                disabled={saveStatus === "saving"}
                data-testid="add-my-game-btn"
                className={`${PRIMARY} mt-3`}
              >
                Add my game to this board
              </button>
            </section>
        )}
        {!isLegacyPack && saveStatus === "saving" && (
          <p className={`${PANEL} text-sm text-text-secondary`} data-testid="save-status">
            Saving your finished game to the group board…
          </p>
        )}
        {!isLegacyPack && (saveStatus === "conflict" || saveStatus === "pack_changed" || saveStatus === "error") && saveError && (
          <section className={PANEL} data-testid="save-error" role="alert">
            <div className="text-sm font-black text-text-primary">Could not save to the group board.</div>
            <p className="mt-1 text-sm text-text-secondary">{saveError}</p>
            {saveStatus === "pack_changed" ? (
              <button
                type="button"
                onClick={restartAfterPackChange}
                data-testid="save-pack-changed-restart"
                className={`${QUIET} mt-3`}
              >
                Start fresh
              </button>
            ) : saveStatus === "conflict" ? (
              <>
                {boardVisibilityNotice && (
                  <p className="mt-1 text-xs text-text-secondary" data-testid="conflict-board-notice">
                    {boardVisibilityNotice} Up to 12 characters.
                  </p>
                )}
                <div className="mt-3 flex gap-2">
                  <input
                    value={conflictName}
                    onChange={(e) => setConflictName(e.target.value)}
                    maxLength={12}
                    placeholder="Pick another nickname"
                    data-testid="conflict-name-input"
                    className="min-h-[44px] min-w-0 flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
                  />
                  <button
                    type="button"
                    onClick={renameConflictAndSave}
                    disabled={!cleanDraftName(conflictName) || !isAllowedNicknameChars(conflictName)}
                    data-testid="conflict-save-button"
                    className={QUIET}
                  >
                    Save name
                  </button>
                </div>
              </>
            ) : (
              <button
                type="button"
                onClick={retrySave}
                data-testid="save-retry-button"
                className={`${QUIET} mt-3`}
              >
                Try saving again
              </button>
            )}
          </section>
        )}
        {(() => {
          if (senderEntry && me) {
            const myTotal = totalPoints(pack, me);
            const senderTotal = totalPoints(pack, senderEntry);
            const vsSenderHeadline =
              myTotal > senderTotal
                ? `You beat ${senderEntry.name}, ${myTotal} to ${senderTotal}.`
                : myTotal < senderTotal
                  ? `${senderEntry.name} beat you, ${senderTotal} to ${myTotal}.`
                  : `You and ${senderEntry.name} tied at ${myTotal}.`;
            return (
              <div className="text-center">
                {myTotal >= senderTotal && (
                  <div className="text-5xl" aria-hidden="true">
                    {myTotal > senderTotal ? "🏆" : "🤝"}
                  </div>
                )}
                <h2 className="mt-1 text-2xl font-black text-text-primary" data-testid="winner">
                  {vsSenderHeadline}
                </h2>
                <p className="mt-1 text-base text-text-primary" data-testid="results-totals-line">
                  {pureLuckChanceText}
                </p>
              </div>
            );
          }
          if (solo && me) {
            const myTotal = totalPoints(pack, me);
            const dayMax = packMax(pack);
            const soloSubject =
              me.name === "You" || /^Player\s+\d+$/i.test(me.name.trim()) ? "You" : me.name;
            const soloHeadline =
              myTotal > coinPoints
                ? `${soloSubject} beat Pure Luck.`
                : myTotal < coinPoints
                  ? "Pure Luck wins. Ouch."
                  : `${soloSubject} tied Pure Luck.`;
            const marginCopy =
              myTotal > coinPoints
                ? `You beat Pure Luck by ${myTotal - coinPoints}.`
                : myTotal < coinPoints
                  ? `Pure Luck beat you by ${coinPoints - myTotal}. It happens to the best.`
                  : "You tied Pure Luck.";
            return (
              <div className="min-h-[176px] text-center" data-testid="results-hero-summary">
                {myTotal > coinPoints ? (
                  <div className="flex h-[56px] items-center justify-center gap-3">
                    <span className="text-5xl leading-none" aria-hidden="true">
                      🏆
                    </span>
                    <PureLuckFace pose="grumpy" size={56} />
                  </div>
                ) : (
                  <div className="flex h-[56px] items-center justify-center">
                    <PureLuckFace
                      pose={myTotal < coinPoints ? "ooh" : "idle"}
                      size={56}
                    />
                  </div>
                )}
                <h2 className="mt-1 text-3xl font-black text-text-primary" data-testid="winner">
                  {soloHeadline}
                </h2>
                <p className="mt-1 text-base text-text-primary" data-testid="results-totals-line">
                  You {myTotal} of {dayMax}, Pure Luck {coinPoints}. {marginCopy}
                </p>
                <p className="mt-1 text-sm text-text-primary" data-testid="results-pure-luck-chance">
                  {pureLuckChanceText}
                </p>
              </div>
            );
          }
          return (
            <div className="min-h-[176px] text-center" data-testid="results-hero-summary">
              {firstPlaceEntries.some((e) => e.from === "house") ? (
                <div className="flex h-[56px] items-center justify-center">
                  <PureLuckFace
                    pose={firstPlaceEntries.length === 1 && firstPlaceEntries[0].from === "house" ? "ooh" : "idle"}
                    size={56}
                  />
                </div>
              ) : (
                <div className="flex h-[56px] items-center justify-center text-5xl leading-none" aria-hidden="true">
                  🏆
                </div>
              )}
              <h2 className="mt-1 text-3xl font-black text-text-primary" data-testid="winner">
                {firstPlaceEntries.length === 1 && firstPlaceEntries[0].from === "house"
                  ? "Pure Luck wins. Ouch."
                  : winnerLabels.length === 1
                    ? `${winnerLabels[0]} won your group.`
                    : `${joinNames(winnerLabels)} tied for first in your group.`}
              </h2>
              <p className="mt-1 text-sm text-text-primary" data-testid="results-pure-luck-chance">
                {pureLuckChanceText}
              </p>
            </div>
          );
        })()}

        {!isLegacyPack && isToday && (
          <p className="text-center text-sm font-semibold text-text-primary" data-testid="daily-next-cards-note">
            {hoursUntilNextDailyCards()}
          </p>
        )}

        {!isLegacyPack && effectiveReturnStage === "first_return" && returnSettlementLine && !settledOnHomeThisVisit && (
          <section className={PANEL} data-testid="return-settlement">
            <p className="text-sm font-bold text-text-primary">{returnSettlementLine}</p>
          </section>
        )}

        <section className={PANEL} data-testid="share">
          <div className="text-sm font-black text-text-primary">
            Which friend could beat {challengeScore}? 🤔
          </div>
          <p className="mt-1 text-sm text-text-secondary">
            {isLegacyPack
              ? hashPart
                ? "Whoever opens the link plays the same cards and sees your guess after each one. They can send it on, and the link keeps everyone."
                : "Whoever opens the link plays the same cards."
              : isUnnamedSolo && !boardNickname
                ? `Whoever opens this link plays ${dayPossessive} cards.`
                : `Whoever opens this link plays ${dayPossessive} cards against this group board and lands on the same standings when finished.`}
          </p>
          <SharePanel
            message={message}
            shareUrl={url}
            shareText={resultShareText}
            canShare={canShare}
            testId="share-panel"
            shouldAskName={needsSendNameAsk}
            nameAskOpen={sendNamePromptOpen}
            onOpenNameAsk={() => {
              setSendNameDraft(firstNameSuggestion ?? "");
              setSendNameError(null);
              setSendNamePromptOpen(true);
            }}
            renderNameAsk={({ shareWith }) => {
              const submitSendName = async () => {
                if (renameBusy) {
                  setSendNameBusyHint(true);
                  return;
                }
                const nextName = cleanDraftName(sendNameDraft);
                if (!nextName || nextName.toLowerCase() === "you" || (!isLegacyPack && !isAllowedNicknameChars(sendNameDraft))) {
                  setSendNameError("Letters, numbers, spaces, periods, apostrophes, and hyphens only.");
                  return;
                }
                const startSubmitGen = submitGenRef.current;
                const saved = await commitUnnamedPlayerName(nextName, {
                  onError: (msg) => setSendNameError(msg),
                });
                if (
                  !saved ||
                  startSubmitGen !== submitGenRef.current ||
                  packChangedRef.current ||
                  restoreVersionMismatchRef.current
                ) {
                  return;
                }
                const nextUrl = buildChallengeShareUrl(nextName);
                const nextText = buildChallengeShareText();
                setSendNamePromptOpen(false);
                setSendNameError(null);
                trackGuessResultsTap({
                  guess_day: pack.id,
                  tap_target: "send_name_save",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
                shareWith(nextUrl, nextText);
              };
              return (
                <div
                  className="mt-2 rounded-2xl border-2 border-surface-border bg-surface-elevated p-3"
                  data-testid="send-name-ask"
                >
                  <p className="text-sm font-black text-text-primary" data-testid="send-name-heading">
                    What should we call you?
                  </p>
                  <p className="mt-0.5 text-xs text-text-secondary">
                    {boardVisibilityNotice
                      ? `Your friend sees this on the invite. ${boardVisibilityNotice}`
                      : "Your friend sees this on the invite and the group board."}
                  </p>
                  <input
                    value={sendNameDraft}
                    onChange={(e) => {
                      setSendNameDraft(e.target.value);
                      if (sendNameError) setSendNameError(null);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void submitSendName();
                    }}
                    maxLength={12}
                    autoComplete="given-name"
                    aria-label="Your name"
                    aria-busy={renameBusy || undefined}
                    placeholder="Your name"
                    data-testid="send-name-input"
                    className="mt-2 min-h-[44px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
                  />
                  {(sendNameDraft.trim().length > 0 && !isAllowedNicknameChars(sendNameDraft)) || sendNameError ? (
                    <p className="mt-1 text-xs font-semibold text-accent-danger" role="alert" data-testid="send-name-error">
                      {sendNameError ?? "Letters, numbers, spaces, periods, apostrophes, and hyphens only."}
                    </p>
                  ) : null}
                  {renameBusy && sendNameBusyHint ? (
                    <p className="mt-1 text-xs font-semibold text-text-secondary" role="status" data-testid="send-name-busy">
                      Saving…
                    </p>
                  ) : null}
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      data-testid="send-name-save"
                      disabled={
                        renameBusy ||
                        !cleanDraftName(sendNameDraft) ||
                        cleanDraftName(sendNameDraft).toLowerCase() === "you" ||
                        (!isLegacyPack && !isAllowedNicknameChars(sendNameDraft))
                      }
                      onClick={() => void submitSendName()}
                      className="min-h-[44px] flex-1 rounded-2xl bg-text-primary px-4 text-sm font-black text-surface-deep disabled:opacity-40"
                    >
                      {renameBusy ? "Saving…" : "Save and send"}
                    </button>
                    <button
                      type="button"
                      data-testid="send-name-skip"
                      onClick={() => {
                        if (packChangedRef.current || restoreVersionMismatchRef.current) return;
                        renameReqGenRef.current += 1;
                        setRenameBusy(false);
                        markSendNameAskAnswered();
                        setSendNameAsked(true);
                        setSendNamePromptOpen(false);
                        setSendNameError(null);
                        trackGuessResultsTap({
                          guess_day: pack.id,
                          tap_target: "send_name_skip",
                          has_group: Boolean(groupCode),
                          is_legacy_pack: isLegacyPack,
                        });
                        shareWith();
                      }}
                      className="min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary hover:bg-surface-elevated active:opacity-80"
                    >
                      Skip
                    </button>
                  </div>
                </div>
              );
            }}
            onShared={(method) => {
              setChecklistDoneState(saveChecklistDone(pack.id, { challenge: true }));
              acceptReturnAsk("challenge");
              recordFunnelStep("G", "invite_sent", { flushImmediately: true });
              trackGuessLinkShare({
                guess_day: pack.id,
                share_method: method,
                share_surface: "results",
                has_group: Boolean(groupCode),
                is_legacy_pack: isLegacyPack,
              });
            }}
          />
        </section>

        {(!isLegacyPack || boardContextLine) && (
          <div className="flex min-h-[20px] items-center px-1" data-testid="board-context-slot">
            {boardContextLine && (
              <p className="text-sm font-black text-text-primary" data-testid="results-board-context">
                {boardContextLine}
              </p>
            )}
          </div>
        )}
        {!isLegacyPack && (auth?.isLoading ? rememberedSignedIn : Boolean(auth?.isAuthenticated)) && (
          <div className="flex h-[20px] items-center px-1" data-testid="account-streak-slot">
            {auth?.isAuthenticated && accountStreak > 0 && (
              <p className="text-xs font-bold text-text-secondary" data-testid="account-daily-streak">
                {accountStreak === 1 ? "1-day streak on your account." : `${accountStreak}-day streak on your account.`}
              </p>
            )}
          </div>
        )}
        {!isLegacyPack && auth?.isAuthenticated && dailyAccountSyncPending && (
          <button
            type="button"
            onClick={() => void flushDailyAndForecastPending()}
            data-testid="daily-account-sync-retry"
            className="min-h-[44px] px-1 text-xs font-bold text-accent-danger underline underline-offset-2"
          >
            {ACCOUNT_SAVE_RETRY_COPY}
          </button>
        )}

        <StepTable
          pack={pack}
          rows={stepRows}
          shown={pack.steps.length}
          pureLuckPose={game.here.length > 0 ? pureLuckResultPose(challengeScore, coinPoints) : "idle"}
          adminModeration={boardAdminModeration}
          boardReport={boardReport}
          boardBlock={boardBlock}
          hiddenBlockedNames={hiddenGroupBlockedNames}
        />

        {!isLegacyPack && (
          <div className="flex min-h-[44px] items-center px-1" data-testid="day-rank-slot">
            {fullOverlapRankLine ? (
              <p className="text-sm font-semibold text-text-primary" data-testid="group-day-rank-line">
                {fullOverlapRankLine}
              </p>
            ) : firstToPlayLine ? (
              <p className="text-sm font-semibold text-text-primary" data-testid="first-to-play-today">
                {firstToPlayLine}
              </p>
            ) : everyoneTodayLinkLabel ? (
              <button
                type="button"
                data-testid="everyone-today-link"
                aria-expanded={inlineLeaderboardOpen}
                onClick={() => {
                  const nextOpen = !inlineLeaderboardOpen;
                  setInlineLeaderboardOpen(nextOpen);
                  trackGuessResultsTap({
                    guess_day: pack.id,
                    tap_target: "jump_everyone_today",
                    has_group: Boolean(groupCode),
                    is_legacy_pack: isLegacyPack,
                  });
                }}
                className="inline-flex min-h-[44px] items-center text-sm font-bold text-text-primary underline underline-offset-4 active:opacity-70"
              >
                {everyoneTodayLinkLabel}
              </button>
            ) : null}
          </div>
        )}

        {!isLegacyPack && !fullDayOverlap && inlineLeaderboardOpen && (
          <div ref={everyoneTodayRef} id="everyone-today">
            <PublicBoardPanel
              pack={pack}
              isToday={isToday}
              board={publicBoard}
              loading={publicBoardLoading}
              error={publicBoardError}
              myEntryIds={myEntryIds}
              primaryEntryId={primaryEntryId}
              herePlayerCount={game.here.length}
              playerScoreForLuck={game.here.length > 0 ? challengeScore : null}
              onPageChange={(nextPage) => setPublicPage(nextPage)}
              onRetry={() => setPublicRefreshTick((t) => t + 1)}
              onSendChallenge={() => {
                void handleSendChallenge();
              }}
              challengeCopied={checklistLinkCopied}
              checklistOpen={
                effectiveReturnStage === "first_session" &&
                returnSelfForecast === "yes"
              }
              adminModeration={boardAdminModeration}
              boardReport={boardReport}
              boardBlock={boardBlock}
              groupEntryIds={groupHumanEntryIds}
            />
          </div>
        )}

        {!isLegacyPack && isUnnamedSolo && boardNickname && groupCode && boardEntryId && boardEntryKey && !foreignOrPendingJoinedOwner && (
          <section className={PANEL} data-testid="unnamed-board-rename">
            <p className="text-sm font-bold text-text-primary">
              You are on this group&apos;s board as {boardNickname}
            </p>
            <p className="mt-0.5 text-xs text-text-secondary">
              {boardVisibilityNotice
                ? `${boardVisibilityNotice} Up to 12 characters.`
                : `${dayPossessive} public board assigns a separate name.`}
            </p>
            <div className="mt-2 flex gap-2">
              <input
                value={boardNameDraft}
                onChange={(e) => {
                  setBoardNameDraft(e.target.value);
                  if (renameError) setRenameError(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void renameUnnamedBoardEntry();
                }}
                maxLength={12}
                autoComplete="given-name"
                placeholder="Your name"
                data-testid="board-name-input"
                className="min-h-[44px] min-w-0 flex-1 rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-sm font-bold text-text-primary placeholder:text-text-muted"
              />
              <button
                type="button"
                onClick={() => void renameUnnamedBoardEntry()}
                disabled={
                  renameBusy ||
                  !cleanDraftName(boardNameDraft) ||
                  cleanDraftName(boardNameDraft).toLowerCase() === "you" ||
                  !isAllowedNicknameChars(boardNameDraft)
                }
                data-testid="board-save-button"
                className="min-h-[44px] rounded-2xl bg-text-primary px-4 text-sm font-black text-surface-deep disabled:opacity-40"
              >
                {renameBusy ? "Saving…" : "Save"}
              </button>
            </div>
            {boardNameDraft.trim().length > 0 && !isAllowedNicknameChars(boardNameDraft) && (
              <p className="mt-1 text-xs font-semibold text-accent-danger">
                Letters, numbers, spaces, periods, apostrophes, and hyphens only.
              </p>
            )}
            {renameError && (
              <p className="mt-1 text-xs font-semibold text-accent-danger" role="alert" data-testid="board-rename-error">
                {renameError}
              </p>
            )}
          </section>
        )}

        {!isLegacyPack && manualChallengeLink && returnSelfForecast !== "yes" && (
          <ManualChallengeLink url={manualChallengeLink} />
        )}

        <YourCardsPanel
          pack={pack}
          me={me}
          cardVotes={cardVotes}
          cardDownReasons={cardDownReasons}
          dismissedDownCards={dismissedDownCards}
          hasGroup={Boolean(groupCode)}
          isLegacyPack={isLegacyPack}
          footer={!isLegacyPack ? <RatingDeliveryStatus day={pack.id} /> : null}
          onRateCard={(cardId, cardIndex, vote) => {
            submitRating(cardId, "card", vote);
            if (vote === "up") {
              setGame((g) => ({
                ...g,
                here: g.here.map((p, idx) =>
                  idx === 0 ? { ...p, good: p.good.map((v, k) => (k === cardIndex ? true : v)) } : p,
                ),
              }));
            }
          }}
          onRateDownReason={(cardId, _cardIndex, reason) => {
            submitDownReason(cardId, reason);
          }}
        />

        {(() => {
          const signedOutAskBlockedByReminder = Boolean(
            !isLegacyPack &&
              showDailyEmailReminder &&
              effectiveReturnStage === "first_session" &&
              returnSelfForecast === "yes",
          );
          return (
            <div data-testid={isLegacyPack ? undefined : "you-over-time-slot"}>
              <SignedInStatsPanel
                isAuthenticated={Boolean(auth?.isAuthenticated)}
                authLoading={Boolean(
                  auth?.isAuthAvailable &&
                    auth.isLoading &&
                    !isLegacyPack &&
                    !signedOutAskBlockedByReminder,
                )}
                rememberedSignedIn={rememberedSignedIn}
                statsDisabled={isLegacyPack}
                stats={myStats}
                loading={myStatsLoading}
                error={myStatsError}
                todayRankLabel={formatTodayRankLabel(
                  publicBoard?.score_curve,
                  challengeScore,
                  publicBoard?.me?.points ?? null,
                )}
                onRetry={() => void refreshMyStats()}
                signedOutAsk={{
                  visible: Boolean(
                    auth &&
                      auth.isAuthAvailable &&
                      !auth.isAuthenticated &&
                      !signedOutAskBlockedByReminder &&
                      (!auth.isLoading || (!rememberedSignedIn && !isLegacyPack)),
                  ),
                  dayPossessive: isLegacyPack ? "this game's" : isToday ? "today's" : dayPossessive,
                  authError: auth?.authError ?? null,
                  onApple: () => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithApple);
                  },
                  onGoogle: () => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithGoogle);
                  },
                }}
              />
            </div>
          );
        })()}

        {!isLegacyPack && SHOW_WEBSITE_GET_APP_ROW && (
          <ComeBackAskCard
            done={
              Boolean(checklistDoneState.getApp) ||
              (notifyChannelState.status === "answered" &&
                notifyChannelState.answer === "app_notification" &&
                notifyChannelState.day === pack.id)
            }
            notifyAnswer={effectiveComeBackAskAnswer(notifyChannelState, pack.id)}
            onGetApp={() => {
              handleGetAppTap("results_card");
              answerNotifyChannel("app_notification");
            }}
            onEmailInstead={() => answerNotifyChannel("email")}
            onNoThanks={() => answerNotifyChannel("dont")}
          />
        )}

        {/* #16662: how far this game took the next edition of their radar. It waits
            until this day's game is in their saved record, so somebody who has just
            finished the Daily is never told to go and finish the Daily. */}
        {!isLegacyPack &&
          auth?.isAuthenticated &&
          myStats?.recent_plays?.some((play) => play.day === pack.id) && (
            <RadarProgressStrip surface="game" refreshKey={`${pack.id}:${myStats.days_played}`} />
          )}

        {!isLegacyPack && effectiveReturnStage === "first_session" && (
          <ReturnForecastCard
            forecast={liveReturnForecast}
            selfForecast={returnSelfForecast}
            onChooseSelf={chooseReturnSelfForecast}
            selfForecastPending={returnForecastSyncPending}
            onRetrySelfForecast={retryReturnForecastSync}
            showSelfForecast
            checklist={
              returnSelfForecast === "yes" ? (
                <BackTomorrowChecklist
                  isAuthenticated={Boolean(auth?.isAuthenticated)}
                  challengeDone={Boolean(checklistDoneState.challenge) || returnAsksAccepted.includes("challenge")}
                  challengeCopied={checklistLinkCopied}
                  manualLink={manualChallengeLink}
                  getAppDone={Boolean(checklistDoneState.getApp)}
                  showGetAppRow={false}
                  showDailyEmailReminder={showDailyEmailReminder}
                  reminderStatus={reminderStatus}
                  reminderError={reminderError}
                  signInError={auth?.authError ?? null}
                  onGetApp={() => handleGetAppTap("checklist")}
                  onSignInWithApple={() => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithApple);
                  }}
                  onSignInWithGoogle={() => {
                    acceptReturnAsk("account");
                    if (auth) void signInFromMoment("first_guess_finish", auth.signInWithGoogle);
                  }}
                  onSendChallenge={() => {
                    void handleSendChallenge();
                  }}
                  onRemindWithApple={() => {
                    void startReminderSignIn("apple");
                  }}
                  onRemindWithGoogle={() => {
                    void startReminderSignIn("google");
                  }}
                  onTurnOnReminder={() => {
                    void persistOddlyFunReminder(true);
                  }}
                  onTurnOffReminder={() => {
                    void persistOddlyFunReminder(false);
                  }}
                />
              ) : null
            }
          />
        )}

        {!isLegacyPack && adminToken && (
          <AdminHiddenPanel
            isToday={isToday}
            dayLabel={dayLabel}
            entries={hiddenEntries}
            busyId={unhideBusyId}
            error={moderationError}
            onUnhide={(entryId) => void handleUnhideEntry(entryId)}
          />
        )}

        <ResultsMoreWaysPanel />

        <section className={PANEL} data-testid="what-bain-luck-is">
          <div className="text-sm font-black text-text-primary">Every card was a live number</div>
          <p className="mt-1 text-sm text-text-primary">
            Bain Luck shows what the world thinks will happen, as one clear percentage. Nothing to bet, nothing to buy.
          </p>
          <a
            href="/discover"
            data-testid="results-discover-link"
            onClick={() =>
              trackGuessResultsTap({
                guess_day: pack.id,
                tap_target: "open_discover",
                has_group: Boolean(groupCode),
                is_legacy_pack: isLegacyPack,
              })
            }
            className="mt-2 inline-flex min-h-[44px] items-center text-sm font-bold text-text-primary underline underline-offset-4 active:opacity-70"
          >
            See what is moving today
          </a>
        </section>

        <section className={PANEL} data-testid="fun-vote">
          <div className="text-sm font-black text-text-primary">Which step was the most fun?</div>
          <div className="mt-2 grid grid-cols-3 gap-2">
            {pack.steps.map((info, i) => {
              const on = me?.fun === i + 1;
              return (
                <button
                  key={info.name}
                  type="button"
                  aria-pressed={on}
                  onClick={() => voteFun(i + 1)}
                  data-testid={`fun-${i + 1}`}
                  className={`min-h-[48px] rounded-2xl border-2 px-2 text-sm font-black active:scale-95 ${
                    on ? "border-text-primary bg-text-primary text-white" : "border-surface-border bg-surface-card text-text-primary"
                  }`}
                >
                  {info.name}
                </button>
              );
            })}
          </div>
          {Boolean(hashPart) && !(!isLegacyPack && groupCode && game.phase === "results") && (
            <p className="mt-2 text-sm text-text-secondary">Your pick travels with the link you send.</p>
          )}
        </section>

        {checkInState.status !== "skipped" && (
          <section className={PANEL} data-testid="daily-check-in">
            <div className="flex items-start justify-between gap-2">
              <div className="text-sm font-black text-text-primary">{dailyCheckInPrompt(dailyCheckIn, isToday)}</div>
              {checkInState.status === "open" && (
                <button
                  type="button"
                  onClick={skipDailyCheckIn}
                  data-testid="daily-check-in-skip"
                  className="shrink-0 text-xs font-bold text-text-secondary hover:text-text-primary underline-offset-2 hover:underline"
                >
                  Skip
                </button>
              )}
            </div>
            <div className={`mt-2 grid gap-2 ${dailyCheckIn.options.length === 2 ? "grid-cols-2" : "grid-cols-3"}`}>
              {dailyCheckIn.options.map((opt) => {
                const selected = checkInState.status === "answered" && checkInState.answer === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={selected}
                    disabled={checkInState.status !== "open"}
                    onClick={() => answerDailyCheckIn(opt.value)}
                    data-testid={`daily-check-in-${opt.value}`}
                    className={`flex min-h-[48px] items-center justify-center rounded-2xl border-2 px-2 text-center text-sm font-black transition-transform ${
                      selected
                        ? "border-text-primary bg-text-primary text-white"
                        : checkInState.status === "answered"
                          ? "border-surface-border bg-surface-card text-text-muted opacity-60"
                          : "border-surface-border bg-surface-card text-text-primary active:scale-95"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <p className="mt-2 text-sm text-text-secondary" data-testid="daily-check-in-note">
              {checkInState.status === "answered"
                ? isToday
                  ? "Thanks — noted for today."
                  : "Thanks — noted."
                : "One quick tap, optional."}
            </p>
          </section>
        )}

        {(isToday || isLegacyPack) && (
          <button type="button" className={QUIET} onClick={playAgain} data-testid="again-button">
            {isDesktop ? "Someone else's turn" : "Someone else's turn on this phone"}
          </button>
        )}

        <details
          open={detailsOpen}
          onToggle={(e) => setDetailsOpen(e.currentTarget.open)}
          className="space-y-4"
          data-testid="results-more-details"
        >
          <summary
            data-testid="results-more-details-toggle"
            onClick={() => {
              if (!detailsOpen) {
                trackGuessResultsTap({
                  guess_day: pack.id,
                  tap_target: "open_more_details",
                  has_group: Boolean(groupCode),
                  is_legacy_pack: isLegacyPack,
                });
              }
            }}
            className="flex min-h-[48px] cursor-pointer list-none items-center justify-between rounded-3xl border-2 border-surface-border bg-surface-card px-4 py-3 text-sm font-black text-text-primary active:scale-[0.99]"
          >
            <span>More details</span>
            <span className="text-xs font-bold text-text-secondary">
              {detailsOpen ? "Hide" : "Charts, curve, and everyone"}
            </span>
          </summary>
          <div className="space-y-4 pt-1">
            {!isLegacyPack && !fullDayOverlap && !inlineLeaderboardOpen && (
              <div ref={everyoneTodayRef} id="everyone-today">
                <PublicBoardPanel
                  pack={pack}
                  isToday={isToday}
                  board={publicBoard}
                  loading={publicBoardLoading}
                  error={publicBoardError}
                  myEntryIds={myEntryIds}
                  primaryEntryId={primaryEntryId}
                  herePlayerCount={game.here.length}
                  playerScoreForLuck={game.here.length > 0 ? challengeScore : null}
                  onPageChange={(nextPage) => setPublicPage(nextPage)}
                  onRetry={() => setPublicRefreshTick((t) => t + 1)}
                  onSendChallenge={() => {
                    void handleSendChallenge();
                  }}
                  challengeCopied={checklistLinkCopied}
                  checklistOpen={
                    effectiveReturnStage === "first_session" &&
                    returnSelfForecast === "yes"
                  }
                  adminModeration={boardAdminModeration}
                  boardReport={boardReport}
                  boardBlock={boardBlock}
                  groupEntryIds={groupHumanEntryIds}
                />
              </div>
            )}

            {!solo && (
              <section className={PANEL} data-testid="step-wins">
                <div className="text-sm font-black text-text-primary">Who won each step</div>
                <ul className="mt-2 space-y-1.5">
                  {byStep.map((w) => (
                    <li key={w.step} className="flex items-start gap-2">
                      <span className="rounded-full bg-text-primary px-2.5 py-1 text-xs font-black uppercase tracking-wide text-white">
                        {pack.steps[w.step].name}
                      </span>
                      <span className="min-w-0 flex-1 text-sm font-bold leading-snug text-text-primary">
                        {w.names.length === 0 ? "Nobody scored" : joinNames(w.names)}
                      </span>
                      {w.names.length > 0 && <span className="shrink-0 text-sm tabular-nums text-text-secondary">{w.points} points</span>}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section className={PANEL} data-testid="topic-wins">
              <div className="text-sm font-black text-text-primary">{solo ? "Where you did best" : "Who won what"}</div>
              <ul className="mt-2 space-y-1.5">
                {wins
                  .slice()
                  .sort((a, b) => b.average - a.average)
                  .map((w) => (
                    <li key={w.topic} className="flex items-start gap-2">
                      <span className={`rounded-full px-2.5 py-1 text-xs font-black uppercase tracking-wide ${tintFor(w.topic).chip}`}>{w.topic}</span>
                      <span className="min-w-0 flex-1 text-sm font-bold leading-snug text-text-primary">
                        {solo ? `${Math.round(Math.max(0, w.average))} a card` : w.names.length === 0 ? "Nobody scored" : joinNames(w.names)}
                      </span>
                      {!solo && w.names.length > 0 && (
                        <span className="shrink-0 text-sm tabular-nums text-text-secondary">{Math.round(w.average)} a card</span>
                      )}
                    </li>
                  ))}
              </ul>
            </section>

            {!solo && (
              <section className={PANEL} data-testid="together">
                <div className="text-sm font-black text-text-primary">All of you against Pure Luck</div>
                <p className="mt-1 text-sm text-text-primary">{togetherLine}</p>
                <p className="mt-1 text-sm text-text-primary">{coinLine}</p>
                {withoutLine && (
                  <p className="mt-1 text-sm font-bold text-text-primary" data-testid="without">
                    {withoutLine}
                  </p>
                )}
                <p className="mt-2 text-sm text-text-secondary">
                  &quot;Together&quot; is your most common tap and your average slider on every card, scored as one more player.
                </p>
              </section>
            )}

            <GameChartsPair
              pointSeries={pointSeries}
              chanceSeries={chanceSeries}
              topPoints={topPoints}
              roundAt={pack.perRound}
              showChance={board.length > 1}
            />

            {!isLegacyPack && (
              <ScoreCurveCard
                scoreCurve={publicBoard?.score_curve}
                dayPossessive={dayPossessive}
                playerScore={challengeScore}
                excludedOwnScore={publicBoard?.me?.points ?? null}
              />
            )}

            {!isLegacyPack && blockedNames.length > 0 && (
              <BlockedNamesUndoStrip
                names={blockedNames}
                onUnblock={handleUnblockName}
                testIdPrefix="device"
              />
            )}
          </div>
        </details>

        <p className="pb-6 text-center text-sm text-text-secondary">Numbers as of {pack.asOf}.</p>
      </div>
    </div>
  );
}
