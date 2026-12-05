"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON } from "@/lib/adminFetch";
import {
  type ClaimTruthCardData,
  type ComparePairCardData,
  type DailyFlaggedList,
  type KeepFixDropCardData,
  type OwnerLabelBatchResults,
  type OwnerLabelCardRow,
  type OwnerLabelHelperSetRow,
  type OwnerLabelResultsResponse,
  answerBadgeClass,
  formatAnswerLabel,
  formatLabelResultTimestampPT,
  formatOwnerMatchSummary,
  ownerLabelResultsPath,
} from "@/lib/ranking/unifiedLabelSession";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";

function cardHeadline(row: OwnerLabelCardRow): string {
  if (row.kind === "claim_truth") {
    const c = row.card as ClaimTruthCardData;
    return c.claim_text || c.title || row.item_key;
  }
  if (row.kind === "compare_pair") {
    const c = row.card as ComparePairCardData;
    return `${c.card_a?.title || "Card A"} vs. ${c.card_b?.title || "Card B"}`;
  }
  const c = row.card as KeepFixDropCardData;
  return c.title || row.item_key;
}

function cardContextLine(row: OwnerLabelCardRow): string | null {
  if (row.kind === "claim_truth") {
    const c = row.card as ClaimTruthCardData;
    return [c.title, c.category, c.date_line].filter(Boolean).join(" · ") || null;
  }
  if (row.kind === "compare_pair") {
    const c = row.card as ComparePairCardData;
    return c.context_line || null;
  }
  const c = row.card as KeepFixDropCardData;
  return [c.category, c.date_line, c.headline].filter(Boolean).join(" · ") || null;
}

function flaggedStatusBadgeClass(status: string): string {
  if (status === "updated") {
    return "border-accent-success/40 bg-accent-success/10 text-accent-success";
  }
  if (status === "left_discover") {
    return "border-surface-border bg-surface-elevated text-text-primary";
  }
  return "border-accent-warning/40 bg-accent-warning/10 text-accent-warning";
}

function SetMetricCells({ setRow }: { setRow: OwnerLabelHelperSetRow | undefined }) {
  if (!setRow) {
    return (
      <>
        <td className="px-3 py-2 text-text-secondary-strong">0</td>
        <td className="px-3 py-2 text-text-muted">—</td>
        <td className="px-3 py-2 text-text-muted">—</td>
        <td className="px-3 py-2 text-text-muted">—</td>
        <td className="px-3 py-2 text-text-muted">—</td>
        <td className="px-3 py-2 text-text-muted">—</td>
      </>
    );
  }
  const pct =
    setRow.peer_agreement_rate == null
      ? "—"
      : `${Math.round(setRow.peer_agreement_rate * 100)}%`;
  const ownerMatch = formatOwnerMatchSummary(setRow);
  const ownerTitle =
    setRow.owner_overlap_items && setRow.owner_binary_agreement_rate != null
      ? `Pos/Neg match: ${Math.round(setRow.owner_binary_agreement_rate * 100)}% (${setRow.owner_binary_matched_items ?? 0}/${setRow.owner_overlap_items})`
      : undefined;
  const lastAnswer = formatLabelResultTimestampPT(setRow.last_answered_at);
  return (
    <>
      <td className="px-3 py-2 font-medium text-text-primary">
        {setRow.done_count} / {setRow.total_items}
      </td>
      <td className="px-3 py-2 text-text-primary">
        {setRow.planted_caught} / {setRow.planted_seen}
      </td>
      <td className="px-3 py-2 text-text-primary">
        {setRow.false_alarms} / {setRow.known_clean_seen}
      </td>
      <td
        className={`px-3 py-2 ${
          pct === "—" ? "text-text-muted" : "text-text-primary"
        }`}
      >
        {pct}
      </td>
      <td
        title={ownerTitle}
        className={`px-3 py-2 ${
          ownerMatch === "—" ? "text-text-muted" : "text-text-primary"
        }`}
      >
        {ownerMatch}
      </td>
      <td
        className={`px-3 py-2 ${
          lastAnswer === "—" ? "text-text-muted" : "text-text-secondary-strong"
        }`}
      >
        {lastAnswer}
      </td>
    </>
  );
}

