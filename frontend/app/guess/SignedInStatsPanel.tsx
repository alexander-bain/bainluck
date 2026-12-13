"use client";

import { useState } from "react";

import type { GuessTopicStats, GuessUserStatsResponse } from "@/lib/guess/api";

const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";
const TILE = "rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2";
const QUIET =
  "min-h-[44px] rounded-2xl border border-surface-border bg-surface-elevated px-3.5 text-sm font-bold text-text-primary transition-transform active:scale-95";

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
  const rounded = Math.round(value * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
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

export interface SignedInStatsPanelProps {
  isAuthenticated: boolean;
  stats: GuessUserStatsResponse | null;
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
}

export default function SignedInStatsPanel({
  isAuthenticated,
  stats,
  loading,
  error,
  onRetry,
}: SignedInStatsPanelProps) {
  const [showAllRecent, setShowAllRecent] = useState(false);

  if (!isAuthenticated) return null;

  if (loading && !stats && !error) {
    return (
      <section className={`${PANEL} space-y-2`} data-testid="signed-in-stats-loading">
        <h2 className="text-base font-black text-text-primary">Your Daily stats</h2>
        <p className="text-sm text-text-secondary">Loading your Daily stats…</p>
      </section>
    );
  }

  if (error || (stats && !stats.available)) {
    return (
      <section className={`${PANEL} space-y-2`} data-testid="signed-in-stats-unavailable">
        <h2 className="text-base font-black text-text-primary">Your Daily stats</h2>
        <p className="text-sm text-text-secondary">
          {error || "Could not load your saved stats right now."}
        </p>
        {onRetry && (
          <button
            type="button"
            className={QUIET}
            onClick={onRetry}
            data-testid="signed-in-stats-retry"
          >
            Try again
          </button>
        )}
      </section>
    );
  }

  if (!stats) return null;

  if (stats.days_played <= 0) {
    return (
      <section className={`${PANEL} space-y-2`} data-testid="signed-in-stats-empty">
        <h2 className="text-base font-black text-text-primary">Your Daily stats</h2>
        <p className="text-sm text-text-secondary">
          Your Daily stats appear after your first finished day.
        </p>
      </section>
    );
  }

  const topics = sortTopicAccuracy(stats.accuracy_by_topic ?? {});
  const totalAnsweredCards = topics.reduce((sum, [, row]) => sum + row.cards, 0);
  const sparseSample = stats.days_played === 1 || totalAnsweredCards < 15;
  const recentPlays = stats.recent_plays ?? [];
  const visibleRecent = showAllRecent ? recentPlays : recentPlays.slice(0, 5);

  return (
    <section className={`${PANEL} space-y-4`} data-testid="signed-in-stats">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-black text-text-primary">Your Daily stats</h2>
        <span className="text-xs font-bold text-text-secondary" data-testid="stats-days-played">
          {stats.days_played} {stats.days_played === 1 ? "day" : "days"} played
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        <div className={TILE}>
          <div className="text-xs font-bold uppercase tracking-wide text-text-secondary">
            Streak
          </div>
          <div className="mt-0.5 text-lg font-black tabular-nums text-text-primary" data-testid="stats-current-streak">
            {stats.current_streak} {stats.current_streak === 1 ? "day" : "days"}
          </div>
        </div>
        <div className={TILE}>
          <div className="text-xs font-bold uppercase tracking-wide text-text-secondary">
            Best streak
          </div>
          <div className="mt-0.5 text-lg font-black tabular-nums text-text-primary" data-testid="stats-best-streak">
            {stats.best_streak} {stats.best_streak === 1 ? "day" : "days"}
          </div>
        </div>
        <div className={TILE}>
          <div className="text-xs font-bold uppercase tracking-wide text-text-secondary">
            Best score
          </div>
          <div className="mt-0.5 text-lg font-black tabular-nums text-text-primary" data-testid="stats-best-score">
            {stats.best_score ?? "--"}
          </div>
        </div>
        <div className={TILE}>
          <div className="text-xs font-bold uppercase tracking-wide text-text-secondary">
            Average
          </div>
          <div className="mt-0.5 text-lg font-black tabular-nums text-text-primary" data-testid="stats-average-score">
            {formatAverageScore(stats.average_score)}
          </div>
        </div>
      </div>

      <div className="space-y-2" data-testid="stats-topics-section">
        <h3 className="text-xs font-black uppercase tracking-wide text-text-secondary">
          What you are good at
        </h3>
        {topics.length === 0 ? (
          <p className="text-sm text-text-secondary" data-testid="stats-topics-empty">
            Play a full day of cards to see accuracy by topic.
          </p>
        ) : (
          <>
            {sparseSample && (
              <p className="text-xs text-text-secondary" data-testid="stats-sparse-note">
                Early read from {stats.days_played} {stats.days_played === 1 ? "day" : "days"} played. More days sharpen each topic.
              </p>
            )}
            <ul className="space-y-1.5">
              {topics.map(([topic, row]) => {
                const pct = Math.round(row.accuracy * 100);
                return (
                  <li
                    key={topic}
                    className="flex items-center justify-between gap-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
                    data-testid={`stats-topic-${topic}`}
                  >
                    <span className="min-w-0 break-words text-sm font-bold text-text-primary">
                      {topic}
                    </span>
                    <span className="shrink-0 whitespace-nowrap text-sm tabular-nums text-text-secondary">
                      <span className="font-black text-text-primary">{pct}%</span>{" "}
                      ({row.hits} of {row.cards})
                    </span>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </div>

      {recentPlays.length > 0 && (
        <div className="space-y-2" data-testid="stats-recent-section">
          <h3 className="text-xs font-black uppercase tracking-wide text-text-secondary">
            Recent plays
          </h3>
          <ul className="space-y-1.5">
            {visibleRecent.map((play) => (
              <li
                key={play.day}
                className="flex items-center justify-between gap-2 rounded-2xl border border-surface-border bg-surface-elevated px-3 py-2"
                data-testid={`stats-recent-${play.day}`}
              >
                <span className="text-sm font-bold text-text-primary">
                  {formatStatDayLabel(play.day)}
                </span>
                <span className="shrink-0 whitespace-nowrap text-sm tabular-nums text-text-secondary">
                  <span className="font-black text-text-primary">{play.score} pts</span>{" "}
                  ({play.correct_count} right)
                </span>
              </li>
            ))}
          </ul>
          {recentPlays.length > 5 && (
            <button
              type="button"
              className={`${QUIET} w-full`}
              onClick={() => setShowAllRecent((prev) => !prev)}
              data-testid="stats-recent-toggle"
            >
              {showAllRecent ? "Show fewer" : `Show all (${recentPlays.length})`}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
