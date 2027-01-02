"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  fetchDailyLivePulse,
  formatLivePulseBadge,
  isValidLivePulseItem,
  safeLivePulseHref,
  type LivePulseItem,
  type LivePulseResponse,
} from "@/lib/guess/livePulse";

const MAX_DISPLAY_ITEMS = 3;

export interface LiveCallsPulseCardProps {
  /** Published Daily edition date in Pacific time (`YYYY-MM-DD`). */
  dayPt: string;
  /** Optional preloaded payload (tests / SSR); skips network fetch when provided. */
  preloaded?: LivePulseResponse | null;
  /** Optional callback slots wired by DailyResults once #16988 lands. */
  onSaveCalls?: () => void;
  onRemindTomorrow?: () => void;
  onGetApp?: () => void;
  className?: string;
}

function badgeToneClass(item: LivePulseItem): string {
  if (item.status === "settled") {
    if (item.now_percent === 100 || item.now_display === "100%") {
      return "bg-accent-live/15 text-text-primary border border-accent-live/40";
    }
    if (item.now_percent === 0 || item.now_display === "0%") {
      return "bg-accent-danger/10 text-accent-danger border border-accent-danger/30";
    }
    return "bg-surface-elevated text-text-primary border border-surface-border";
  }
  if (item.status === "closing_soon") {
    return "bg-accent-warning/15 text-text-primary border border-accent-warning/40";
  }
  if (item.delta_pp > 0) {
    return "bg-accent-live/15 text-text-primary border border-accent-live/40";
  }
  if (item.delta_pp < 0) {
    return "bg-accent-danger/10 text-accent-danger border border-accent-danger/30";
  }
  return "bg-surface-elevated text-text-primary border border-surface-border";
}

/** One card that settled, moved or closes soon: its name, what it was and what it is now. */
export function LivePulseRow({ item }: { item: LivePulseItem }) {
  const badge = formatLivePulseBadge(item);
  const isSettled = item.status === "settled";
  const outcomeLabel = item.outcome_name.trim();
  const showOutcome =
    outcomeLabel.length > 0 &&
    outcomeLabel.toLowerCase() !== item.title.trim().toLowerCase();
  const href = safeLivePulseHref(item);

  return (
    <li
      data-testid={`live-pulse-item-${item.market_id}`}
      data-status={item.status}
      className="py-2.5 first:pt-0.5 last:pb-0.5"
    >
      {/* No prefetch: which cards are listed can depend on what was answered in this browser. */}
      <Link
        href={href}
        prefetch={false}
        className="flex min-h-[44px] flex-col justify-center gap-1 rounded-xl px-1 py-1 transition-opacity hover:opacity-90 active:opacity-75 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40 motion-reduce:transition-none"
      >
        {/* With large text the badge goes under the name, so the name keeps room for its words. */}
        <div className="flex flex-wrap items-start justify-between gap-x-2 gap-y-1">
          <p className="min-w-[9rem] flex-1 line-clamp-3 text-sm font-bold leading-snug text-text-primary">
            {item.title}
          </p>
          <span
            data-testid={`live-pulse-badge-${item.market_id}`}
            className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-black tabular-nums ${badgeToneClass(item)}`}
          >
            {badge}
          </span>
        </div>

        {showOutcome ? (
          <p className="truncate text-xs font-semibold text-text-secondary-strong">
            {outcomeLabel}
          </p>
        ) : null}

        <p
          data-testid={`live-pulse-move-${item.market_id}`}
          className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs tabular-nums text-text-secondary-strong"
        >
          <span>
            Then{" "}
            <strong className="font-bold text-text-primary">
              {item.frozen_display}
            </strong>
          </span>
          <span aria-hidden="true">→</span>
          <span>
            {isSettled ? "Final" : "Now"}{" "}
            <strong className="font-bold text-text-primary">
              {item.now_display}
            </strong>
          </span>
        </p>
      </Link>
    </li>
  );
}

/**
 * Beat 4 "Watch Your Live Calls Tomorrow" module (#15273).
 *
 * Standalone card backed by public `GET /api/guess/daily/{day_pt}/live-pulse`
 * (#16993). Uses design-system tokens only, `>= 12px` text floor, `>= 44px` tap
 * targets, zero storage/cookie writes, and server-served display strings verbatim.
 */
export default function LiveCallsPulseCard({
  dayPt,
  preloaded,
  onSaveCalls,
  onRemindTomorrow,
  onGetApp,
  className = "",
}: LiveCallsPulseCardProps) {
  const [pulse, setPulse] = useState<LivePulseResponse | null>(preloaded ?? null);

  useEffect(() => {
    if (preloaded !== undefined) {
      setPulse(preloaded);
      return;
    }
    const controller = new AbortController();
    void fetchDailyLivePulse(dayPt, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) {
        setPulse(data);
      }
    });
    return () => {
      controller.abort();
    };
  }, [dayPt, preloaded]);

  const items = (pulse?.items ?? []).filter(isValidLivePulseItem).slice(0, MAX_DISPLAY_ITEMS);
  if (items.length === 0) {
    return null;
  }

  const hasActions = Boolean(onSaveCalls || onRemindTomorrow || onGetApp);

  return (
    <section
      data-testid="live-calls-pulse-card"
      aria-label="Watch your live calls tomorrow"
      className={`min-w-0 rounded-3xl border-2 border-surface-border bg-surface-card p-4 space-y-3 ${className}`}
    >
      <div className="space-y-1">
        <h2 className="text-base font-black leading-tight text-text-primary">
          Watch Your Live Calls Tomorrow
        </h2>
        <p className="text-xs leading-relaxed text-text-secondary-strong">
          These numbers keep moving live — come back tomorrow to see how your 15 calls aged
        </p>
      </div>

      <ul className="divide-y divide-surface-border" data-testid="live-calls-pulse-list">
        {items.map((item) => (
          <LivePulseRow key={item.card_id} item={item} />
        ))}
      </ul>

      {hasActions ? (
        <div
          className="flex flex-col gap-2 pt-1 sm:flex-row sm:flex-wrap"
          data-testid="live-calls-pulse-actions"
        >
          {onSaveCalls ? (
            <button
              type="button"
              onClick={onSaveCalls}
              data-testid="live-pulse-save-calls"
              className="flex min-h-[44px] flex-1 items-center justify-center rounded-2xl border-2 border-accent-brand bg-accent-brand px-4 text-sm font-black text-text-inverse transition-transform active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40 motion-reduce:transition-none motion-reduce:transform-none"
            >
              Save your calls
            </button>
          ) : null}
          {onRemindTomorrow ? (
            <button
              type="button"
              onClick={onRemindTomorrow}
              data-testid="live-pulse-remind-tomorrow"
              className="flex min-h-[44px] flex-1 items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-elevated px-4 text-sm font-black text-text-primary transition-transform active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40 motion-reduce:transition-none motion-reduce:transform-none"
            >
              Remind me tomorrow
            </button>
          ) : null}
          {onGetApp ? (
            <button
              type="button"
              onClick={onGetApp}
              data-testid="live-pulse-get-app"
              className="flex min-h-[44px] flex-1 items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-black text-text-primary transition-transform active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40 motion-reduce:transition-none motion-reduce:transform-none"
            >
              Get the app
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
