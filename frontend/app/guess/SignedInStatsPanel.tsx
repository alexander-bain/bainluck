"use client";

import { useState } from "react";

import { preloadFirebaseAuth } from "@/lib/firebase";
import {
  trackGuessSignInGateShown,
  trackGuessSignInGateTap,
} from "@/lib/guess/analytics";
import type { GuessTopicStats, GuessUserStatsResponse, ScoreCurve } from "@/lib/guess/api";

import { summarizeScoreCurve } from "./ScoreCurveCard";
import SignInProviderButtons from "./SignInProviderButtons";

const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
const PRIMARY =
  "min-h-[48px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
const TILE = "rounded-2xl border border-surface-border bg-surface-elevated px-2.5 py-2";
const QUIET =
  "min-h-[44px] rounded-2xl border border-surface-border bg-surface-elevated px-3.5 text-sm font-bold text-text-primary transition-transform active:scale-95";
export const STATS_PANEL_HEIGHT_CLASS = "h-[292px] flex flex-col justify-between";
export const MAX_DISPLAYED_TOPICS = 3;

const SHORT_MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;

export function formatStatDayLabel(isoDay: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDay.trim());
  if (!m) return isoDay;
  const monthIdx = Number(m[2]) - 1;
  const dayNum = Number(m[3]);
  if (monthIdx < 0 || monthIdx > 11 || dayNum < 1 || dayNum > 31) return isoDay;
  return `${SHORT_MONTHS[monthIdx]} ${dayNum}`;
}

export function formatAverageScore(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "--";
  return String(Math.round(value));
}

export const MIN_TOPIC_SAMPLE_CARDS = 5;

export function sortTopicAccuracy(
  accuracyByTopic: Record<string, GuessTopicStats>,
): Array<[string, GuessTopicStats]> {
  return Object.entries(accuracyByTopic)
    .filter(([, row]) => Boolean(row) && row.cards > 0)
    .sort(([topicA, a], [topicB, b]) => {
      const aUnderMin = a.cards < MIN_TOPIC_SAMPLE_CARDS ? 1 : 0;
      const bUnderMin = b.cards < MIN_TOPIC_SAMPLE_CARDS ? 1 : 0;
      if (aUnderMin !== bUnderMin) return aUnderMin - bUnderMin;
      if (b.accuracy !== a.accuracy) return b.accuracy - a.accuracy;
      if (b.cards !== a.cards) return b.cards - a.cards;
      return topicA.localeCompare(topicB);
    });
}

export function selectTopTopicRows(
  accuracyByTopic: Record<string, GuessTopicStats>,
  limit = MAX_DISPLAYED_TOPICS,
): Array<[string, GuessTopicStats]> {
  const valid = Object.entries(accuracyByTopic).filter(([, row]) => Boolean(row) && row.cards > 0);
  const byMostCards = [...valid].sort(([topicA, a], [topicB, b]) => {
    if (b.cards !== a.cards) return b.cards - a.cards;
    if (b.accuracy !== a.accuracy) return b.accuracy - a.accuracy;
    return topicA.localeCompare(topicB);
  });
  return byMostCards
    .slice(0, limit)
    .sort(([topicA, a], [topicB, b]) => {
      const aUnderMin = a.cards < MIN_TOPIC_SAMPLE_CARDS ? 1 : 0;
      const bUnderMin = b.cards < MIN_TOPIC_SAMPLE_CARDS ? 1 : 0;
      if (aUnderMin !== bUnderMin) return aUnderMin - bUnderMin;
      if (b.accuracy !== a.accuracy) return b.accuracy - a.accuracy;
      if (b.cards !== a.cards) return b.cards - a.cards;
      return topicA.localeCompare(topicB);
    });
}

export function formatTodayRankLabel(
  scoreCurve: ScoreCurve | null | undefined,
  playerScore: number | null | undefined,
  excludedOwnScore?: number | null,
): string {
  if (playerScore === null || playerScore === undefined || !Number.isFinite(playerScore)) {
    return "--";
  }
  const summary = summarizeScoreCurve(scoreCurve, playerScore, excludedOwnScore);
  if (!summary || summary.source !== "players") return "--";
  if (summary.beatPercent >= 50) {
    return `Top ${Math.max(1, 100 - summary.beatPercent)}%`;
  }
  return `Beat ${summary.beatPercent}%`;
}