export default function OwnerLabelResultsPage() {
  return (
    <AdminAuthProvider minLevel="owner">
      <OwnerLabelResultsView />
    </AdminAuthProvider>
  );
}

function OwnerLabelResultsView() {
  usePageTracking({ pageType: "admin_dashboard", pageTitle: "Helper Labeling Results" });
  useScrollDepth({ pageType: "admin_dashboard" });
  useEngagementTime({ pageType: "admin_dashboard" });

  const { secret, accessLevel, email } = useAdminAuth();
  const isOwner = accessLevel === "owner";

  const [data, setData] = useState<OwnerLabelResultsResponse | null>(null);
  const [selectedBatchId, setSelectedBatchId] = useState<string>("label-claim-v1");
  const [copiedDay, setCopiedDay] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const copyIssueText = useCallback(async (dayList: DailyFlaggedList) => {
    try {
      if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
        setCopiedDay(null);
        return;
      }
      await navigator.clipboard.writeText(dayList.issue_markdown);
      setCopiedDay(dayList.day);
    } catch {
      setCopiedDay(null);
    }
  }, []);

  const loadResults = useCallback(async () => {
    if (!isOwner) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await adminFetchJSON<OwnerLabelResultsResponse>(
        ownerLabelResultsPath(),
        secret,
      );
      setData(res);
      if (
        res.batches.length &&
        !res.batches.some((b) => b.batch_id === selectedBatchId)
      ) {
        setSelectedBatchId(res.batches[0].batch_id);
      }
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Could not load helper results");
    } finally {
      setLoading(false);
    }
  }, [isOwner, secret, selectedBatchId]);

  useEffect(() => {
    void loadResults();
  }, [loadResults]);

  if (!isOwner) {
    return (
      <div className="mx-auto max-w-xl px-4 py-8">
        <div className="rounded-xl border border-surface-border bg-surface-card p-6">
          <h1 className="text-lg font-semibold text-text-primary">
            Owner access required
          </h1>
          <p className="mt-2 text-sm text-text-secondary">
            Only the signed-in owner account can view helper labeling results and per-card answers.
          </p>
        </div>
      </div>
    );
  }

  const activeBatch: OwnerLabelBatchResults | null =
    data?.batches.find((b) => b.batch_id === selectedBatchId) ??
    data?.batches[0] ??
    null;

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Owner Review · Labeling Quality
          </p>
          <h1 className="mt-0.5 text-xl font-semibold text-text-primary">
            Helper Labeling Results
          </h1>
          <p className="mt-1 text-xs text-text-secondary-strong">
            Signed in as owner ({email || "owner"}). Saved answers across all three labeling sets, with Drop and Fix rows first.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/grade/label"
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-primary hover:bg-surface-elevated"
          >
            Back to labeling
          </Link>
          <Link
            href="/admin/access"
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-primary hover:bg-surface-elevated"
          >
            Account access
          </Link>
          <button
            type="button"
            onClick={() => void loadResults()}
            className="rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-secondary-strong hover:bg-surface-elevated"
          >
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-accent-danger">
          {error}
        </div>
      )}

      <section aria-labelledby="helper-summary-heading" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2
            id="helper-summary-heading"
            className="text-sm font-semibold text-text-primary"
          >
            Helpers by set
          </h2>
          <p className="text-xs text-text-secondary-strong">
            Owner match compares against the owner&apos;s /grade answers on the full Discover card; helpers saw the compact card snapshot.
          </p>
        </div>
        <div className="overflow-x-auto rounded-xl border border-surface-border bg-surface-card">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-surface-border bg-surface-elevated text-text-secondary-strong">
              <tr>
                <th className="px-3 py-2 font-semibold">Helper</th>
                <th className="px-3 py-2 font-semibold">Set</th>
                <th className="px-3 py-2 font-semibold">Done</th>
                <th className="px-3 py-2 font-semibold">Mistakes caught</th>
                <th className="px-3 py-2 font-semibold">Known-good flagged</th>
                <th className="px-3 py-2 font-semibold">Agreement</th>
                <th className="px-3 py-2 font-semibold">Owner match</th>
                <th className="px-3 py-2 font-semibold">Last answer</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surface-border">
              {loading ? (
                <tr>
                  <td colSpan={8} className="px-3 py-4 text-text-secondary-strong">
                    Loading helper results...
                  </td>
                </tr>
              ) : !data || data.helpers.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-3 py-4 text-text-secondary-strong">
                    No saved answers from helpers yet.
                  </td>
                </tr>
              ) : (
                data.helpers.flatMap((helper) =>
                  data.batches.map((batch, idx) => {
                    const setRow = helper.sets.find(
                      (s) => s.batch_id === batch.batch_id,
                    );
                    return (
                      <tr key={`${helper.grader}:${batch.batch_id}`}>
                        <td className="px-3 py-2 font-medium text-text-primary">
                          {idx === 0 ? (
                            <div className="flex items-center gap-1.5">
                              <span>{helper.display_name}</span>
                              {helper.expert && (
                                <span className="rounded border border-surface-border bg-surface-elevated px-1.5 py-0.5 text-[10px] font-medium text-text-secondary-strong">
                                  Owner
                                </span>
                              )}
                            </div>
                          ) : (
                            <span className="text-text-secondary-strong">↳</span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-text-secondary-strong">
                          {batch.short_label}
                        </td>
                        <SetMetricCells setRow={setRow} />
                      </tr>
                    );
                  }),
                )
              )}
            </tbody>
          </table>
        </div>
      </section>

      {data && (data.flagged_lists?.length ?? 0) > 0 && (
        <section aria-labelledby="daily-flagged-heading" className="space-y-3">
          <h2
            id="daily-flagged-heading"
            className="text-sm font-semibold text-text-primary"
          >
            Daily Drop &amp; Fix list
          </h2>
          <div className="space-y-3">
            {data.flagged_lists!.map((dayList) => (
              <div
                key={dayList.day}
                data-testid={`flagged-day-${dayList.day}`}
                className="rounded-xl border border-surface-border bg-surface-card p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-border pb-2.5">
                  <div>
                    <h3 className="text-sm font-semibold text-text-primary">
                      {dayList.issue_title}
                    </h3>
                    <p className="mt-0.5 text-xs text-text-secondary-strong">
                      Real Discover cards helpers marked Drop or Fix (planted checks excluded).
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void copyIssueText(dayList)}
                    className="rounded-lg border border-surface-border bg-surface-elevated px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-deep"
                  >
                    {copiedDay === dayList.day ? "Copied" : "Copy issue text"}
                  </button>
                </div>
                <ul className="mt-3 space-y-2.5">
                  {dayList.items.map((item) => (
                    <li
                      key={`${dayList.day}:${item.item_key}`}
                      className="rounded-lg border border-surface-border bg-surface-deep p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-text-primary">
                          {item.title}
                        </span>
                        <span
                          className={`rounded border px-2 py-0.5 font-medium ${flaggedStatusBadgeClass(item.status)}`}
                        >
                          {item.status_label}
                        </span>
                      </div>
                      <p className="mt-1 text-text-secondary-strong">
                        {[item.category, item.date_line, item.source].filter(Boolean).join(" · ")}
                      </p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2">
                        {item.drop_count > 0 && (
                          <span className="rounded border border-accent-danger/40 bg-accent-danger/10 px-2 py-0.5 font-semibold text-accent-danger">
                            Drop: {item.drop_count}
                          </span>
                        )}
                        {item.fix_count > 0 && (
                          <span className="rounded border border-accent-warning/40 bg-accent-warning/10 px-2 py-0.5 font-semibold text-accent-warning">
                            Fix: {item.fix_count}
                          </span>
                        )}
                        {item.keep_count > 0 && (
                          <span className="rounded border border-accent-success/40 bg-accent-success/10 px-2 py-0.5 font-semibold text-accent-success">
                            Keep: {item.keep_count}
                          </span>
                        )}
                        <span className="text-text-secondary-strong">
                          {item.helpers_agreed}{" "}
                          {item.helpers_agreed === 1 ? "helper" : "helpers"} agreed
                        </span>
                      </div>
                      {item.notes.length > 0 && (
                        <ul className="mt-2 space-y-1 border-t border-surface-border pt-2">
                          {item.notes.map((n, idx) => (
                            <li
                              key={`${item.item_key}:note:${idx}`}
                              className="text-text-secondary-strong"
                            >
                              <span className="font-medium text-text-primary">
                                {n.answer} ({n.display_name}):
                              </span>{" "}
                              {n.note}
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>
      )}

      {data && activeBatch && (
        <section aria-labelledby="cards-review-heading" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2
              id="cards-review-heading"
              className="text-sm font-semibold text-text-primary"
            >
              Cards &amp; answers ({activeBatch.title})
            </h2>
            <div className="flex flex-wrap gap-1.5">
              {data.batches.map((b) => {
                const active = b.batch_id === activeBatch.batch_id;
                return (
                      <button
                    key={b.batch_id}
                    type="button"
                    onClick={() => setSelectedBatchId(b.batch_id)}
                    className={`rounded-lg border px-2.5 py-1 text-xs font-medium ${
                      active
                        ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                        : "border-surface-border bg-surface-card text-text-secondary-strong hover:bg-surface-elevated"
                    }`}
                  >
                    {b.short_label} ({b.total_items})
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-2.5">
            {activeBatch.cards.map((cardRow) => {
              const ctxLine = cardContextLine(cardRow);
              return (
                <div
                  key={cardRow.item_key}
                  className="rounded-xl border border-surface-border bg-surface-card p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 text-xs text-text-secondary-strong">
                        <span>Card #{cardRow.position}</span>
                        {cardRow.owner_answer && (
                          <span
                            className={`rounded border px-2 py-0.5 font-medium ${answerBadgeClass(cardRow.owner_answer)}`}
                          >
                            Owner: {formatAnswerLabel(cardRow.owner_answer)}
                          </span>
                        )}
                        {cardRow.is_check && (
                          <span className="rounded border border-surface-border bg-surface-elevated px-2 py-0.5 font-medium text-text-secondary-strong">
                            {cardRow.check_kind === "planted"
                              ? "Check card · Planted mistake"
                              : "Check card · Known good"}
                          </span>
                        )}
                      </div>
                      <h3 className="mt-1 text-sm font-semibold text-text-primary">
                        {cardHeadline(cardRow)}
                      </h3>
                      {ctxLine && (
                        <p className="mt-0.5 text-xs text-text-secondary-strong">
                          {ctxLine}
                        </p>
                      )}
                    </div>
                  </div>

                  {cardRow.answers.length === 0 ? (
                    <p className="mt-2.5 text-xs text-text-secondary-strong">
                      No saved answers on this card yet.
                    </p>
                  ) : (
                    <ul className="mt-3 space-y-1.5 border-t border-surface-border pt-2.5">
                      {cardRow.answers.map((ans) => {
                        const ansTime = formatLabelResultTimestampPT(ans.graded_at);
                        return (
                          <li
                            key={`${cardRow.item_key}:${ans.grader}`}
                            className="flex flex-wrap items-baseline gap-2 text-xs"
                          >
                            <span
                              className={`rounded border px-2 py-0.5 font-semibold ${answerBadgeClass(ans.answer)}`}
                            >
                              {formatAnswerLabel(ans.answer)}
                            </span>
                            <span className="font-medium text-text-primary">
                              {ans.display_name}
                            </span>
                            {ans.note && (
                              <span className="text-text-secondary-strong">
                                — {ans.note}
                              </span>
                            )}
                            <span
                              className={`ml-auto ${
                                ansTime === "—" ? "text-text-muted" : "text-text-secondary-strong"
                              }`}
                            >
                              {ansTime}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
