"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  fetchMyCallsRecap,
  formatRecapDeltaBadge,
  formatRecapPlayerCall,
  formatRecapSummaryPill,
  type CallsRecapResponse,
} from "@/lib/guess/callsRecap";

export interface YourCallsRecapStripProps {
  playedToday: boolean;
  /** Optional preloaded recap for tests or SSR wrappers (skips fetch when passed). */
  preloaded?: CallsRecapResponse | null;
}

export default function YourCallsRecapStrip({
  playedToday,
  preloaded,
}: YourCallsRecapStripProps) {
  const auth = useOptionalAuthContext();
  const [recap, setRecap] = useState<CallsRecapResponse | null>(preloaded ?? null);

  useEffect(() => {
    if (preloaded !== undefined) {
      setRecap(preloaded);
      return;
    }
    if (!auth || auth.isLoading || !auth.isAuthenticated) {
      setRecap(null);
      return;
    }
    const controller = new AbortController();
    void fetchMyCallsRecap({
      getToken: auth.getToken,
      limit: 3,
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setRecap(data && data.items.length > 0 ? data : null);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setRecap(null);
      });
    return () => {
      controller.abort();
    };
  }, [auth, preloaded]);

  if (!recap || !recap.available || recap.items.length === 0) {
    return null;
  }

  const summaryPill = formatRecapSummaryPill(recap.settled_count, recap.moved_count);

  return (
    <section
      data-testid="your-calls-recap-strip"
      aria-label="Your calls moved"
      className="rounded-3xl border-2 border-surface-border bg-surface-card p-4 space-y-3"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-black text-text-primary">Your calls moved</h2>
        {summaryPill ? (
          <span
            data-testid="your-calls-recap-summary"
            className="text-xs font-bold tabular-nums text-text-secondary"
          >
            {summaryPill}
          </span>
        ) : null}
      </div>

      <ul className="divide-y divide-surface-border" data-testid="your-calls-recap-list">
        {recap.items.map((item) => {
          const badge = formatRecapDeltaBadge(item);
          const myCall = formatRecapPlayerCall(item);
          const isSettled = item.status === "settled";
          const isNailed = isSettled && item.verdict === "nailed";
          const isTwist = isSettled && item.verdict === "plot_twist";
          const badgeClass = isNailed
            ? "bg-accent-live/15 text-accent-live"
            : isTwist
              ? "bg-accent-danger/10 text-accent-danger"
              : "bg-surface-elevated text-text-primary";

          const outcomeLabel =
            typeof item.outcome_name === "string" ? item.outcome_name.trim() : "";
          const safeHref =
            typeof item.href === "string" &&
            item.href.startsWith("/") &&
            !item.href.startsWith("//")
              ? item.href
              : `/futures/${item.market_id}`;

          return (
            <li
              key={`${item.market_id}-${item.outcome_id}`}
              data-testid={`recap-item-${item.market_id}`}
              data-outcome-id={item.outcome_id}
              className="py-2.5 first:pt-0.5 last:pb-0.5"
            >
              <Link
                href={safeHref}
                className="block min-h-[44px] space-y-1 transition-opacity active:opacity-75"
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="min-w-0 flex-1 line-clamp-2 text-sm font-bold leading-snug text-text-primary">
                    {item.title}
                  </p>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-black tabular-nums ${badgeClass}`}
                  >
                    {badge}
                  </span>
                </div>
                {outcomeLabel ? (
                  <p
                    data-testid={`recap-outcome-${item.market_id}-${item.outcome_id}`}
                    className="truncate text-xs font-bold text-text-secondary"
                  >
                    {outcomeLabel}
                  </p>
                ) : null}
                <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs tabular-nums text-text-secondary">
                  <span>
                    Then <strong className="font-bold text-text-primary">{item.then_display}</strong>
                  </span>
                  <span aria-hidden="true">→</span>
                  <span>
                    {isSettled ? "Final" : "Now"}{" "}
                    <strong className="font-bold text-text-primary">{item.now_display}</strong>
                  </span>
                  {myCall ? (
                    <>
                      <span aria-hidden="true">·</span>
                      <span>{myCall}</span>
                    </>
                  ) : null}
                </p>
              </Link>
            </li>
          );
        })}
      </ul>

      <Link
        href={playedToday ? "/guess?view=today" : "/guess?from=start"}
        data-testid="your-calls-recap-cta"
        className="flex min-h-[44px] w-full items-center justify-center rounded-2xl border-2 border-surface-border bg-surface-elevated px-4 text-sm font-black text-text-primary transition-transform active:scale-95"
      >
        {playedToday ? "See today's game" : "Play today's fresh Daily"}
      </Link>
    </section>
  );
}
