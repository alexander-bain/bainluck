"use client";

// One block for each ad on the Daily funnel (#15273, ruling 916).
//
// An ad's link names its campaign in `utm_campaign` and the ad itself in `utm_content`. The
// table under this splits every ad by device and measures from the landing. Here an ad is one
// block, and each step is set against the step before it, over only the Pacific days that
// counted both. These are event counts, not people.

import React from "react";

export interface DailyFunnelCreativeTransition {
  from_step: string;
  to_step: string;
  from_count: number;
  to_count: number;
  /** Share of the step before that reached this one. Null: nothing before it, or not counted. */
  retain_pct: number | null;
  /** False when no day in the window counted both steps. */
  available: boolean;
  measured_days: number;
  excluded_days: number;
}

export interface DailyFunnelCreativeRow {
  utm_source: string;
  utm_medium: string;
  utm_campaign: string;
  utm_content: string;
  counts: Record<string, number>;
  transitions: DailyFunnelCreativeTransition[];
  active_days: number;
  first_day: string | null;
  last_day: string | null;
  /** Days in the window, with visits from this ad, from before the paid flow last changed. */
  days_before_paid_flow: number;
}

const STEP_NAME: Record<string, string> = {
  landing: "Landing",
  card_1_tap: "Card 1 tap",
  card_1: "Card 1",
  card_2: "Card 2",
  card_3: "Card 3",
  card_4: "Card 4",
  card_5: "Card 5",
  five_card_result: "Score",
  five_card_share: "Friend link",
};

const stepName = (step: string): string => STEP_NAME[step] ?? step.replace(/_/g, " ");

/** Sending the friend link is a choice, not a step everyone is meant to take: it is never "the drop". */
const NOT_A_DROP = new Set(["five_card_share"]);

export function formatKept(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)}%`;
}

/** The measured step that kept the smallest share of the step before it, or null. */
export function biggestAdjacentDrop(row: DailyFunnelCreativeRow): DailyFunnelCreativeTransition | null {
  let worst: DailyFunnelCreativeTransition | null = null;
  for (const t of row.transitions) {
    if (!t.available || t.retain_pct == null || t.from_count <= 0 || NOT_A_DROP.has(t.to_step)) continue;
    if (t.retain_pct >= 100) continue;
    if (
      worst === null ||
      t.retain_pct < (worst.retain_pct ?? 100) ||
      (t.retain_pct === worst.retain_pct && t.from_count - t.to_count > worst.from_count - worst.to_count)
    ) {
      worst = t;
    }
  }
  return worst;
}

export function creativeName(row: Pick<DailyFunnelCreativeRow, "utm_campaign" | "utm_content">): string {
  const parts = [row.utm_campaign, row.utm_content].filter((part) => part && part !== "none");
  return parts.length > 0 ? parts.join(" · ") : "No campaign or ad named";
}

function shortDay(day: string | null): string {
  if (!day) return "";
  const [, month, date] = day.split("-").map(Number);
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return month >= 1 && month <= 12 && date ? `${names[month - 1]} ${date}` : day;
}

export default function DailyFunnelCreativeTable({
  creatives,
  paidFlowSince,
}: {
  creatives: DailyFunnelCreativeRow[] | undefined;
  /** The first whole Pacific day on the paid flow as it is now, e.g. "2026-12-29". */
  paidFlowSince?: string | null;
}) {
  if (!creatives) return null;
  return (
    <div
      data-testid="daily-funnel-creatives"
      className="min-w-0 rounded-xl border border-surface-border bg-surface-elevated p-3.5 sm:p-4 space-y-3"
    >
      <div className="min-w-0">
        <h4 className="text-sm font-bold text-text-primary">Ad by ad</h4>
        <p className="text-[11px] text-text-secondary-strong">
          One block for each ad (campaign · ad), all devices together. Each step is the share of the
          step before it, on the Pacific days that counted both. Event counts, not people.
        </p>
      </div>
      {creatives.length === 0 ? (
        <p className="rounded-lg border border-surface-border bg-surface-card px-3 py-3 text-center text-xs text-text-secondary">
          No visits counted for this choice yet.
        </p>
      ) : (
        <ul className="space-y-2">
          {creatives.map((row) => {
            const worst = biggestAdjacentDrop(row);
            const key = `${row.utm_source}|${row.utm_medium}|${row.utm_campaign}|${row.utm_content}`;
            const from = [row.utm_source, row.utm_medium !== "none" ? row.utm_medium : null].filter(Boolean).join(" · ");
            const days =
              row.active_days <= 1
                ? shortDay(row.first_day)
                : `${row.active_days} days, ${shortDay(row.first_day)} to ${shortDay(row.last_day)}`;
            return (
              <li
                key={key}
                data-testid="daily-funnel-creative"
                data-creative={key}
                className="min-w-0 rounded-lg border border-surface-border bg-surface-card p-2.5"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                  <span className="min-w-0 break-words text-xs font-bold text-text-primary" data-testid="daily-funnel-creative-name">
                    {creativeName(row)}
                  </span>
                  <span className="text-[11px] tabular-nums text-text-secondary-strong">
                    {(row.counts.landing ?? 0).toLocaleString()} landings
                  </span>
                </div>
                <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-text-secondary">
                  <span>{from}</span>
                  {days && <span>{days}</span>}
                </div>
                <div className="mt-2 grid grid-cols-4 gap-1.5 lg:grid-cols-8">
                  {row.transitions.map((t) => {
                    const isWorst = worst !== null && worst.to_step === t.to_step;
                    return (
                      <div
                        key={t.to_step}
                        data-testid={`daily-funnel-creative-step-${t.to_step}`}
                        data-biggest-drop={isWorst ? "true" : undefined}
                        title={`${stepName(t.to_step)}, out of ${stepName(t.from_step)}`}
                        className={`min-w-0 rounded-md border px-1.5 py-1 ${
                          isWorst ? "border-accent-danger/50" : "border-surface-border"
                        }`}
                      >
                        <div className="truncate text-[10px] font-semibold text-text-secondary-strong">
                          {stepName(t.to_step)}
                        </div>
                        <div
                          className={`text-sm font-bold tabular-nums ${
                            !t.available ? "text-text-secondary" : isWorst ? "text-accent-danger" : "text-text-primary"
                          }`}
                        >
                          {t.available ? formatKept(t.retain_pct) : "—"}
                        </div>
                        {/* On a phone this wraps to two short lines; it is never cut off. */}
                        <div
                          className="break-words text-[10px] leading-tight tabular-nums text-text-secondary"
                          data-testid="daily-funnel-creative-counts"
                        >
                          {t.available
                            ? `${t.to_count.toLocaleString()} of ${t.from_count.toLocaleString()}`
                            : "Not counted yet"}
                        </div>
                      </div>
                    );
                  })}
                </div>
                {worst && (
                  <p className="mt-1.5 text-[11px] font-semibold text-accent-danger" data-testid="daily-funnel-creative-biggest-drop">
                    Biggest drop: {stepName(worst.from_step)} → {stepName(worst.to_step)}, {formatKept(worst.retain_pct)} kept
                  </p>
                )}
                {row.days_before_paid_flow > 0 && paidFlowSince && (
                  <p className="mt-1 text-[11px] text-kit-warn" data-testid="daily-funnel-creative-older-days">
                    {row.days_before_paid_flow === 1 ? "1 of its days is" : `${row.days_before_paid_flow} of its days are`} from before{" "}
                    {shortDay(paidFlowSince)}, when the paid flow last changed.
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
