"use client";

// "Moving now" (#9878): each card is one market whose chance moved sharply and
// held, with the related markets that moved alongside it folded underneath.
// The card prints two numbers and the gap between them. It never says why.

import Link from "next/link";
import useSWR from "swr";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import {
  describeEarlier,
  describeRipples,
  fetchBreakingRipples,
  moveSubject,
  readMoveAloud,
  spanLabel,
  type BreakingRipplesResponse,
  type RippleMove,
  type RippleStoryline,
  movePercent,
} from "@/lib/moves/ripples";

const HEADING = "Moving now";

function directionClass(points: number): string {
  return points > 0 ? "text-accent-brand" : "text-accent-danger";
}

function PointsChange({ move }: { move: RippleMove }) {
  return (
    <span
      className={`font-mono text-sm font-semibold tabular-nums whitespace-nowrap ${directionClass(move.points)}`}
    >
      <span aria-hidden="true">{move.points > 0 ? "▲" : "▼"}</span>{" "}
      {Math.abs(move.points)}
    </span>
  );
}

// The title gets the card's full width and the numbers sit underneath it.
// Side by side, the title had about half the card and lost its last words on
// a phone, which are often the ones that say which market it is.
function RippleRow({ move }: { move: RippleMove }) {
  const subject = moveSubject(move);
  return (
    <li>
      <Link
        href={`/futures/${move.market_id}`}
        aria-label={readMoveAloud(move)}
        className="flex flex-col gap-0.5 py-2 hover:underline"
      >
        <span className="text-sm text-text-primary line-clamp-2">{move.title}</span>
        <span className="flex items-baseline justify-between gap-3">
          <span className="min-w-0 truncate text-xs text-text-secondary-strong">
            {subject}
          </span>
          <span className="flex flex-shrink-0 items-baseline gap-2">
            <span className="font-mono text-sm tabular-nums text-text-primary whitespace-nowrap">
              {movePercent(move.before_percent)} → {movePercent(move.now_percent)}
            </span>
            <PointsChange move={move} />
          </span>
        </span>
      </Link>
    </li>
  );
}

export function RippleStorylineCard({ storyline }: { storyline: RippleStoryline }) {
  const { lead } = storyline;
  const subject = moveSubject(lead);
  const earlier = describeEarlier(lead);
  const ripplesHeading = describeRipples(storyline);
  return (
    <article className="flex flex-col gap-3 rounded-card border border-surface-border bg-surface-card p-4">
      <Link
        href={`/futures/${lead.market_id}`}
        aria-label={readMoveAloud(lead)}
        className="group flex flex-col gap-2"
      >
        <span className="flex items-center justify-between gap-2">
          <span
            className={`text-xs font-semibold uppercase tracking-wider ${
              storyline.tag === "Reversing"
                ? "text-text-primary"
                : directionClass(lead.points)
            }`}
          >
            {storyline.tag}
          </span>
          <span className="text-xs text-text-secondary-strong">
            {spanLabel(lead.window_hours)}
          </span>
        </span>
        <span className="text-sm font-semibold text-text-primary line-clamp-3 group-hover:underline">
          {lead.title}
        </span>
        {subject && (
          <span className="text-sm text-text-secondary-strong">{subject}</span>
        )}
        <span className="flex items-baseline gap-3">
          <span className="font-mono text-3xl font-bold tabular-nums text-text-primary">
            {movePercent(lead.now_percent)}
          </span>
          <span className="text-sm text-text-secondary-strong whitespace-nowrap">
            from {movePercent(lead.before_percent)}
          </span>
          <PointsChange move={lead} />
        </span>
        {earlier && (
          <span className="text-xs text-text-secondary-strong">{earlier}</span>
        )}
      </Link>
      {ripplesHeading && (
        <details className="border-t border-surface-border pt-2">
          <summary className="cursor-pointer text-sm font-medium text-text-primary">
            {ripplesHeading}
          </summary>
          <ul className="mt-1 divide-y divide-surface-border">
            {storyline.ripples.map((move) => (
              <RippleRow key={`${move.market_id}-${move.outcome_id}`} move={move} />
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

export interface BreakingRipplesViewProps {
  data?: BreakingRipplesResponse;
  error?: unknown;
  isLoading?: boolean;
  onRetry?: () => void;
}

/**
 * The strip with its three honest states: still reading, could not read, and
 * read. A failed read is never drawn as "nothing is moving".
 */
export function BreakingRipplesView({
  data,
  error,
  isLoading = false,
  onRetry,
}: BreakingRipplesViewProps) {
  let body;
  if (data) {
    body =
      data.storylines.length > 0 ? (
        <div className="grid grid-cols-1 items-start gap-3 md:grid-cols-2 lg:grid-cols-3">
          {data.storylines.map((storyline) => (
            <RippleStorylineCard key={storyline.key} storyline={storyline} />
          ))}
        </div>
      ) : (
        <p className="text-sm text-text-secondary-strong">
          No market has moved sharply in the last day.
        </p>
      );
  } else if (error) {
    body = (
      <FailedReadNotice
        compact
        message="Couldn't load what's moving."
        onRetry={onRetry}
      />
    );
  } else if (isLoading) {
    body = (
      <p className="text-sm text-text-secondary-strong" aria-live="polite">
        Checking what has moved…
      </p>
    );
  } else {
    return null;
  }
  return (
    <section aria-label={HEADING} className="space-y-3">
      <h2 className="text-xs font-semibold uppercase tracking-wider text-text-secondary-strong">
        {HEADING}
      </h2>
      {body}
    </section>
  );
}

/** Reads the endpoint every two minutes, the same span the server caches for. */
export default function BreakingRipplesStrip({ limit = 6 }: { limit?: number }) {
  const { data, error, isLoading, mutate } = useSWR(
    ["moving-now", limit],
    () => fetchBreakingRipples(limit),
    { refreshInterval: 120_000 },
  );
  return (
    <BreakingRipplesView
      data={data}
      error={error}
      isLoading={isLoading}
      onRetry={() => void mutate()}
    />
  );
}
