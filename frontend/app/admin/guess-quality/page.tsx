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
  down_unknown_subject: number;
  down_too_hard: number;
  down_too_obvious: number;
  down_confusing: number;
  down_not_interesting: number;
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
    down_unknown_subject: number;
    down_too_hard: number;
    down_too_obvious: number;
    down_confusing: number;
    down_not_interesting: number;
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
    down_unknown_subject: number;
    down_too_hard: number;
    down_too_obvious: number;
    down_confusing: number;
    down_not_interesting: number;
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
  if (sourceKind === "bank_fallback") return "Stock cards";
  if (sourceKind === "scheduled") return "Scheduled";
  return "Missing";
}

function formatFallbackReason(reason: string | null | undefined): string | null {
  if (!reason) return null;
  if (reason === "no_written_draft") return "Why: no written draft was staged";
  if (reason.startsWith("writer_failed:")) {
    const detail = reason.slice("writer_failed:".length).trim();
    return detail ? `Why: writer failed (${detail})` : "Why: writer failed";
  }
  if (reason.startsWith("draft_freeze_failed:")) {
    const detail = reason.slice("draft_freeze_failed:".length).trim();
    return detail ? `Why: draft freeze failed (${detail})` : "Why: draft freeze failed";
  }
  return `Why: ${reason}`;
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
            question="Are nightly sets getting better day over day?"
            status={headerStatus}
            summary={headerSummary}
            ideal="Zero bank fallbacks, rising tap and within-10 accuracy, and strong card & roast ratings."
            subtitle="Daily Game Quality · PT Days"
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
                    ? "bg-text-primary text-surface-card"
                    : "text-text-secondary-strong hover:text-text-primary"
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
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Days shown
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {summary?.days_shown ?? "—"}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            {summary ? `${summary.writer_days} writer · ${summary.fallback_days} fallback` : "Loading…"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Finished games
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {summary?.finished_games ?? "—"}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            Completed boards
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Guesses within 10 points
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {pct(summary?.avg_correct_share)} / {pct(summary?.slider_within_10_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            Exact tap vs within 10 points
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Cards rated thumbs up
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ratingsUnavailable ? "Unavailable" : pct(summary?.card_up_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            {ratingsUnavailable
              ? "Ratings unavailable"
              : summary
                ? `${summary.card_up} up / ${summary.card_down} down`
                : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Roast lines rated good or better
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ratingsUnavailable ? "Unavailable" : pct(summary?.roast_good_plus_share)}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            {ratingsUnavailable
              ? "Ratings unavailable"
              : summary
                ? `${summary.roast_good_plus} of ${summary.roast_total} faces`
                : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-surface-border bg-surface-card p-3.5">
          <div className="text-[11px] font-medium text-text-secondary-strong uppercase tracking-wide">
            Cards you rated
          </div>
          <div className="mt-1 text-xl font-semibold text-text-primary tabular-nums">
            {ownerRatingsUnavailable ? "Unavailable" : (summary?.owner_ratings_total ?? "—")}
          </div>
          <div className="mt-0.5 text-xs text-text-secondary-strong">
            {ownerRatingsUnavailable ? "Ratings unavailable" : "Owner review ratings"}
          </div>
        </div>
      </div>

      <p className="text-xs text-text-secondary-strong" data-testid="good-day-guide">
        A good day: the writer builds all sets with zero fallbacks, most players tap accurately or land within 10 points, and card and roast ratings stay high.
      </p>

      <div className="rounded-xl border border-surface-border bg-surface-card overflow-hidden">
        <div className="px-4 py-3 border-b border-surface-border flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-text-primary">
              One Row Per PT Day
            </h2>
            <p className="text-xs text-text-secondary-strong">
              Click a day to inspect per-card accuracy, guesses within 10 points, and rating counts. Zero player names or individual scores stored or shown.
            </p>
          </div>
          {data?.start_day && data?.end_day ? (
            <span className="text-xs text-text-secondary-strong tabular-nums">
              {data.start_day} → {rows[0]?.day && rows[0].day > data.end_day ? `${rows[0].day} (incl. draft)` : data.end_day} PT
            </span>
          ) : null}
        </div>

        {isLoading && rows.length === 0 ? (
          <div className="p-8 text-center text-sm text-text-secondary-strong">
            Loading daily game quality…
          </div>
        ) : rows.length === 0 ? (
          <div className="p-8 text-center text-sm text-text-secondary-strong">
            No daily editions recorded in this {days}-day PT window yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-surface-border bg-surface-elevated text-text-secondary-strong">
                  <th className="py-2 px-2 font-medium">Day (PT)</th>
                  <th className="py-2 px-2 font-medium">Source &amp; Writer</th>
                  <th className="py-2 px-2 font-medium">Writer &amp; Second Look</th>
                  <th className="py-2 px-2 font-medium">Your Check</th>
                  <th className="py-2 px-2 font-medium">Finished</th>
                  <th className="py-2 px-2 font-medium">Exact / Within 10</th>
                  <th className="py-2 px-2 font-medium">Card Ratings</th>
                  <th className="py-2 px-2 font-medium">Roast Ratings</th>
                  <th className="py-2 px-2 font-medium">Time / Next Day</th>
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
                            <span>{row.day} PT</span>
                          </div>
                          <div className="pl-4 text-[11px] text-text-secondary-strong">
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
                            <span className="font-mono text-[10px] text-text-secondary-strong">
                              {row.writer_version}
                            </span>
                          </div>
                          <div className="mt-0.5 text-[11px] text-text-secondary-strong tabular-nums">
                            {row.layer1.cards_written} cards + {row.layer1.spares_written} spares · {usdText(row.layer1.estimated_cost_usd)}
                          </div>
                          {row.layer1.fallback_reason ? (
                            <div
                              data-testid="fallback-reason"
                              className="mt-0.5 text-[11px] text-amber-800"
                              title={row.layer1.fallback_reason}
                            >
                              {formatFallbackReason(row.layer1.fallback_reason)}
                            </div>
                          ) : null}
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {pct(row.layer1.plain_restatement_share)} restatement ({row.layer1.our_cards_count} original)
                          </div>
                          <div className="text-[11px] text-text-secondary-strong">
                            2nd look: {row.layer1.second_look_calls} calls · {row.layer1.second_look_refused} refused
                            {row.layer1.second_look_errors > 0
                              ? ` · ${row.layer1.second_look_errors} err`
                              : ""}
                          </div>
                        </td>

                        <td className="py-2.5 px-2">
                          <div className="text-text-secondary-strong tabular-nums">
                            {row.layer2.judge_score !== null
                              ? `${row.layer2.judge_score}/100 judge`
                              : "Check pending"}
                          </div>
                          <div className="text-[11px] text-text-secondary-strong tabular-nums">
                            {ownerRatingsUnavailable ? "Ratings unavailable" : `${row.layer3.owner_ratings_count} rated by you`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="font-medium text-text-primary">
                            {row.layer3.finished_games} ({row.layer3.total_boards} boards)
                          </div>
                          <div
                            className="text-[11px] text-text-secondary-strong"
                            title={row.layer3.finish_rate_note}
                          >
                            Finished: {pct(row.layer3.finish_rate)}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {pct(row.layer3.avg_correct_share)} exact
                          </div>
                          <div className="text-[11px] text-text-secondary-strong">
                            {pct(row.layer3.slider_within_10_share)} within 10
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {ratingsUnavailable ? "Unavailable" : pct(row.layer3.card_up_share)}
                          </div>
                          <div className="text-[11px] text-text-secondary-strong">
                            {ratingsUnavailable ? "Ratings unavailable" : `${row.layer3.card_up} up / ${row.layer3.card_down} down`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary font-medium">
                            {ratingsUnavailable ? "Unavailable" : pct(row.layer3.roast_good_plus_share)}
                          </div>
                          <div className="text-[11px] text-text-secondary-strong">
                            {ratingsUnavailable ? "Ratings unavailable" : `${row.layer3.roast_good_plus}/${row.layer3.roast_total} good or better`}
                          </div>
                        </td>

                        <td className="py-2.5 px-2 tabular-nums">
                          <div className="text-text-primary">
                            {secondsText(row.layer3.median_total_seconds)}
                          </div>
                          <div className="text-[11px] text-text-secondary-strong">
                            {pct(row.layer3.next_day_return_floor_share)} next day
                          </div>
                        </td>
                      </tr>

                      {isExpanded ? (
                        <tr className="bg-surface-elevated/40">
                          <td colSpan={9} className="p-3">
                            {row.layer3.per_card.length === 0 ? (
                              <div className="text-xs text-text-secondary-strong py-2">
                                No per-card breakdown stored for this day yet.
                              </div>
                            ) : (
                              <div className="overflow-x-auto rounded-lg border border-surface-border bg-surface-card">
                                <table className="w-full text-left text-[11px]">
                                  <thead>
                                    <tr className="border-b border-surface-border bg-surface-elevated text-text-secondary-strong">
                                      <th className="py-2 px-2.5 font-medium">Step</th>
                                      <th className="py-2 px-2.5 font-medium">Kind / Topic</th>
                                      <th className="py-2 px-2.5 font-medium">Card</th>
                                      <th className="py-2 px-2.5 font-medium">Responses</th>
                                      <th className="py-2 px-2.5 font-medium">Hit / ≤10</th>
                                      <th className="py-2 px-2.5 font-medium">Card Ratings</th>
                                      <th className="py-2 px-2.5 font-medium">Roast Ratings</th>
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-surface-border">
                                    {row.layer3.per_card.map((card) => (
                                      <tr key={card.card_id}>
                                        <td className="py-1.5 px-2.5 uppercase text-text-secondary-strong">
                                          {card.step}
                                        </td>
                                        <td className="py-1.5 px-2.5 whitespace-nowrap text-text-secondary-strong">
                                          {card.kind} · {card.topic}
                                        </td>
                                        <td className="py-1.5 px-2.5 text-text-primary max-w-md truncate">
                                          {card.prompt || card.card_id}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary-strong">
                                          {card.responses}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-primary">
                                          {card.correct_share !== null
                                            ? pct(card.correct_share)
                                            : pct(card.within_10_share)}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary-strong">
                                          {ratingsUnavailable ? (
                                            "Unavailable"
                                          ) : (
                                            <div>
                                              <div>{`${card.card_up} up / ${card.card_down} down`}</div>
                                              {(card.down_unknown_subject > 0 ||
                                                card.down_too_hard > 0 ||
                                                card.down_too_obvious > 0 ||
                                                card.down_confusing > 0 ||
                                                card.down_not_interesting > 0) && (
                                                <div
                                                  className="text-[11px] text-text-muted mt-0.5"
                                                  data-testid={`down-reasons-${card.card_id}`}
                                                >
                                                  {[
                                                    card.down_unknown_subject > 0
                                                      ? `${card.down_unknown_subject} unknown subject`
                                                      : null,
                                                    card.down_too_hard > 0
                                                      ? `${card.down_too_hard} too hard`
                                                      : null,
                                                    card.down_too_obvious > 0
                                                      ? `${card.down_too_obvious} too obvious`
                                                      : null,
                                                    card.down_confusing > 0
                                                      ? `${card.down_confusing} confusing`
                                                      : null,
                                                    card.down_not_interesting > 0
                                                      ? `${card.down_not_interesting} not interesting`
                                                      : null,
                                                  ]
                                                    .filter(Boolean)
                                                    .join(" · ")}
                                                </div>
                                              )}
                                            </div>
                                          )}
                                        </td>
                                        <td className="py-1.5 px-2.5 tabular-nums text-text-secondary-strong">
                                          {ratingsUnavailable
                                            ? "Unavailable"
                                            : card.roast_total > 0
                                              ? `${card.roast_good_plus}/${card.roast_total} good or better`
                                              : <span className="text-text-muted">—</span>}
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
