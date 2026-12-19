"use client";

/**
 * #14353 & #12288 — Owner-only list of today's proposed machinery groupings
 * (`/admin/groupings-preview`, inside AdminAuthProvider) with one-screen
 * Keep/Kill + why buttons, daily keep rate, and 227: A Diversity Report preview.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { usePageTracking, useScrollDepth, useEngagementTime } from "@/hooks";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import { MachineryDiscoverCard } from "@/components/collections/MachinerySectionRenderer";
import {
  MachineryProposalFeedbackBar,
  ProposedGroupingBadge,
} from "@/components/discover/MachineryProposalControls";
import {
  describeProposalChangesSinceVerdict,
  extractKitPreviewProposals,
  extractProposedGroupingsFromFeed,
  shouldReaskKeptProposal,
  sortProposalsNewestFirst,
  type ExtractedProposedGrouping,
  type KitPreviewPage,
  type MachineryProposalVerdict,
} from "@/lib/machineryProposals";
import {
  PreviewGroupingColumn,
  type MachineryPreviewEntry,
} from "@/components/collections/MachineryPreviewColumn";
import type { FeedItem } from "@/lib/types";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface MachineryPreviewResponse {
  public_switch_enabled: boolean;
  count: number;
  items: MachineryPreviewEntry[];
}

interface ProposalDayRow {
  day: string;
  keep: number;
  kill: number;
  total: number;
  keep_rate: number | null;
}

interface ProposalSummaryResponse {
  today: string;
  today_verdicts: Record<string, MachineryProposalVerdict>;
  latest_verdicts?: Record<string, MachineryProposalVerdict>;
  by_day: ProposalDayRow[];
  overall: {
    keep: number;
    kill: number;
    total: number;
    keep_rate: number | null;
  };
  total_rows: number;
}

const PREVIEW_CANDIDATE_SLUGS = [
  "machinery-nfl-week",
  "machinery-oscars-best-picture",
  "machinery-2028-presidential",
  "machinery-fed-and-macro",
  "machinery-nba-night",
] as const;

export default function AdminGroupingsPreviewPage() {
  // Keep AdminAuthProvider comment/contract explicit for page guard.
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return <GroupingsPreviewBody />;
}

function buildClientErrorEntry(
  slug: string,
  code: string,
  message: string
): MachineryPreviewEntry {
  return {
    slug,
    status: "error",
    error: message,
    error_code: code,
    definition: { slug, name: slug, category: "", kicker: "", footer: "" },
    feed_item: null,
    container: null,
    diversity_report: null,
  };
}

function GroupingsPreviewBody() {
  const { secret, clearSecret } = useAdminAuth();
  const [tab, setTab] = useState<"proposals" | "diversity">("proposals");
  const [filterMode, setFilterMode] = useState<"all" | "unanswered">("unanswered");
  const [viewport, setViewport] = useState<"390" | "1280">("390");

  const [proposals, setProposals] = useState<ExtractedProposedGrouping[]>([]);
  const [verdicts, setVerdicts] = useState<Record<string, MachineryProposalVerdict>>({});
  const [summary, setSummary] = useState<ProposalSummaryResponse | null>(null);
  const [loadingProposals, setLoadingProposals] = useState(true);
  const [proposalsError, setProposalsError] = useState<string | null>(null);
  const [kitPreviewError, setKitPreviewError] = useState<string | null>(null);

  const [publicSwitchEnabled, setPublicSwitchEnabled] = useState(false);
  const [itemsBySlug, setItemsBySlug] = useState<Record<string, MachineryPreviewEntry>>({});
  const [loadingBySlug, setLoadingBySlug] = useState<Record<string, boolean>>({});

  const loadProposals = useCallback(async () => {
    setLoadingProposals(true);
    setProposalsError(null);
    try {
      let kitFetchError = false;
      const kitPromise = adminFetchJSON<{ status?: string; error?: string; pages?: KitPreviewPage[] }>(
        "/api/containers/preview/kit-pages",
        secret
      ).catch((err) => {
        if (isAdminAuthError(err)) {
          throw err;
        }
        kitFetchError = true;
        return null;
      });
      const [feedRes, feedbackRes, kitRes] = await Promise.all([
        fetch(`${API_URL}/api/feed?limit=80&machinery=1`, { cache: "no-store" }),
        adminFetchJSON<ProposalSummaryResponse>(
          "/api/admin/ranking-judgments/machinery-proposals",
          secret
        ),
        kitPromise,
      ]);
      if (!feedRes.ok) {
        throw new Error(`Feed returned ${feedRes.status}`);
      }
      const feedJson = (await feedRes.json()) as { items?: FeedItem[] };
      const feedProposals = extractProposedGroupingsFromFeed(feedJson.items);
      const seenIds = new Set(feedProposals.map((p) => p.grouping_id));
      const kitPayloadFailed = kitFetchError || kitRes === null || kitRes.status === "error";
      if (kitPayloadFailed) {
        setKitPreviewError("Kit preview proposals could not load.");
      } else {
        setKitPreviewError(null);
      }
      setProposals((prev) => {
        const kitProposals = !kitPayloadFailed
          ? extractKitPreviewProposals(kitRes?.pages)
          : prev.filter((p) => Boolean(p.kit_preview));
        return [
          ...feedProposals,
          ...kitProposals.filter((p) => !seenIds.has(p.grouping_id)),
        ];
      });
      setSummary(feedbackRes);
      setVerdicts(feedbackRes.latest_verdicts ?? feedbackRes.today_verdicts ?? {});
    } catch (err) {
      if (isAdminAuthError(err)) {
        clearSecret({ rejected: true });
        return;
      }
      setProposalsError(
        err instanceof Error ? err.message : "Failed to load today's proposed groupings."
      );
    } finally {
      setLoadingProposals(false);
    }
  }, [secret, clearSecret]);

  useEffect(() => {
    void loadProposals();
  }, [loadProposals]);

  const loadSlug = useCallback(
    async (slug: string) => {
      setLoadingBySlug((prev) => ({ ...prev, [slug]: true }));
      try {
        const res = await adminFetchJSON<MachineryPreviewResponse>(
          `/api/containers/preview/machinery?slugs=${encodeURIComponent(slug)}`,
          secret
        );
        setPublicSwitchEnabled(Boolean(res.public_switch_enabled));
        const match =
          (res.items ?? []).find((it) => it.slug === slug) ?? (res.items ?? [])[0];
        if (match) {
          setItemsBySlug((prev) => ({ ...prev, [slug]: match }));
        } else {
          setItemsBySlug((prev) => ({
            ...prev,
            [slug]: buildClientErrorEntry(
              slug,
              "empty_response",
              `Preview response omitted ${slug}.`
            ),
          }));
        }
      } catch (err) {
        if (isAdminAuthError(err)) {
          clearSecret({ rejected: true });
          return;
        }
        setItemsBySlug((prev) => ({
          ...prev,
          [slug]: buildClientErrorEntry(
            slug,
            "request_failed",
            err instanceof Error ? err.message : `Failed to load ${slug}.`
          ),
        }));
      } finally {
        setLoadingBySlug((prev) => ({ ...prev, [slug]: false }));
      }
    },
    [secret, clearSecret]
  );

  const loadDiversityAll = useCallback(() => {
    void Promise.all(PREVIEW_CANDIDATE_SLUGS.map((slug) => loadSlug(slug)));
  }, [loadSlug]);

  useEffect(() => {
    if (tab === "diversity" && Object.keys(itemsBySlug).length === 0) {
      loadDiversityAll();
    }
  }, [tab, itemsBySlug, loadDiversityAll]);

  const changeByGrouping = useMemo(() => {
    const out: Record<string, ReturnType<typeof describeProposalChangesSinceVerdict>> = {};
    for (const p of proposals) {
      out[p.grouping_id] = describeProposalChangesSinceVerdict(p, verdicts[p.grouping_id]);
    }
    return out;
  }, [proposals, verdicts]);

  const answeredCount = useMemo(
    () =>
      proposals.filter(
        (p) => Boolean(verdicts[p.grouping_id]) && !shouldReaskKeptProposal(p, verdicts[p.grouping_id])
      ).length,
    [proposals, verdicts]
  );
  const visibleProposals = useMemo(() => {
    const filtered =
      filterMode === "unanswered"
        ? proposals.filter((p) => shouldReaskKeptProposal(p, verdicts[p.grouping_id]))
        : proposals;
    return sortProposalsNewestFirst(filtered, verdicts);
  }, [filterMode, proposals, verdicts]);

  function handleVerdictSaved(saved: MachineryProposalVerdict) {
    setVerdicts((prev) => {
      const reviewDay = saved.review_day ?? summary?.today;
      const stamped: MachineryProposalVerdict = {
        ...saved,
        ...(reviewDay ? { review_day: reviewDay } : {}),
      };
      const next = { ...prev, [saved.grouping_id]: stamped };
      setSummary((cur) => {
        if (!cur) return cur;
        const today = cur.today;
        const todayVerdicts = Object.values(next).filter((v) => v.review_day === today);
        const todayKeep = todayVerdicts.filter((v) => v.label === "keep").length;
        const todayKill = todayVerdicts.filter((v) => v.label === "kill").length;
        const todayTotal = todayKeep + todayKill;
        const otherDays = cur.by_day.filter((d) => d.day !== today);
        const todayRow: ProposalDayRow = {
          day: today,
          keep: todayKeep,
          kill: todayKill,
          total: todayTotal,
          keep_rate: todayTotal > 0 ? todayKeep / todayTotal : null,
        };
        const mergedDays = [todayRow, ...otherDays];

        const distinctVerdicts = Object.values(next);
        const totalKeep = distinctVerdicts.filter((v) => v.label === "keep").length;
        const totalKill = distinctVerdicts.filter((v) => v.label === "kill").length;
        const totalAll = totalKeep + totalKill;
        return {
          ...cur,
          today_verdicts: Object.fromEntries(
            Object.entries(next).filter(([, v]) => v.review_day === today)
          ),
          latest_verdicts: next,
          by_day: mergedDays,
          overall: {
            keep: totalKeep,
            kill: totalKill,
            total: totalAll,
            keep_rate: totalAll > 0 ? totalKeep / totalAll : null,
          },
        };
      });
      return next;
    });
  }

  const overallRateText =
    summary?.overall.keep_rate != null
      ? `All-time distinct: ${Math.round(summary.overall.keep_rate * 100)}% keep (${summary.overall.keep}/${summary.overall.total} groupings)`
      : "All-time distinct: No verdicts yet";

  return (
    <main className="min-h-screen bg-surface-primary px-3 py-5 text-text-primary sm:px-6">
      <div className="mx-auto max-w-[1360px] space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-surface-border pb-4">
          <div className="space-y-1">
            <div className="text-xs font-bold uppercase tracking-wider text-accent-brand">
              Owner-Only Proposal Review · Keep / Kill (#14353)
            </div>
            <h1 className="text-xl font-bold text-text-primary sm:text-2xl">
              Proposed Groupings Today
            </h1>
            <p className="text-xs text-text-secondary sm:text-sm">
              Every proposed grouping served on Discover today, in one list with two-tap Keep / Kill and optional why.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setTab("proposals")}
              className={`rounded-button border px-3 py-1.5 text-xs font-semibold ${
                tab === "proposals"
                  ? "border-accent-brand bg-accent-brand text-white"
                  : "border-surface-border bg-surface-card text-text-primary hover:bg-surface-elevated"
              }`}
            >
              Proposals in feed ({proposals.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("diversity")}
              className={`rounded-button border px-3 py-1.5 text-xs font-semibold ${
                tab === "diversity"
                  ? "border-accent-brand bg-accent-brand text-white"
                  : "border-surface-border bg-surface-card text-text-primary hover:bg-surface-elevated"
              }`}
            >
              227: A Diversity Report
            </button>
            <button
              type="button"
              onClick={() => setViewport((v) => (v === "390" ? "1280" : "390"))}
              className="rounded-button border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-primary hover:bg-surface-elevated"
            >
              Width: {viewport}px
            </button>
            <button
              type="button"
              onClick={() =>
                tab === "proposals" ? void loadProposals() : loadDiversityAll()
              }
              disabled={loadingProposals}
              className="rounded-button border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50"
            >
              Refresh
            </button>
          </div>
        </div>

        {tab === "proposals" ? (
          <div className="space-y-4">
            <div
              data-testid="proposals-summary-bar"
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-surface-border bg-surface-card p-3"
            >
              <div className="space-y-1">
                <div className="text-xs font-semibold text-text-primary">
                  {proposals.length} in feed · {answeredCount}/{proposals.length} answered (any day) · {overallRateText}
                </div>
                {summary && summary.by_day.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-text-secondary">
                    <span className="font-medium text-text-muted">
                      By day ({summary.by_day.reduce((acc, d) => acc + d.total, 0)} verdicts across{" "}
                      {summary.by_day.length} {summary.by_day.length === 1 ? "day" : "days"}):
                    </span>
                    {summary.by_day.map((d) => (
                      <span
                        key={d.day}
                        className="rounded-md border border-surface-border bg-surface-primary px-2 py-0.5"
                      >
                        {d.day}: {d.keep}/{d.total} (
                        {d.keep_rate != null ? `${Math.round(d.keep_rate * 100)}%` : "—"})
                      </span>
                    ))}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  data-testid="filter-all-proposals"
                  onClick={() => setFilterMode("all")}
                  className={`rounded-button border px-2.5 py-1 text-xs font-semibold ${
                    filterMode === "all"
                      ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                      : "border-surface-border bg-surface-primary text-text-secondary"
                  }`}
                >
                  All ({proposals.length})
                </button>
                <button
                  type="button"
                  data-testid="filter-unanswered-proposals"
                  onClick={() => setFilterMode("unanswered")}
                  className={`rounded-button border px-2.5 py-1 text-xs font-semibold ${
                    filterMode === "unanswered"
                      ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                      : "border-surface-border bg-surface-primary text-text-secondary"
                  }`}
                >
                  Needs answer ({Math.max(0, proposals.length - answeredCount)})
                </button>
              </div>
            </div>

            {proposalsError && (
              <div className="rounded-xl border border-accent-danger/40 bg-surface-card p-4 text-sm text-accent-danger">
                {proposalsError}
              </div>
            )}

            {kitPreviewError && (
              <div
                data-testid="kit-preview-error"
                className="rounded-xl border border-accent-danger/40 bg-surface-card p-4 text-sm text-accent-danger"
              >
                {kitPreviewError} Previously loaded previews are kept below; refresh to retry.
              </div>
            )}

            {loadingProposals && proposals.length === 0 ? (
              <div className="rounded-xl border border-surface-border bg-surface-card p-6 text-sm text-text-secondary">
                Loading today&apos;s proposed groupings…
              </div>
            ) : visibleProposals.length === 0 ? (
              <div className="rounded-xl border border-surface-border bg-surface-card p-6 text-sm text-text-secondary">
                {loadingProposals
                  ? "Refreshing proposed groupings…"
                  : proposalsError || kitPreviewError
                    ? "Proposed groupings could not be fully loaded. Refresh to retry."
                    : filterMode === "unanswered"
                      ? "Every proposal for today has an answer."
                      : "No proposed groupings returned."}
              </div>
            ) : (
              <div
                className={
                  viewport === "390"
                    ? "flex flex-wrap items-start gap-6"
                    : "grid grid-cols-1 gap-6 md:grid-cols-2"
                }
              >
                {visibleProposals.map((proposal) => {
                  const card = proposal.contract?.machinery_card ?? null;
                  const paired = proposal.contract?.paired_metric_set ?? null;
                  const kitPreview = proposal.kit_preview ?? null;
                  const saved = verdicts[proposal.grouping_id];
                  const change = changeByGrouping[proposal.grouping_id];
                  const needsReanswer = Boolean(saved && shouldReaskKeptProposal(proposal, saved));
                  const activeVerdict = saved && !needsReanswer ? saved : null;
                  return (
                    <section
                      key={proposal.grouping_id}
                      data-testid={`proposal-item-${proposal.grouping_id}`}
                      className={
                        viewport === "390"
                          ? "w-full max-w-[390px] shrink-0 space-y-1.5"
                          : "w-full space-y-1.5"
                      }
                    >
                      <div className="flex items-center justify-between gap-2">
                        <ProposedGroupingBadge />
                        <span className="truncate text-[11px] text-text-muted">
                          {proposal.member_ids.length} members · {proposal.slug}
                        </span>
                      </div>
                      {card?.form_id === "paired_stage_bars" && paired ? (
                        <AwardCategoryPairedCard set={paired} surface="discover" />
                      ) : card ? (
                        <MachineryDiscoverCard card={card} />
                      ) : kitPreview ? (
                        <div
                          data-testid={`kit-preview-card-${proposal.slug}`}
                          className="space-y-2 rounded-xl border border-surface-border bg-surface-card p-3.5"
                        >
                          {kitPreview.kicker && (
                            <div className="text-[11px] font-bold uppercase tracking-wider text-accent-brand">
                              {kitPreview.kicker} · Preview-Only Proposal
                            </div>
                          )}
                          <h2 className="text-base font-bold text-text-primary">
                            {proposal.title}
                          </h2>
                          {kitPreview.caption && (
                            <p className="text-xs text-text-secondary">
                              {kitPreview.caption}
                            </p>
                          )}
                          {Array.isArray(kitPreview.sections) && kitPreview.sections.length > 0 && (
                            <ul className="space-y-1 border-t border-surface-border pt-2 text-xs text-text-secondary">
                              {kitPreview.sections.map((sec, idx) => (
                                <li key={sec.id ?? idx} className="flex items-baseline justify-between gap-2">
                                  <span className="font-medium text-text-primary">
                                    {sec.common_headline || sec.variant || `Section ${idx + 1}`}
                                  </span>
                                  {sec.stat_caption && (
                                    <span className="text-[11px] text-text-muted">{sec.stat_caption}</span>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ) : null}
                      {needsReanswer && change?.summaryText ? (
                        <div
                          data-testid="proposal-changed-notice"
                          className="rounded-lg border border-accent-warning/40 bg-surface-elevated px-2.5 py-1.5 text-[11px] text-text-primary"
                        >
                          <span className="font-semibold">
                            Changed since {saved.label === "keep" ? "Keep" : "Kill"}
                            {saved.review_day ? ` on ${saved.review_day}` : ""}:
                          </span>{" "}
                          {change.summaryText}
                        </div>
                      ) : activeVerdict?.review_day ? (
                        <div
                          data-testid="proposal-remembered-meta"
                          className="text-[11px] text-text-secondary"
                        >
                          Answered {activeVerdict.label === "keep" ? "Keep" : "Kill"} on{" "}
                          {activeVerdict.review_day}
                        </div>
                      ) : null}
                      <MachineryProposalFeedbackBar
                        groupingId={proposal.grouping_id}
                        title={proposal.title}
                        memberIds={proposal.member_ids}
                        memberNames={proposal.member_names}
                        verdict={activeVerdict}
                        secret={secret}
                        onSaved={handleVerdictSaved}
                      />
                    </section>
                  );
                })}
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            <div className="text-xs font-semibold text-text-secondary">
              Public switch: {publicSwitchEnabled ? "ON" : "OFF"} · Candidate preview ({PREVIEW_CANDIDATE_SLUGS.length} slugs)
            </div>
            <div
              className={
                viewport === "390"
                  ? "flex flex-wrap items-start gap-6"
                  : "space-y-10"
              }
            >
              {PREVIEW_CANDIDATE_SLUGS.map((slug) => {
                const entry = itemsBySlug[slug];
                if (!entry) {
                  return (
                    <section
                      key={slug}
                      data-testid={`machinery-loading-${slug}`}
                      className={
                        viewport === "390"
                          ? "w-full max-w-[390px] rounded-card border border-surface-border bg-surface-card p-6 text-sm text-text-secondary"
                          : "w-full rounded-card border border-surface-border bg-surface-card p-6 text-sm text-text-secondary"
                      }
                    >
                      {loadingBySlug[slug] ? `Loading ${slug}…` : slug}
                    </section>
                  );
                }
                return (
                  <PreviewGroupingColumn
                    key={slug}
                    entry={entry}
                    viewport={viewport}
                    onRetry={() => void loadSlug(slug)}
                  />
                );
              })}
            </div>
          </div>
        )}
      </div>
    </main>
  );
}