export function statsLeadFinding(
  stats: GuessUserStatsResponse,
  topics: Array<[string, GuessTopicStats]>,
  sparseSample: boolean,
): string {
  if (stats.pure_luck_lead && stats.pure_luck_lead.total_days > 0) {
    const { topic, beat_days: beatDays, total_days: totalDays } = stats.pure_luck_lead;
    const dayWord = totalDays === 1 ? "day" : "days";
    return `You have beaten Pure Luck on ${topic} ${beatDays} ${dayWord} out of ${totalDays}.`;
  }
  if (stats.days_played <= 0 || topics.length === 0) {
    return "Play a full day of cards to see accuracy by topic.";
  }
  const [bestTopic, bestRow] = topics[0];
  const pct = Math.round(bestRow.accuracy * 100);
  if (sparseSample || bestRow.cards < MIN_TOPIC_SAMPLE_CARDS) {
    return `Early lead on ${bestTopic} at ${pct}% (${bestRow.hits} of ${bestRow.cards}).`;
  }
  return `Strongest on ${bestTopic} at ${pct}% (${bestRow.hits} of ${bestRow.cards}).`;
}

export interface SignedOutOverTimeAskProps {
  visible: boolean;
  dayPossessive: string;
  authError: string | null;
  onApple: () => void;
  onGoogle: () => void;
}

export interface SignedInStatsPanelProps {
  isAuthenticated: boolean;
  authLoading?: boolean;
  rememberedSignedIn?: boolean;
  statsDisabled?: boolean;
  stats: GuessUserStatsResponse | null;
  loading: boolean;
  error: string | null;
  todayRankLabel?: string | null;
  onRetry?: () => void;
  signedOutAsk?: SignedOutOverTimeAskProps;
}

