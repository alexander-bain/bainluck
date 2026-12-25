"use client";

import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import Link from "next/link";
import { useCallback, useContext, useMemo, useState } from "react";

import { readerSafeRoundActionError } from "@/lib/guess/api";
import {
  bestHumanByCards,
  boardChances,
  type CardStanding,
  cardsWonBySeat,
  finalTiebreakNote,
  placeChancesByCards,
  PURE_LUCK,
  type Seat,
  seededShowdownChanceRandom,
  sharedCardNote,
  SHOWDOWN_CARDS,
  SHOWDOWN_CARD_RULE_LINE,
  SHOWDOWN_MISS_RULE_LINE,
  standingsByCards,
  winnersByCards,
} from "@/lib/guess/showdown";
import { loadCardsSeenHere } from "@/lib/guess/rodeoStorage";
import { createShowdownRematch, type ShowdownSubmittedRoundView } from "@/lib/guess/showdownApi";
import { buildOutgoingShareUrl } from "@/lib/share";

import { LineChart, type ChartSeries } from "../GameCharts";
import PureLuckFace, { type PureLuckPose, showdownLuckResultPose } from "../PureLuckFace";

export const SHOWDOWN_LINES = [
  "text-emerald-600",
  "text-violet-600",
  "text-amber-500",
  "text-sky-600",
  "text-rose-500",
  "text-teal-600",
  "text-fuchsia-600",
  "text-orange-500",
];
export const SHOWDOWN_HOUSE_LINE = "text-text-muted";

export const SHOWDOWN_PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 py-2.5 text-base font-black text-white transition-transform active:scale-95 disabled:opacity-50";
export const SHOWDOWN_QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95 disabled:opacity-50";
export const SHOWDOWN_PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";

export function ShowdownSliderList({
  seats,
  guesses,
  onChangeGuess,
}: {
  seats: Seat[];
  guesses: number[];
  onChangeGuess: (seatIndex: number, nextValue: number) => void;
}) {
  return (
    <>
      {seats.map((seat, i) =>
        seat.isLuck ? (
          <div key={`luck-${i}`} className="flex items-center justify-between border-t border-surface-border pt-2">
            <span className="text-base font-black text-text-secondary">{seat.name}</span>
            <span className="inline-flex items-center" data-testid="showdown-luck-picking">
              <PureLuckFace pose="picking" size={40} />
            </span>
          </div>
        ) : (
          <div key={`seat-${i}`} className="border-t border-surface-border pt-2">
            <div className="flex items-center justify-between">
              <span className="min-w-0 break-words text-base font-black text-text-primary">{seat.name}</span>
              <span className="text-2xl font-black tabular-nums text-text-primary" data-testid={`showdown-guess-${i}`}>
                {guesses[i]}%
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => onChangeGuess(i, Math.max(1, Math.min(99, guesses[i] - 1)))}
                aria-label={`Down 1 for ${seat.name}`}
                disabled={guesses[i] <= 1}
                data-testid={`showdown-step-down-${i}`}
                className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
              >
                −1
              </button>
              <input
                id={`showdown-slider-${i}`}
                type="range"
                min={1}
                max={99}
                step={1}
                value={guesses[i]}
                onChange={(e) => onChangeGuess(i, Number(e.target.value))}
                aria-label={`${seat.name}, guess in percent`}
                className="h-10 min-w-0 flex-1 touch-none accent-accent-brand"
              />
              <button
                type="button"
                onClick={() => onChangeGuess(i, Math.max(1, Math.min(99, guesses[i] + 1)))}
                aria-label={`Up 1 for ${seat.name}`}
                disabled={guesses[i] >= 99}
                data-testid={`showdown-step-up-${i}`}
                className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
              >
                +1
              </button>
            </div>
          </div>
        ),
      )}
    </>
  );
}

export function formatSignedChange(delta: number): string {
  if (delta > 0) return `+${delta}`;
  if (delta < 0) return `${delta}`;
  return "0";
}

