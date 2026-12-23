"use client";

import type { ChampionshipPathEntry, TeamFutureItem } from "@/lib/api";
import { seasonFuturesRows } from "@/lib/teamSeasonFutures";
import { TeamChampionshipPath } from "@/components/TeamChampionshipPath";
import { TeamFutureRow } from "@/components/TeamFutureRow";
import { FailedReadNotice } from "@/components/FailedReadNotice";

interface TeamSeasonFuturesProps {
  futures: TeamFutureItem[];
  championshipPath: ChampionshipPathEntry[];
  color: string | null;
  unavailable?: boolean;
  partial?: boolean;
  omittedCount?: number;
  onRetry: () => void;
}

function partialMessage(omittedCount?: number): string {
  if (!omittedCount) return "Some season futures couldn't be loaded right now.";
  const noun = omittedCount === 1 ? "future" : "futures";
  return `${omittedCount} more ${noun} couldn't be loaded right now.`;
}

/**
 * Season Futures: championship-path progression + props/awards. A read that
 * failed or fell short says so (#13604) instead of looking like an empty list.
 */
export function TeamSeasonFutures({
  futures,
  championshipPath,
  color,
  unavailable,
  partial,
  omittedCount,
  onRetry,
}: TeamSeasonFuturesProps) {
  if (!championshipPath.length && !futures.length && !unavailable && !partial) {
    return null;
  }
  // The championship path is surfaced as its own progression, so the remaining
  // list is props + awards + other markets (tiers outside 1/2/4).
  const propsAndAwards = seasonFuturesRows(futures, championshipPath);
  const notice = unavailable
    ? "Couldn't load season futures."
    : partial
      ? partialMessage(omittedCount)
      : null;

  return (
    <section className="mb-8">
      <h2 className="text-xs font-medium text-text-secondary uppercase tracking-wide mb-4">
        Season Futures
      </h2>
      {(championshipPath.length > 0 || propsAndAwards.length > 0) && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          {championshipPath.length > 0 && (
            <TeamChampionshipPath entries={championshipPath} color={color} />
          )}
          {propsAndAwards.length > 0 && (
            <div className="flex flex-col gap-3">
              {propsAndAwards.map((item) => (
                <TeamFutureRow key={`${item.market_id}-${item.outcome_id}`} item={item} />
              ))}
            </div>
          )}
        </div>
      )}
      {notice && (
        <FailedReadNotice
          compact
          className="mt-3 rounded-card border border-surface-border bg-surface-card px-4 py-3 text-center"
          message={notice}
          onRetry={onRetry}
        />
      )}
    </section>
  );
}