export default function SignedInStatsPanel({
  isAuthenticated,
  authLoading = false,
  rememberedSignedIn = false,
  statsDisabled = false,
  stats,
  loading,
  error,
  todayRankLabel = "--",
  onRetry,
  signedOutAsk,
}: SignedInStatsPanelProps) {
  const [choicesOpen, setChoicesOpen] = useState(false);

  if (!isAuthenticated) {
    if (authLoading && !statsDisabled && rememberedSignedIn) {
      return (
        <section className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`} data-testid="signed-in-stats-loading">
          <div className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <h2 className="text-base font-black text-text-primary">You, over time</h2>
              <span className="text-xs font-bold text-text-secondary">Loading…</span>
            </div>
            <p className="text-sm text-text-secondary">Checking your account and recent days.</p>
            <div className="space-y-2.5 pt-1" aria-hidden="true">
              <div className="h-3 w-4/5 rounded-full bg-surface-elevated" />
              <div className="h-3 w-3/5 rounded-full bg-surface-elevated" />
              <div className="h-3 w-2/3 rounded-full bg-surface-elevated" />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2" aria-hidden="true">
            <div className={`${TILE} h-[52px]`} />
            <div className={`${TILE} h-[52px]`} />
            <div className={`${TILE} h-[52px]`} />
          </div>
        </section>
      );
    }
    if (!signedOutAsk || !signedOutAsk.visible) return null;
    return (
      <section className={`${PANEL} space-y-3`} data-testid="results-sign-in-ask">
        <div className="space-y-2">
          <h2 className="text-base font-black text-text-primary">You, over time</h2>
          <p className="text-sm font-bold text-text-primary" data-testid="results-sign-in-profile-line">
            Add {signedOutAsk.dayPossessive} answers to your profile. Free.
          </p>
          <p className="text-xs text-text-secondary">
            Keep your Daily streak, best score, and accuracy by topic.
          </p>
        </div>
        {!choicesOpen ? (
          <button
            type="button"
            className={PRIMARY}
            data-testid="results-sign-in-button"
            onClick={() => {
              void preloadFirebaseAuth().catch(() => {});
              setChoicesOpen(true);
              trackGuessSignInGateShown({ game: "daily" });
            }}
          >
            Sign in
          </button>
        ) : (
          <SignInProviderButtons
            testIdPrefix="results-sign-in"
            errorText={signedOutAsk.authError}
            onApple={() => {
              trackGuessSignInGateTap({ game: "daily", action: "apple" });
              signedOutAsk.onApple();
            }}
            onGoogle={() => {
              trackGuessSignInGateTap({ game: "daily", action: "google" });
              signedOutAsk.onGoogle();
            }}
          />
        )}
      </section>
    );
  }

  if (statsDisabled) return null;

  if (loading && !stats && !error) {
    return (
      <section className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`} data-testid="signed-in-stats-loading">
        <div className="space-y-3">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-base font-black text-text-primary">You, over time</h2>
            <span className="text-xs font-bold text-text-secondary">Loading…</span>
          </div>
          <p className="text-sm text-text-secondary">Reading your record across recent days.</p>
          <div className="space-y-2.5 pt-1" aria-hidden="true">
            <div className="h-3 w-4/5 rounded-full bg-surface-elevated" />
            <div className="h-3 w-3/5 rounded-full bg-surface-elevated" />
            <div className="h-3 w-2/3 rounded-full bg-surface-elevated" />
          </div>
        </div>
        <div className="grid grid-cols-3 gap-2" aria-hidden="true">
          <div className={`${TILE} h-[52px]`} />
          <div className={`${TILE} h-[52px]`} />
          <div className={`${TILE} h-[52px]`} />
        </div>
      </section>
    );
  }

  if (error || (stats && !stats.available)) {
    return (
      <section
        role={error ? "alert" : "status"}
        className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`}
        data-testid="signed-in-stats-unavailable"
      >
        <div className="space-y-2">
          <h2 className="text-base font-black text-text-primary">You, over time</h2>
          <p className="text-sm text-text-secondary">
            {error || "Could not load your saved stats right now."}
          </p>
        </div>
        {onRetry ? (
          <button
            type="button"
            className={QUIET}
            onClick={onRetry}
            data-testid="signed-in-stats-retry"
          >
            Try again
          </button>
        ) : (
          <div />
        )}
      </section>
    );
  }

  if (!stats) {
    return (
      <section className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`} data-testid="signed-in-stats-loading">
        <div className="space-y-2">
          <h2 className="text-base font-black text-text-primary">You, over time</h2>
          <p className="text-sm text-text-secondary">Reading your record across recent days.</p>
        </div>
        <div className="grid grid-cols-3 gap-2" aria-hidden="true">
          <div className={`${TILE} h-[52px]`} />
          <div className={`${TILE} h-[52px]`} />
          <div className={`${TILE} h-[52px]`} />
        </div>
      </section>
    );
  }

  if (stats.days_played <= 0) {
    return (
      <section className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`} data-testid="signed-in-stats-empty">
        <div className="space-y-2">
          <h2 className="text-base font-black text-text-primary">You, over time</h2>
          <p className="text-sm text-text-secondary">
            Your Daily stats appear after your first finished day.
          </p>
        </div>
        <div className="grid grid-cols-3 gap-2">
          <div className={TILE}>
            <div className="text-[11px] font-bold uppercase tracking-wide text-text-secondary">Best</div>
            <div className="mt-0.5 text-base font-black tabular-nums text-text-primary">--</div>
          </div>
          <div className={TILE}>
            <div className="text-[11px] font-bold uppercase tracking-wide text-text-secondary">Average</div>
            <div className="mt-0.5 text-base font-black tabular-nums text-text-primary">--</div>
          </div>
          <div className={TILE}>
            <div className="text-[11px] font-bold uppercase tracking-wide text-text-secondary">Today</div>
            <div className="mt-0.5 text-base font-black tabular-nums text-text-primary">
              {todayRankLabel ?? "--"}
            </div>
          </div>
        </div>
      </section>
    );
  }

  const allTopics = sortTopicAccuracy(stats.accuracy_by_topic ?? {});
  const displayedTopics = selectTopTopicRows(stats.accuracy_by_topic ?? {}, MAX_DISPLAYED_TOPICS);
  const totalAnsweredCards = allTopics.reduce((sum, [, row]) => sum + row.cards, 0);
  const sparseSample = stats.days_played === 1 || totalAnsweredCards < 15;
  const finding = statsLeadFinding(stats, allTopics, sparseSample);
  const sliderBias = stats.slider_bias ?? null;
  const friendRecord = stats.friend_record ?? null;
  const hasInsightLine = Boolean(sliderBias || friendRecord);

  return (
    <section className={`${PANEL} ${STATS_PANEL_HEIGHT_CLASS}`} data-testid="signed-in-stats">
      <div className="space-y-2">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-base font-black text-text-primary" data-testid="stats-days-played">
            You, over {stats.days_played} {stats.days_played === 1 ? "day" : "days"}
          </h2>
          <span
            className={`text-xs font-bold ${
              stats.current_streak > 0 ? "text-kit-accent" : "text-text-secondary"
            }`}
            data-testid="stats-current-streak"
          >
            {stats.current_streak}-day streak
          </span>
        </div>

        <p className="line-clamp-2 text-sm font-bold leading-snug text-text-primary" data-testid="stats-finding">
          {finding}
        </p>

        {sparseSample && displayedTopics.length > 0 && !stats.pure_luck_lead && (
          <p className="text-xs text-text-secondary" data-testid="stats-sparse-note">
            Early read from {stats.days_played} {stats.days_played === 1 ? "day" : "days"} played.
          </p>
        )}

        <div data-testid="stats-topics-section">
          {displayedTopics.length === 0 ? (
            <p className="text-sm text-text-secondary" data-testid="stats-topics-empty">
              Play a full day of cards to see accuracy by topic.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {displayedTopics.map(([topic, row]) => {
                const pct = Math.round(row.accuracy * 100);
                const allPct =
                  row.all_accuracy !== null &&
                  row.all_accuracy !== undefined &&
                  Number.isFinite(row.all_accuracy)
                    ? Math.round(row.all_accuracy * 100)
                    : null;
                const barClass =
                  allPct === null
                    ? "bg-text-primary"
                    : pct >= allPct
                      ? "bg-kit-accent"
                      : "bg-kit-warn";
                return (
                  <li
                    key={topic}
                    className="grid grid-cols-[minmax(0,4.5rem)_1fr_auto] items-center gap-2"
                    data-testid={`stats-topic-${topic}`}
                  >
                    <span className="truncate text-xs font-bold text-text-primary">{topic}</span>
                    <div className="h-2.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                      <div
                        className={`h-full rounded-full ${barClass}`}
                        style={{ width: `${pct > 0 ? Math.max(4, Math.min(100, pct)) : 0}%` }}
                      />
                    </div>
                    <span className="shrink-0 whitespace-nowrap text-xs tabular-nums text-text-secondary">
                      <span className="font-bold text-text-primary">{pct}%</span>
                      {allPct !== null ? ` · all ${allPct}%` : ` (${row.hits} of ${row.cards})`}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {hasInsightLine && (
          <p className="line-clamp-2 shrink-0 text-xs leading-snug text-text-secondary" data-testid="stats-insight-line">
            {sliderBias ? (
              <>
                On {sliderBias.topic} your sliders run{" "}
                <span className="font-bold text-text-primary">
                  {sliderBias.rounded_points}{" "}
                  {sliderBias.rounded_points === 1 ? "point" : "points"} {sliderBias.direction}
                </span>
                .
              </>
            ) : null}
            {sliderBias && friendRecord ? " " : null}
            {friendRecord ? (
              friendRecord.wins > 0 ? (
                <>
                  You have beaten {friendRecord.nickname} {friendRecord.wins}{" "}
                  {friendRecord.wins === 1 ? "game" : "games"} out of {friendRecord.games}.
                </>
              ) : (
                <>
                  Played {friendRecord.nickname} {friendRecord.games} games (0 wins yet).
                </>
              )
            ) : null}
          </p>
        )}
      </div>

      <div className="grid grid-cols-3 gap-2 pt-2">
        <div className={TILE}>
          <div className="text-base font-black tabular-nums text-text-primary" data-testid="stats-best-score">
            {stats.best_score ?? "--"}
          </div>
          <div className="mt-0.5 text-[11px] font-bold uppercase tracking-wide text-text-secondary">
            Best
          </div>
        </div>
        <div className={TILE}>
          <div className="text-base font-black tabular-nums text-text-primary" data-testid="stats-average-score">
            {formatAverageScore(stats.average_score)}
          </div>
          <div className="mt-0.5 text-[11px] font-bold uppercase tracking-wide text-text-secondary">
            Average
          </div>
        </div>
        <div className={TILE}>
          <div className="text-base font-black tabular-nums text-text-primary" data-testid="stats-today-rank">
            {todayRankLabel ?? "--"}
          </div>
          <div className="mt-0.5 text-[11px] font-bold uppercase tracking-wide text-text-secondary">
            Today
          </div>
        </div>
      </div>
    </section>
  );
}