/** Disambiguate identical nicknames across submitted seats by seat number (#15350 Call 273). */
export function buildServerSeatDisplayNames(
  seats: ReadonlyArray<{ seat_number: number; nickname: string }>,
): string[] {
  const counts = new Map<string, number>();
  for (const s of seats) {
    const key = s.nickname.trim().toLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return seats.map((s) => {
    const key = s.nickname.trim().toLowerCase();
    return (counts.get(key) ?? 0) > 1 ? `${s.nickname} (Seat ${s.seat_number})` : s.nickname;
  });
}

export function buildServerRoundState(round: ShowdownSubmittedRoundView): {
  seats: Seat[];
  answers: number[];
  history: number[][];
  displayNames: string[];
} {
  const answers = round.cards.map((c) => c.answer);
  const displayNames = buildServerSeatDisplayNames(round.seats);
  const humanSeats: Seat[] = round.seats.map((seat, idx) => ({
    name: displayNames[idx],
    misses: seat.guesses.map((g, cardIdx) => Math.abs(g - answers[cardIdx])),
    isLuck: false,
  }));
  const luckMisses = round.luck_guesses
    .slice(0, answers.length)
    .map((g, cardIdx) => Math.abs(g - answers[cardIdx]));
  const seats: Seat[] = [...humanSeats, { name: PURE_LUCK, misses: luckMisses, isLuck: true }];

  const history: number[][] = [];
  for (let played = 0; played <= answers.length; played += 1) {
    const partialSeats = seats.map((s) => ({ ...s, misses: s.misses.slice(0, played) }));
    const step = placeChancesByCards(
      partialSeats,
      answers.length - played,
      answers,
      seededShowdownChanceRandom(round.round_code, played),
    );
    history.push(step.first);
  }

  return { seats, answers, history, displayNames };
}

export function ShowdownBoard({
  title,
  seats,
  chances,
  secondChances,
  before,
  beforeSecond,
  said,
  cardsRemain,
  pureLuckPose = "idle",
}: {
  title: string;
  seats: Seat[];
  chances: number[];
  secondChances: number[];
  before: number[] | null;
  beforeSecond: number[] | null;
  said: number[] | null;
  cardsRemain: boolean;
  pureLuckPose?: PureLuckPose;
}) {
  const rows = standingsByCards(seats);
  const showSecond = cardsRemain && seats.length >= 3;
  const hasPlayedCards = seats.some((seat) => seat.misses.length > 0);
  const percentages = cardsRemain ? boardChances(chances) : [];
  const beforePercentages = cardsRemain && before ? boardChances(before) : null;
  const secondPercentages = showSecond ? boardChances(secondChances) : [];
  const beforeSecondPercentages = showSecond && beforeSecond ? boardChances(beforeSecond) : null;
  return (
    <div className={`${SHOWDOWN_PANEL} space-y-2`} data-testid="showdown-board">
      <div className="flex items-center justify-between">
        <p className="text-sm font-black uppercase tracking-wide text-text-secondary">{title}</p>
      </div>
      <table className="w-full table-fixed text-sm sm:text-base tabular-nums">
        <colgroup>
          <col />
          {said && <col className="w-[56px] sm:w-20" />}
          <col className="w-[56px] sm:w-20" />
          {cardsRemain && <col className="w-[62px] sm:w-20" />}
          {showSecond && <col className="w-[62px] sm:w-20" />}
        </colgroup>
        <thead>
          <tr className="text-left text-xs font-bold uppercase text-text-secondary">
            <th className="py-1 pr-1 whitespace-nowrap">Player</th>
            {said && <th className="py-1 pl-1 text-right">Said</th>}
            <th className="py-1 pl-1 text-right">Cards</th>
            {cardsRemain && (
              <th className="py-1 pl-1 text-right">
                {showSecond ? (
                  <>
                    Chance
                    <br />
                    1st
                  </>
                ) : (
                  "Chance"
                )}
              </th>
            )}
            {showSecond && (
              <th className="py-1 pl-1 text-right" data-testid="showdown-second-header">
                Chance
                <br />
                2nd
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const change = beforePercentages ? percentages[row.seat] - beforePercentages[row.seat] : 0;
            const secondChange = beforeSecondPercentages
              ? (secondPercentages[row.seat] ?? 0) - (beforeSecondPercentages[row.seat] ?? 0)
              : 0;
            return (
              <tr key={row.seat} className="border-t border-surface-border align-top">
                <td
                  style={{ overflowWrap: "anywhere" }}
                  className={`py-1.5 pr-1 font-black ${row.isLuck ? "text-text-secondary" : "text-text-primary"}`}
                >
                  {row.isLuck ? (
                    <span className="inline-flex items-center gap-1.5">
                      <PureLuckFace pose={pureLuckPose} size={22} />
                      <span>{row.name}</span>
                    </span>
                  ) : (
                    row.name
                  )}
                </td>
                {said && (
                  <td className="py-1.5 pl-1 text-right whitespace-nowrap">
                    {said[row.seat]}%
                    <span className="block text-xs font-normal text-text-secondary">
                      <span className="whitespace-nowrap">off by {row.last}</span>
                    </span>
                  </td>
                )}
                <td className="py-1.5 pl-1 text-right font-bold whitespace-nowrap">
                  {row.cardsWon} won
                  {hasPlayedCards && (
                    <span className="block text-xs font-normal text-text-secondary whitespace-nowrap">
                      miss {row.totalMiss}
                    </span>
                  )}
                </td>
                {cardsRemain && (
                  <td className="py-1.5 pl-1 text-right whitespace-nowrap">
                    {percentages[row.seat]}%
                    {beforePercentages && (
                      <>
                        {" "}
                        <span
                          className="text-[11px] sm:text-xs font-normal text-text-primary"
                          data-testid={`showdown-chance-change-${row.seat}`}
                        >
                          {formatSignedChange(change)}
                        </span>
                      </>
                    )}
                  </td>
                )}
                {showSecond && (
                  <td className="py-1.5 pl-1 text-right whitespace-nowrap" data-testid={`showdown-second-${row.seat}`}>
                    {secondPercentages[row.seat] ?? 0}%
                    {beforeSecondPercentages && (
                      <>
                        {" "}
                        <span
                          className="text-[11px] sm:text-xs font-normal text-text-primary"
                          data-testid={`showdown-second-change-${row.seat}`}
                        >
                          {formatSignedChange(secondChange)}
                        </span>
                      </>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {hasPlayedCards && (
        <p className="border-t border-surface-border pt-2 text-xs text-text-secondary" data-testid="showdown-miss-rule">
          {SHOWDOWN_MISS_RULE_LINE}
        </p>
      )}
    </div>
  );
}

/** The rule a finished round was won by, then what this round needs explained (#16138). */
export function ShowdownResultRules({ standings, winners }: { standings: CardStanding[]; winners: CardStanding[] }) {
  const tiebreak = finalTiebreakNote(standings, winners);
  const shared = sharedCardNote(standings);
  return (
    <>
      <p className="text-base text-text-primary" data-testid="showdown-rule-line">
        {SHOWDOWN_CARD_RULE_LINE}
      </p>
      {tiebreak && (
        <p className="break-words text-base font-semibold text-text-primary" data-testid="showdown-tiebreak-note">
          {tiebreak}
        </p>
      )}
      {shared && (
        <p className="text-base font-semibold text-text-primary" data-testid="showdown-shared-card-note">
          {shared}
        </p>
      )}
    </>
  );
}

/** Build unsmoothed per-seat win-chance series starting before card 1 through every played card. */
export function buildShowdownChanceSeries(history: number[][], seats: Seat[]): ChartSeries[] {
  if (history.length <= 1 || seats.length === 0) return [];
  const ordered = standingsByCards(seats);
  return ordered.map((row) => {
    const seat = seats[row.seat];
    return {
      name: seat.name,
      values: history.map((snap) => snap[row.seat] ?? 0),
      color: seat.isLuck ? SHOWDOWN_HOUSE_LINE : SHOWDOWN_LINES[row.seat % SHOWDOWN_LINES.length],
      dashed: seat.isLuck,
    };
  });
}

export function ShowdownChanceChart({ series }: { series: ChartSeries[] }) {
  if (series.length === 0) return null;
  const len = series[0].values.length;
  return (
    <div data-testid="showdown-end-chart">
      <LineChart
        title="Chance of winning, card by card"
        note="Our estimate before card 1 and after each card."
        series={series}
        yMax={100}
        yLabel={(v) => `${Math.round(v)}%`}
        roundAt={0}
        xTicks={len >= 11 ? [0, 5, len - 1] : undefined}
        xLabel={(i) => (i === 0 ? "start" : `card ${i}`)}
      />
    </div>
  );
}

export function ShowdownSharedResult({
  round,
  seatToken,
  onRefresh,
  refreshing = false,
  onOpenRound,
  onStartFresh,
}: {
  round: ShowdownSubmittedRoundView;
  seatToken: string;
  onRefresh?: () => Promise<void> | void;
  refreshing?: boolean;
  onOpenRound?: (roundCode: string) => void;
  onStartFresh?: () => void;
}) {
  const appRouter = useContext(AppRouterContext);
  const [shareState, setShareState] = useState<"idle" | "copied" | "manual">("idle");
  const [rematchBusy, setRematchBusy] = useState(false);
  const [rematchError, setRematchError] = useState<string | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);

  const computed = useMemo(() => buildServerRoundState(round), [round]);
  const { seats, history, displayNames } = computed;

  const finalRows = standingsByCards(seats);
  const won = winnersByCards(seats);
  const topCardsWon = seats.length > 0 ? Math.max(...cardsWonBySeat(seats)) : 0;
  const luckStanding = finalRows.find((r) => r.isLuck) ?? null;
  const luckTookMostCards = luckStanding !== null && luckStanding.cardsWon === topCardsWon;
  const bestHumans = bestHumanByCards(seats);
  const waitingForFriend = round.seats.length < 2;
  const viewerSeatIdx =
    typeof round.viewer_seat === "number" && round.viewer_seat > 0
      ? round.seats.findIndex((s) => s.seat_number === round.viewer_seat)
      : -1;
  const viewerDidPlay = viewerSeatIdx >= 0 || seatToken.trim().length > 0;
  const playerRowForLuck =
    viewerSeatIdx >= 0
      ? finalRows.find((r) => r.seat === viewerSeatIdx) ?? bestHumans[0] ?? null
      : bestHumans[0] ?? null;
  const finalLuckPose: PureLuckPose =
    viewerDidPlay && luckStanding && playerRowForLuck
      ? showdownLuckResultPose(playerRowForLuck, luckStanding)
      : "idle";

  const shareUrl = useMemo(() => {
    const path = round.share_path || `/guess/showdown/r/${round.round_code}`;
    return buildOutgoingShareUrl({
      path,
      surface: "game",
      contentType: "game",
      itemId: round.round_code,
    });
  }, [round.round_code, round.share_path]);

  const chanceSeries = useMemo<ChartSeries[]>(
    () => buildShowdownChanceSeries(history, seats),
    [history, seats],
  );

  const handleSendToFriend = useCallback(async () => {
    const canNativeShare =
      typeof navigator !== "undefined" &&
      typeof navigator.share === "function" &&
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(pointer: coarse)").matches;
    if (canNativeShare) {
      try {
        await navigator.share({
          url: shareUrl,
          title: "Oddly Fun Showdown",
          text: "Play the same ten Showdown cards against me.",
        });
        setShareState("copied");
        return;
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
      }
    }
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(shareUrl);
        setShareState("copied");
        return;
      } catch {
        // Fall through to inline copyable link.
      }
    }
    setShareState("manual");
  }, [shareUrl]);

  const handleCheckFriend = useCallback(async () => {
    if (!onRefresh) return;
    setRefreshError(null);
    try {
      await onRefresh();
    } catch (err) {
      setRefreshError(
        err instanceof Error && err.message
          ? err.message
          : "Could not check for a friend's score right now. Try again.",
      );
    }
  }, [onRefresh]);

  const openRoundByUrl = useCallback(
    (roundCode: string, sharePath?: string | null) => {
      const targetPath = sharePath || `/guess/showdown/r/${roundCode}`;
      if (appRouter) {
        appRouter.push(targetPath);
        return;
      }
      if (onOpenRound) {
        onOpenRound(roundCode);
        return;
      }
      if (typeof window !== "undefined") {
        window.location.assign(targetPath);
      }
    },
    [appRouter, onOpenRound],
  );

  const handleRematch = useCallback(async () => {
    setRematchError(null);
    if (round.rematch_round_code) {
      openRoundByUrl(round.rematch_round_code);
      return;
    }
    setRematchBusy(true);
    try {
      const next = await createShowdownRematch(round.round_code, seatToken, loadCardsSeenHere());
      openRoundByUrl(next.round_code, next.share_path);
    } catch (err) {
      setRematchError(
        readerSafeRoundActionError(err, "Could not start a rematch right now. Try again."),
      );
    } finally {
      setRematchBusy(false);
    }
  }, [openRoundByUrl, round.rematch_round_code, round.round_code, seatToken]);

  return (
    <>
      {waitingForFriend && (
        <div
          className={`${SHOWDOWN_PANEL} space-y-2 border-text-primary`}
          data-testid="showdown-waiting-friend"
          role="status"
        >
          <p className="text-base font-black text-text-primary">Waiting for your friend to play.</p>
          <p className="text-sm text-text-secondary">
            Send the link below so they play the same ten cards.
          </p>
        </div>
      )}

      <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-final">
        <h2 className="text-2xl font-black leading-tight text-text-primary">
          {won.map((w) => w.name).join(" and ")} {won.length > 1 ? "tie" : "wins"} with {won[0]?.cardsWon ?? 0} of{" "}
          {SHOWDOWN_CARDS} cards
        </h2>
        <ShowdownResultRules standings={finalRows} winners={won} />

        {luckTookMostCards && (
          <div className="space-y-1.5 rounded-2xl border border-surface-border bg-surface-elevated p-3">
            <p className="text-sm font-bold text-text-primary" data-testid="showdown-luck-won-note">
              {won.length === 1 && won[0].isLuck
                ? `${PURE_LUCK} took the most cards with random guesses from 0 to 100.`
                : won.some((w) => w.isLuck)
                  ? `${PURE_LUCK} tied for first with random guesses from 0 to 100.`
                  : `${PURE_LUCK} matched the top card count with random guesses from 0 to 100, and ${won.map((w) => w.name).join(" and ")} won the total-miss tiebreak.`}
            </p>
            <p className="text-sm text-text-secondary" data-testid="showdown-luck-guesses">
              {PURE_LUCK}&apos;s guesses: {round.luck_guesses.slice(0, SHOWDOWN_CARDS).map((g) => `${g}%`).join(", ")}
            </p>
            {bestHumans.length > 0 && (
              <p className="text-sm font-bold text-text-primary" data-testid="showdown-best-person">
                Best person: {bestHumans.map((h) => h.name).join(" and ")} ({bestHumans[0].cardsWon}{" "}
                {bestHumans[0].cardsWon === 1 ? "card" : "cards"}, miss {bestHumans[0].totalMiss})
              </p>
            )}
          </div>
        )}

        {round.seats_remaining > 0 && (
          <div className="space-y-2">
            <button
              type="button"
              className={waitingForFriend ? SHOWDOWN_PRIMARY : `${SHOWDOWN_QUIET} w-full`}
              onClick={() => void handleSendToFriend()}
              data-testid="showdown-send-friend"
            >
              Send to a friend
            </button>
            {shareState === "copied" && (
              <p className="text-center text-sm font-bold text-text-primary" data-testid="showdown-share-copied">
                Link copied
              </p>
            )}
            {shareState !== "idle" && (
              <p
                className="break-all rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-mono text-text-primary"
                data-testid="showdown-share-link"
              >
                {shareUrl}
              </p>
            )}
          </div>
        )}

        {onRefresh && round.seats_remaining > 0 && (
          <div className="space-y-2">
            <button
              type="button"
              className={`${SHOWDOWN_QUIET} w-full`}
              onClick={() => void handleCheckFriend()}
              disabled={refreshing}
              data-testid="showdown-check-friend"
            >
              {refreshing ? "Refreshing..." : "Refresh results"}
            </button>
            {refreshError && (
              <p role="status" className="text-sm font-semibold text-accent-danger break-words [overflow-wrap:anywhere]" data-testid="showdown-check-error">
                {refreshError}
              </p>
            )}
          </div>
        )}

        {!waitingForFriend && (
          <div className="space-y-2">
            <button
              type="button"
              className={SHOWDOWN_PRIMARY}
              onClick={() => void handleRematch()}
              disabled={rematchBusy}
              data-testid="showdown-rematch"
            >
              {rematchBusy ? "Starting rematch..." : round.rematch_round_code ? "Open rematch" : "Rematch"}
            </button>
            {rematchError && (
              <p role="status" className="text-sm font-semibold text-accent-danger" data-testid="showdown-rematch-error">
                {rematchError}
              </p>
            )}
          </div>
        )}

        {onStartFresh ? (
          <button type="button" className={`${SHOWDOWN_QUIET} w-full`} onClick={onStartFresh} data-testid="showdown-change">
            Start a fresh Showdown
          </button>
        ) : (
          <Link
            href="/guess/showdown"
            className={`${SHOWDOWN_QUIET} flex w-full items-center justify-center`}
            data-testid="showdown-new-round-link"
          >
            Start a fresh Showdown
          </Link>
        )}
      </div>

      <ShowdownBoard
        title={round.seats_remaining > 0 ? "Current standings" : "Final standings"}
        seats={seats}
        chances={history[history.length - 1] ?? []}
        secondChances={[]}
        before={null}
        beforeSecond={null}
        said={null}
        cardsRemain={false}
        pureLuckPose={finalLuckPose}
      />

      <ShowdownChanceChart series={chanceSeries} />

      <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-card-breakdown">
        <p className="text-sm font-black uppercase tracking-wide text-text-secondary">Card by card</p>
        <div className="space-y-2.5">
          {round.cards.map((card, cardIdx) => {
            const ans = card.answer;
            const misses = [
              ...round.seats.map((s) => Math.abs(s.guesses[cardIdx] - ans)),
              Math.abs((round.luck_guesses[cardIdx] ?? 50) - ans),
            ];
            const bestMiss = Math.min(...misses);
            return (
              <div key={card.id} className="border-t border-surface-border pt-2.5 text-sm">
                <div className="flex items-baseline justify-between gap-2">
                  <p className="font-bold text-text-primary">
                    {cardIdx + 1}. {card.prompt}
                  </p>
                  <span className="shrink-0 font-black tabular-nums text-text-primary">{ans}%</span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-text-secondary">
                  {round.seats.map((s, seatIdx) => {
                    const g = s.guesses[cardIdx];
                    const miss = Math.abs(g - ans);
                    const wonCard = miss === bestMiss;
                    return (
                      <span key={s.seat_number} className={wonCard ? "font-bold text-text-primary" : ""}>
                        {displayNames[seatIdx]}: {g}% (off {miss})
                      </span>
                    );
                  })}
                  <span className={Math.abs((round.luck_guesses[cardIdx] ?? 50) - ans) === bestMiss ? "font-bold text-text-primary" : ""}>
                    {PURE_LUCK}: {round.luck_guesses[cardIdx] ?? 50}% (off{" "}
                    {Math.abs((round.luck_guesses[cardIdx] ?? 50) - ans)})
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </>
  );
}
