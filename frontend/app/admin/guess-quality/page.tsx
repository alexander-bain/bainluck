"use client";

import { Fragment, useState } from "react";
import useSWR from "swr";
import { ChevronDown, ChevronRight, RefreshCw } from "lucide-react";
import {
  usePageTracking,
  useScrollDepth,
  useEngagementTime,
} from "@/hooks";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import PageHeader from "@/components/admin/PageHeader";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";

interface GuessQualityPerCard {
  card_id: string;
  step: string;
  kind: string;
  topic: string;
  prompt: string;
  responses: number;
  correct_share: number | null;
  within_10_share: number | null;
  card_up: number;
  card_down: number;
  roast_no: number;
  roast_okay: number;
  roast_good: number;
  roast_funny: number;
  roast_too_good: number;
  roast_good_plus: number;
  roast_total: number;
  roast_good_plus_share: number | null;
}

interface GuessQualityRow {
  day: string;
  status: string;
  source_kind: string;
  writer_version: string;
  layer1: {
    cards_written: number;
    spares_written: number;
    our_cards_count: number;
    plain_restatement_share: number | null;
    llm_calls: number;
    second_look_calls: number;
    second_look_refused: number;
    second_look_errors: number;
    rejections_total: number;
    fallback_used: boolean;
    fallback_reason: string | null;
    estimated_cost_usd: number | null;
  };
  layer2: {
    judge_score: number | null;
    status: string;
    note: string;
  };
  layer3: {
    finished_games: number;
    total_boards: number;
    boards_with_two_or_more: number;
    finish_rate: number | null;
    finish_rate_note: string;
    avg_correct_share: number | null;
    slider_within_10_share: number | null;
    median_total_seconds: number | null;
    next_day_return_floor_share: number | null;
    card_up: number;
    card_down: number;
    card_up_share: number | null;
    roast_no: number;
    roast_okay: number;
    roast_good: number;
    roast_funny: number;
    roast_too_good: number;
    roast_good_plus: number;
    roast_total: number;
    roast_good_plus_share: number | null;
    owner_ratings_count: number;
    per_card: GuessQualityPerCard[];
  };
}

interface GuessQualityResponse {
  authorized: boolean;
  generated_at: string;
  ratings_available?: boolean;
  ratings_error?: string | null;
  owner_ratings_available?: boolean;
  owner_ratings_error?: string | null;
  window_days: number;
  start_day: string;
  end_day: string;
  summary: {
    days_shown: number;
    writer_days: number;
    fallback_days: number;
    finished_games: number;
    avg_correct_share: number | null;
    slider_within_10_share: number | null;
    card_up: number;
    card_down: number;
    card_up_share: number | null;
    roast_no: number;
    roast_okay: number;
    roast_good: number;
    roast_funny: number;
    roast_too_good: number;
    roast_good_plus: number;
    roast_total: number;
    roast_good_plus_share: number | null;
    owner_ratings_total: number;
  };
  rows: GuessQualityRow[];
}

const WINDOW_OPTIONS = [7, 14, 30] as const;

function pct(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${Math.round(val * 100)}%`;
}

function secondsText(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${Math.round(val)}s`;
}

function usdText(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `$${val.toFixed(3)}`;
}

function sourceBadgeClass(sourceKind: string): string {
  if (sourceKind === "writer") {
    return "bg-emerald-50 text-emerald-700 border-emerald-200";
  }
  if (sourceKind === "bank_fallback") {
    return "bg-amber-50 text-amber-800 border-amber-200";
  }
  return "bg-surface-elevated text-text-secondary border-surface-border";
}

function sourceLabel(sourceKind: string): string {
  if (sourceKind === "writer") return "Writer";
  if (sourceKind === "bank_fallback") return "Bank fallback";
  if (sourceKind === "scheduled") return "Scheduled";
  return "Missing";
}

