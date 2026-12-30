"use client";

import Link from "next/link";
import type { CrossEventRipple, StoryComposition } from "@/lib/types";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";

export interface CrossEventRippleStripProps {
  composition?: StoryComposition | null;
  className?: string;
}

const EDGE_BADGE_STYLES: Record<string, string> = {
  same_division: "bg-indigo-50 text-indigo-700 border-indigo-200",
  playoff_spot: "bg-emerald-50 text-emerald-700 border-emerald-200",
  same_conference: "bg-sky-50 text-sky-700 border-sky-200",
  title_path: "bg-amber-50 text-amber-800 border-amber-200",
};

function formatDeltaPoints(pts: number): string {
  const rounded = Math.round(pts * 10) / 10;
  if (rounded > 0) return `+${rounded.toFixed(1)} pts`;
  if (rounded < 0) return `${rounded.toFixed(1)} pts`;
  return "0.0 pts";
}

const NON_OPEN_STATUSES = new Set([
  "completed",
  "final",
  "resolved",
  "closed",
  "settled",
  "void",
  "voided",
  "canceled",
  "cancelled",
  "retired",
  "abandoned",
  "no_contest",
  "delayed",
  "suspended",
  "postponed",
  "rain_delay",
  "weather_delay",
]);

const WITHHELD_SOURCE_STATES = new Set([
  "withheld",
  "pinned",
  "stale",
  "unverified",
  "none",
]);

function isDisplayableRipple(ripple: CrossEventRipple): boolean {
  if (!ripple) return false;
  if (ripple.settled === true || ripple.is_resolved === true || ripple.is_winner === true) {
    return false;
  }
  const status = typeof ripple.status === "string"
    ? ripple.status.trim().toLowerCase().replace(/[-\s]+/g, "_")
    : "";
  if (status && NON_OPEN_STATUSES.has(status)) return false;
  const mark = ripple.source_mark;
  if (mark) {
    if (mark.withheld === true) return false;
    const state = typeof mark.state === "string" ? mark.state.trim().toLowerCase() : "";
    if (state && WITHHELD_SOURCE_STATES.has(state)) return false;
  }
  if (!Number.isFinite(ripple.probability) || !Number.isFinite(ripple.delta_1h_points)) {
    return false;
  }
  return true;
}

function sourceAttributionLabel(ripple: CrossEventRipple): string | null {
  const mark = ripple.source_mark;
  if (!mark) return null;
  if (mark.withheld === true) return null;
  const state = typeof mark.state === "string" ? mark.state.trim().toLowerCase() : "";
  if (state && WITHHELD_SOURCE_STATES.has(state)) return null;
  if (typeof mark.label === "string" && mark.label.trim()) {
    return mark.label.trim();
  }
  if (Array.isArray(mark.sources) && mark.sources.length > 0) {
    const names = mark.sources
      .map((s) => (typeof s === "string" ? s : s?.name || s?.label || s?.key || ""))
      .filter(Boolean);
    if (names.length > 0) {
      return names.length === 1 ? names[0] : `${names.length} sources`;
    }
  }
  return null;
}

function RippleCard({ ripple }: { ripple: CrossEventRipple }) {
  const probLabel = formatProbabilityPercent(ripple.probability);
  const deltaPts = ripple.delta_1h_points;
  const isUp = deltaPts > 0;
  const isDown = deltaPts < 0;
  const badgeStyle =
    EDGE_BADGE_STYLES[ripple.edge_type] ||
    "bg-surface-hover text-text-secondary border-surface-border";
  const sourceLabel = sourceAttributionLabel(ripple);

  const cardBody = (
    <div
      className="flex h-full min-w-0 flex-col justify-between rounded-xl border border-surface-border bg-surface-card p-3 transition-colors hover:border-text-muted/40"
      data-testid="cross-event-ripple-card"
      data-edge-type={ripple.edge_type}
      data-market-id={ripple.market_id ?? undefined}
    >
      <div className="min-w-0 space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <span
            className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${badgeStyle}`}
          >
            {ripple.edge_label}
          </span>
          <span
            className={`shrink-0 whitespace-nowrap font-mono text-[11px] font-semibold ${
              isUp
                ? "text-emerald-700"
                : isDown
                ? "text-rose-700"
                : "text-text-muted"
            }`}
            data-testid="ripple-delta"
          >
            {isUp ? "▲ " : isDown ? "▼ " : ""}
            {formatDeltaPoints(deltaPts)}{" "}
            <span className="font-normal text-text-muted">({ripple.delta_window})</span>
          </span>
        </div>

        <div className="min-w-0">
          <div className="truncate text-[12px] font-medium text-text-secondary">
            {ripple.team_name}
          </div>
          <div className="line-clamp-2 text-[13px] font-semibold leading-snug text-text-primary">
            {ripple.label}
          </div>
        </div>
      </div>

      <div className="mt-2.5 flex items-baseline justify-between gap-2 border-t border-surface-border/60 pt-2">
        <span
          className="font-mono text-base font-bold tabular-nums text-text-primary"
          data-testid="ripple-probability"
        >
          {probLabel}
        </span>
        {sourceLabel ? (
          <span
            className="truncate text-[10px] font-medium text-text-muted"
            data-testid="ripple-source-mark"
          >
            {sourceLabel}
          </span>
        ) : null}
      </div>
    </div>
  );

  if (ripple.href) {
    return (
      <Link
        href={ripple.href}
        className="block min-w-0 rounded-xl focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-primary/40"
      >
        {cardBody}
      </Link>
    );
  }
  return cardBody;
}

/**
 * 1-hop cross-event playoff/division/conference ripple strip (#16814).
 *
 * Only renders when the server-side Story Composer verified fresh prices on
 * both the game and the connected futures market plus non-trivial 1-hour
 * movement. Copy stays strictly descriptive — zero invented causal claims.
 */
export default function CrossEventRippleStrip({
  composition,
  className = "",
}: CrossEventRippleStripProps) {
  const ripples = (composition?.ripples ?? []).filter(isDisplayableRipple);
  if (!composition || ripples.length === 0) {
    return null;
  }

  const sharedTag =
    composition.ripple_context?.shared_division ||
    composition.ripple_context?.shared_conference ||
    null;

  return (
    <section
      aria-label="Season ripples"
      data-testid="cross-event-ripple-strip"
      data-phase={composition.phase}
      className={`min-w-0 overflow-hidden rounded-2xl border border-surface-border bg-surface-card/70 p-3.5 sm:p-4 ${className}`}
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[11px] font-bold uppercase tracking-wider text-text-secondary">
              Season Ripples
            </h2>
            {sharedTag ? (
              <span className="rounded-full bg-surface-hover px-2 py-0.5 text-[10px] font-medium text-text-muted">
                {sharedTag}
              </span>
            ) : null}
          </div>
          <p className="mt-0.5 text-[11px] text-text-muted">
            Connected playoff, division &amp; title markets with 1-hour movement
          </p>
        </div>
        <span className="shrink-0 text-[10px] font-medium uppercase tracking-wide text-text-muted">
          1h moves
        </span>
      </div>

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        {ripples.map((ripple, idx) => (
          <RippleCard
            key={`${ripple.side}-${ripple.market_id ?? idx}-${ripple.outcome_id ?? idx}`}
            ripple={ripple}
          />
        ))}
      </div>
    </section>
  );
}
