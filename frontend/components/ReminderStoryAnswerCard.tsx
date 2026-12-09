"use client";

import { useEffect, useState } from "react";
import {
  fetchReminderEdition,
  parseReminderStoryParams,
  resolveReminderSlotForRoute,
  type ReminderEditionResponse,
  type ReminderEditionSlot,
  type ReminderGameSide,
} from "@/lib/reminderEdition";

interface ReminderStoryAnswerCardProps {
  pathname: string;
  searchOverride?: string | null;
  initialEdition?: ReminderEditionResponse | null;
}

function formatPercentText(value: string | number | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    if (value > 0 && value < 1) {
      return `${Math.round(value * 100)}%`;
    }
    return `${Math.round(value)}%`;
  }
  return null;
}

function formatGameSideStat(side: ReminderGameSide): string | null {
  const parts: string[] = [];
  if (side.score !== null && side.score !== undefined && `${side.score}`.trim() !== "") {
    parts.push(`${side.score}`.trim());
  }
  const pct = formatPercentText(side.percent);
  if (pct) {
    parts.push(pct);
  }
  return parts.length > 0 ? parts.join(" · ") : null;
}

export default function ReminderStoryAnswerCard({
  pathname,
  searchOverride = null,
  initialEdition = null,
}: ReminderStoryAnswerCardProps) {
  const [resolvedSlot, setResolvedSlot] = useState<ReminderEditionSlot | null>(() => {
    if (searchOverride === null || initialEdition === null) return null;
    const parsed = parseReminderStoryParams(searchOverride);
    if (!parsed) return null;
    return resolveReminderSlotForRoute(initialEdition, { ...parsed, pathname });
  });

  useEffect(() => {
    const rawSearch =
      searchOverride !== null
        ? searchOverride
        : typeof window !== "undefined"
          ? window.location.search
          : "";
    const parsed = parseReminderStoryParams(rawSearch);
    if (!parsed) {
      setResolvedSlot(null);
      return;
    }

    if (initialEdition) {
      setResolvedSlot(resolveReminderSlotForRoute(initialEdition, { ...parsed, pathname }));
      return;
    }

    const controller = new AbortController();
    let active = true;

    void fetchReminderEdition(parsed.day, controller.signal).then((edition) => {
      if (!active || controller.signal.aborted) return;
      setResolvedSlot(resolveReminderSlotForRoute(edition, { ...parsed, pathname }));
    });

    return () => {
      active = false;
      controller.abort();
    };
  }, [initialEdition, pathname, searchOverride]);

  if (!resolvedSlot) return null;

  const promptLine = resolvedSlot.prompt_line?.trim() || null;
  const groupRows =
    resolvedSlot.kind === "group" && Array.isArray(resolvedSlot.rows)
      ? resolvedSlot.rows.filter((row) => row && typeof row.label === "string" && row.label.trim().length > 0)
      : [];
  const hasGameSides =
    resolvedSlot.kind === "game" &&
    Boolean(resolvedSlot.away?.name?.trim()) &&
    Boolean(resolvedSlot.home?.name?.trim());
  const hasMoveReadings =
    resolvedSlot.kind === "move" &&
    Boolean(resolvedSlot.move_from?.date_label?.trim()) &&
    Boolean(resolvedSlot.move_to?.date_label?.trim());
  const moveFromPercent = hasMoveReadings
    ? formatPercentText(resolvedSlot.move_from?.percent)
    : null;
  const moveToPercent = hasMoveReadings
    ? formatPercentText(resolvedSlot.move_to?.percent)
    : null;
  const drawPercent = hasGameSides ? formatPercentText(resolvedSlot.draw_percent) : null;
  const moveDeltaSummary =
    resolvedSlot.move_points !== null &&
    resolvedSlot.move_points !== undefined &&
    `${resolvedSlot.move_points}`.trim() !== "" &&
    resolvedSlot.move_direction?.trim()
      ? `${resolvedSlot.move_points}-point ${resolvedSlot.move_direction.trim()}`
      : null;

  return (
    <section
      aria-label="Answer from Pure Luck's daily email"
      data-testid="reminder-story-answer"
      data-reminder-slot={resolvedSlot.slot}
      data-reminder-kind={resolvedSlot.kind}
      className="min-w-0 break-words rounded-card border-2 border-accent-primary/40 bg-surface-card p-4 space-y-2 text-text-primary shadow-card"
    >
      <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary break-words">
        From Pure Luck · {resolvedSlot.observed_label}
      </p>

      {promptLine && (
        <p className="text-sm text-text-secondary break-words">{promptLine}</p>
      )}

      <p
        data-testid="reminder-dated-answer"
        className="text-lg font-bold text-text-primary break-words"
      >
        {resolvedSlot.dated_answer}
      </p>

      {groupRows.length > 0 && (
        <ul
          data-testid="reminder-group-rows"
          className="divide-y divide-surface-border rounded-lg border border-surface-border bg-surface-elevated/40"
        >
          {groupRows.map((row, index) => {
            const pct = formatPercentText(row.percent);
            return (
              <li
                key={`${row.market_id ?? row.event_id ?? index}-${row.label}`}
                className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 px-3 py-2 text-sm"
              >
                <span className="min-w-0 font-medium text-text-primary break-words">
                  {row.label}
                </span>
                {pct && (
                  <span className="shrink-0 font-semibold tabular-nums text-text-primary">
                    {pct}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {hasGameSides && resolvedSlot.away && resolvedSlot.home && (
        <div
          data-testid="reminder-game-sides"
          className="flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-surface-border bg-surface-elevated/40 px-3 py-2 text-sm"
        >
          <span className="min-w-0 break-words text-text-primary">
            <strong className="font-semibold">{resolvedSlot.away.name}</strong>
            {formatGameSideStat(resolvedSlot.away) ? (
              <span className="ml-1.5 tabular-nums font-semibold">
                {formatGameSideStat(resolvedSlot.away)}
              </span>
            ) : null}
          </span>
          <span className="min-w-0 break-words text-text-primary">
            <strong className="font-semibold">{resolvedSlot.home.name}</strong>
            {formatGameSideStat(resolvedSlot.home) ? (
              <span className="ml-1.5 tabular-nums font-semibold">
                {formatGameSideStat(resolvedSlot.home)}
              </span>
            ) : null}
          </span>
          {drawPercent && (
            <span className="basis-full text-xs font-medium tabular-nums text-text-secondary">
              Draw {drawPercent}
            </span>
          )}
        </div>
      )}

      {hasMoveReadings && resolvedSlot.move_from && resolvedSlot.move_to && (
        <div
          data-testid="reminder-move-readings"
          className="flex flex-wrap items-baseline gap-x-2 gap-y-1 rounded-lg border border-surface-border bg-surface-elevated/40 px-3 py-2 text-sm font-semibold tabular-nums text-text-primary"
        >
          <span>
            {resolvedSlot.move_from.date_label}: {moveFromPercent ?? resolvedSlot.move_from.percent} →{" "}
            {resolvedSlot.move_to.date_label}: {moveToPercent ?? resolvedSlot.move_to.percent}
          </span>
          {moveDeltaSummary && (
            <span className="text-xs font-normal text-text-secondary">
              ({moveDeltaSummary})
            </span>
          )}
        </div>
      )}

      <p className="text-xs text-text-muted break-words">
        Saved reading from {resolvedSlot.observed_label}. Current card below.
      </p>
    </section>
  );
}