export default function GuessQualityPage() {
  usePageTracking({
    pageType: "admin_guess_quality",
    pageTitle: "Daily Game Quality",
  });
  useScrollDepth({ pageType: "admin_guess_quality" });
  useEngagementTime({ pageType: "admin_guess_quality" });

  const { secret } = useAdminAuth();
  const [days, setDays] = useState<number>(14);
  const [expandedDay, setExpandedDay] = useState<string | null>(null);

  const swrKey = secret ? ["guess-quality", days, secret] : null;
  const { data, error, isLoading, mutate } = useSWR<GuessQualityResponse>(
    swrKey,
    () =>
      adminFetchJSON<GuessQualityResponse>(
        `/api/guess/admin/quality?days=${days}`,
        secret
      ),
    { revalidateOnFocus: false }
  );

  const summary = data?.summary;
  const rows = data?.rows ?? [];
  const ratingsUnavailable = data?.ratings_available === false;
  const ownerRatingsUnavailable = data?.owner_ratings_available === false;

  const headerStatus: "good" | "warning" | "critical" | "loading" | "unauthorized" = !secret
    ? "unauthorized"
    : isLoading && !data
      ? "loading"
      : error
        ? isAdminAuthError(error)
          ? "unauthorized"
          : "critical"
        : (summary && summary.fallback_days > 0) || ratingsUnavailable || ownerRatingsUnavailable
          ? "warning"
          : "good";

  const headerSummary = !secret
    ? "Owner sign-in is required to read daily game quality."
    : isLoading && !data
      ? "Loading Layer 1 and Layer 3 metrics..."
      : error
        ? error instanceof Error
          ? error.message
          : String(error)
        : summary
          ? `${summary.days_shown} PT days · ${summary.writer_days} writer, ${summary.fallback_days} fallback · ${summary.finished_games} finished`
          : "Waiting for daily sets.";

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          <PageHeader
            question="Are nightly /guess sets getting better day over day?"
            status={headerStatus}
            summary={headerSummary}
            ideal="Zero bank fallbacks, rising tap/slider engagement, and strong card & roast ratings."
            subtitle="Daily Game Quality · Layer 1 + Layer 3"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-surface-border bg-surface-card p-0.5">
            {WINDOW_OPTIONS.map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setDays(w)}
                className={`px-2.5 py-1 text-xs font-medium rounded-md transition-colors ${
                  days === w
                    ? "bg-accent-primary text-white"
                    : "text-text-secondary hover:text-text-primary"
                }`}
              >
                {w}d
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => mutate()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-primary hover:bg-surface-elevated"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {error ? (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
          Failed to load game quality data: {error instanceof Error ? error.message : String(error)}
        </div>
      ) : null}

      {ratingsUnavailable || ownerRatingsUnavailable ? (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900" data-testid="ratings-unavailable-banner">
          Ratings unavailable: {data?.ratings_error === "table_missing" || data?.owner_ratings_error === "table_missing"
            ? "the card ratings tables have not migrated in this environment yet (showing unavailable rather than zero)."
            : "could not read card ratings from the database right now (showing unavailable rather than zero)."}
        </div>
      ) : null}

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Sets in Window
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {summary?.days_shown ?? "—"}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            {summary ? `${summary.writer_days} writer · ${summary.fallback_days} fallback` : "Loading…"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Finished Games
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {summary?.finished_games ?? "—"}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            Aggregate board finishes
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Tap / Slider Hit
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {pct(summary?.avg_correct_share)} / {pct(summary?.slider_within_10_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            Correct vs within 10 pts
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Card Thumbs Up
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ratingsUnavailable ? "Unavailable" : pct(summary?.card_up_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            {ratingsUnavailable
              ? "Ratings unavailable"
              : summary
                ? `${summary.card_up} up / ${summary.card_down} down`
                : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Roast Good+
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ratingsUnavailable ? "Unavailable" : pct(summary?.roast_good_plus_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            {ratingsUnavailable
              ? "Ratings unavailable"
              : summary
                ? `${summary.roast_good_plus} of ${summary.roast_total} faces`
                : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-muted uppercase tracking-wide">
            Owner Gold Ratings
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ownerRatingsUnavailable ? "Unavailable" : (summary?.owner_ratings_total ?? "—")}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary">
            {ownerRatingsUnavailable ? "Ratings unavailable" : "Layer 2 gold set input"}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-surface-border bg-surface-card overflow-hidden">
        <div className="px-4 py-3 border-b border-surface-border flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-text-primary">
              One Row Per PT Day
            </h2>
            <p className="text-xs text-text-muted">
              Click a day to inspect aggregate per-card accuracy, slider error, and thumbs counts. Zero player names or individual scores stored or shown.
            </p>
          </div>
          {data?.start_day && data?.end_day ? (
            <span className="text-xs text-text-muted tabular-nums">
              {data.start_day} → {rows[0]?.day && rows[0].day > data.end_day ? `${rows[0].day} (incl. draft)` : data.end_day}
            </span>
          ) : null}
        </div>

        {isLoading && rows.length === 0 ? (
          <div className="p-8 text-center text-sm text-text-muted">
            Loading daily game quality…
          </div>
        ) : rows.length === 0 ? (
          <div className="p-8 text-center text-sm text-text-muted">
            No /guess editions recorded in this {days}-day window yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-surface-border bg-surface-elevated text-text-secondary">
                  <th className="py-2 px-2 font-medium">Day</th>
                  <th className="py-2 px-2 font-medium">Source &amp; Writer</th>
                  <th className="py-2 px-2 font-medium">L1 Restate / 2nd Look</th>
                  <th className="py-2 px-2 font-medium">L2 Judge</th>
                  <th className="py-2 px-2 font-medium">L3 Finished</th>
                  <th className="py-2 px-2 font-medium">Tap / ≤10</th>
                  <th className="py-2 px-2 font-medium">Card Votes</th>
                  <th className="py-2 px-2 font-medium">Roast Faces</th>
                  <th className="py-2 px-2 font-medium">Time / Ret</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-surface-border">
                {rows.map((row) => {
                  const isExpanded = expandedDay === row.day;
                  return (
                    <Fragment key={row.day}>
                      <tr
                        onClick={() =>
                          setExpandedDay((prev) =>
                            prev === row.day ? null : row.day
                          )
                        }
                        className="cursor-pointer hover:bg-surface-elevated/60 transition-colors"
                      >
                        <td className="py-2.5 px-2 whitespace-nowrap">
                          <div className="flex items-center gap-1 font-medium text-text-primary tabular-nums">
                            {isExpanded ? (
                              <ChevronDown className="w-3.5 h-3.5 text-text-muted" />
                            ) : (
                              <ChevronRight className="w-3.5 h-3.5 text-text-muted" />
                            )}
                            <span>{row.day}</span>
                          </div>
                          <div className="pl-4 text-[11px] text-text-muted">
                            {row.status}
                          </div>
                        </td>

                        <td className="py-2.5 px-2">
                          <div className="flex flex-wrap items-center gap-1">
                            <span
                              className={`inline-flex items-center rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${sourceBadgeClass(
                                row.source_kind
                              )}`}
                            >
                              {sourceLabel(row.source_kind)}
                            </span>
                            <span className="font-mono text-[10px] text-text-secondary">
                              {row.writer_version}
                            </span>
                          </div>
                          <div className="mt-0.5 text-[11px] text-text-muted tabular-nums">
                            {row.layer1.cards_written}+{row.layer1.spares_written}sp · {usdText(row.layer1.estimated_cost_usd)}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {pct(row.layer1.plain_restatement_share)} ({row.layer1.our_cards_count} ours)
                          </div>
                          <div className="text-[11px] text-text-muted">
                            2nd: {row.layer1.second_look_calls}c · {row.layer1.second_look_refused} ref
                            {row.layer1.second_look_errors > 0
                              ? ` · ${row.layer1.second_look_errors} err`
                              : ""}
                          </div>
                        </td>

                        <td className="py-2.5 px-2">
                          <div className="text-text-secondary">
                            {row.layer2.judge_score ?? "Pending"}
                          </div>
                          <div className="text-[11px] text-text-muted tabular-nums">
                            {ownerRatingsUnavailable ? "Ratings unavailable" : `${row.layer3.owner_ratings_count} owner`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="font-medium text-text-primary">
                            {row.layer3.finished_games} ({row.layer3.total_boards}b)
                          </div>
                          <div
                            className="text-[11px] text-text-muted"
                            title={row.layer3.finish_rate_note}
                          >
                            Fin: {pct(row.layer3.finish_rate)}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {pct(row.layer3.avg_correct_share)} tap
                          </div>
                          <div className="text-[11px] text-text-muted">
                            {pct(row.layer3.slider_within_10_share)} ≤10
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {ratingsUnavailable ? "Unavailable" : pct(row.layer3.card_up_share)}
                          </div>
                          <div className="text-[11px] text-text-muted">
                            {ratingsUnavailable ? "Ratings unavailable" : `${row.layer3.card_up}↑/${row.layer3.card_down}↓`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {ratingsUnavailable ? "Unavailable" : pct(row.layer3.roast_good_plus_share)}
                          </div>
                          <div className="text-[11px] text-text-muted">
                            {ratingsUnavailable ? "Ratings unavailable" : `${row.layer3.roast_good_plus}/${row.layer3.roast_total} good+`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary">
                            {secondsText(row.layer3.median_total_seconds)}
                          </div>
                          <div className="text-[11px] text-text-muted">
                            {pct(row.layer3.next_day_return_floor_share)} ret
                          </div>
                        </td>
                      </tr>

                      {isExpanded ? (
                        <tr className="bg-surface-elevated/40">
                          <td colSpan={9} className="p-3">
                            {row.layer3.per_card.length === 0 ? (
                              <div className="text-xs text-text-muted py-2">
                                No per-card snapshot stored for this day yet.
                              </div>
                            ) : (
                              <div className="overflow-x-auto rounded-lg border border-surface-border bg-surface-card">
                                <table className="w-full text-left text-[11px]">
                                  <thead>
                                    <tr className="border-b border-surface-border bg-surface-elevated text-text-secondary">
                                      <th className="py-2 px-2.5 font-medium">Step</th>
                                      <th className="py-2 px-2.5 font-medium">Kind / Topic</th>
                                      <th className="py-2 px-2.5 font-medium">Card</th>
                                      <th className="py-2 px-2.5 font-medium">Responses</th>
                                      <th className="py-2 px-2.5 font-medium">Hit / ≤10</th>
                                      <th className="py-2 px-2.5 font-medium">Card Votes</th>
                                      <th className="py-2 px-2.5 font-medium">Roast Faces</th>
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-surface-border">
                                    {row.layer3.per_card.map((card) => (
                                      <tr key={card.card_id}>
                                        <td className="py-1.5 px-2.5 uppercase text-text-muted">
                                          {card.step}
                                        </td>
                                        <td className="py-1.5 px-2.5 whitespace-nowrap text-text-secondary">
                                          {card.kind} · {card.topic}
                                        </td>
                                        <td className="py-1.5 px-2.5 text-text-primary max-w-md truncate">
                                          {card.prompt || card.card_id}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary">
                                          {card.responses}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-primary">
                                          {card.correct_share !== null
                                            ? pct(card.correct_share)
                                            : pct(card.within_10_share)}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary">
                                          {ratingsUnavailable ? "Unavailable" : `${card.card_up}↑ / ${card.card_down}↓`}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary">
                                          {ratingsUnavailable
                                            ? "Unavailable"
                                            : card.roast_total > 0
                                              ? `${card.roast_good_plus}/${card.roast_total} good+`
                                              : "—"}
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            )}
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
