"use client";

import { useState } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import {
  ISSUE_TAG_LABELS,
  formatCents,
  type IssueTag,
  type OwnerHelperRow,
  type OwnerOverviewResponse,
} from "@/lib/tasteArena/types";

interface OwnerArenaCockpitProps {
  open: boolean;
  overview: OwnerOverviewResponse | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
  onUpdateRate: (userId: number, rateCents: number) => Promise<void>;
  onMarkPaid: (helper: OwnerHelperRow, amountCents: number) => Promise<void>;
}

const RATE_PRESETS = [15, 25, 50] as const;

export default function OwnerArenaCockpit({
  open,
  overview,
  loading,
  error,
  onClose,
  onUpdateRate,
  onMarkPaid,
}: OwnerArenaCockpitProps) {
  const [tab, setTab] = useState<"impact" | "helpers">("impact");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  if (!open) return null;

  const handleRate = async (userId: number, rateCents: number) => {
    setBusyKey(`rate-${userId}`);
    setActionError(null);
    try {
      await onUpdateRate(userId, rateCents);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not update that rate.");
    } finally {
      setBusyKey(null);
    }
  };

  const handlePaid = async (helper: OwnerHelperRow) => {
    if (helper.unpaid_balance_cents <= 0) return;
    setBusyKey(`pay-${helper.user_id}`);
    setActionError(null);
    try {
      await onMarkPaid(helper, helper.unpaid_balance_cents);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not record that payout. Tap again to retry safely.");
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Impact and Helpers cockpit"
      data-testid="owner-arena-cockpit"
      className="fixed inset-0 z-50 flex items-center justify-center bg-text-primary/30 p-3 backdrop-blur-sm"
    >
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-card border border-surface-border bg-surface-card p-5 shadow-card">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-text-primary">Impact &amp; Helpers</h2>
            <p className="text-xs text-text-secondary">
              How Taste Arena duels tune Discover, plus helper rates and payouts.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close cockpit"
            className="rounded-lg p-1.5 text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="mt-4 flex gap-2 border-b border-surface-border pb-3">
          <button
            type="button"
            onClick={() => setTab("impact")}
            data-testid="cockpit-tab-impact"
            className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              tab === "impact"
                ? "bg-text-primary text-text-inverse"
                : "bg-surface-elevated text-text-secondary hover:text-text-primary"
            }`}
          >
            How Grades Power Bain Luck
          </button>
          <button
            type="button"
            onClick={() => setTab("helpers")}
            data-testid="cockpit-tab-helpers"
            className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              tab === "helpers"
                ? "bg-text-primary text-text-inverse"
                : "bg-surface-elevated text-text-secondary hover:text-text-primary"
            }`}
          >
            Helpers &amp; Payouts
          </button>
        </div>

        {loading && !overview ? (
          <p className="py-8 text-center text-sm text-text-muted">Loading overview…</p>
        ) : error ? (
          <p className="py-6 text-sm text-accent-danger">{error}</p>
        ) : !overview ? null : tab === "impact" ? (
          <div className="mt-4 space-y-4">
            {/* Pipeline flow */}
            <div className="rounded-lg border border-surface-border bg-surface-elevated p-3">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                Live signal pipeline
              </p>
              <div className="mt-2 grid grid-cols-3 gap-2 text-center">
                <div className="rounded-md border border-surface-border bg-surface-card p-2.5">
                  <p className="font-mono text-lg font-bold text-text-primary tabular-nums">
                    {overview.impact.pipeline_counts.open_markets}
                  </p>
                  <p className="text-[11px] text-text-secondary">Open markets</p>
                </div>
                <div className="rounded-md border border-surface-border bg-surface-card p-2.5">
                  <p className="font-mono text-lg font-bold text-accent-brand tabular-nums">
                    {overview.impact.duels_completed}
                  </p>
                  <p className="text-[11px] text-text-secondary">Arena duels</p>
                </div>
                <div className="rounded-md border border-surface-border bg-surface-card p-2.5">
                  <p className="font-mono text-lg font-bold text-text-primary tabular-nums">
                    {overview.impact.total_grades}
                  </p>
                  <p className="text-[11px] text-text-secondary">Total grades</p>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg border border-surface-border bg-surface-card p-3">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                  Mean surprise captured
                </p>
                <p className="mt-1 font-mono text-xl font-bold text-text-primary tabular-nums">
                  {overview.impact.mean_surprise_pts !== null
                    ? `${overview.impact.mean_surprise_pts} pts`
                    : "—"}
                </p>
                <p className="text-[11px] text-text-secondary">
                  Avg gap between guess and market
                </p>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-3">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                  Tracked events
                </p>
                <p className="mt-1 font-mono text-xl font-bold text-text-primary tabular-nums">
                  {overview.impact.pipeline_counts.tracked_events}
                </p>
                <p className="text-[11px] text-text-secondary">Live &amp; scheduled games</p>
              </div>
            </div>

            <div className="rounded-lg border border-surface-border bg-surface-card p-3">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                Quick-flag breakdown
              </p>
              <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                {Object.entries(overview.impact.issue_tags).map(([tag, count]) => (
                  <div
                    key={tag}
                    className="flex items-center justify-between rounded-md bg-surface-elevated px-2.5 py-1.5 text-xs"
                  >
                    <span className="truncate text-text-secondary">
                      {ISSUE_TAG_LABELS[tag as IssueTag] || tag}
                    </span>
                    <span className="ml-2 font-mono font-semibold text-text-primary tabular-nums">
                      {count}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            <p className="rounded-md border border-surface-border bg-surface-elevated px-3 py-2 text-xs text-text-secondary">
              One combined balance across Arena, Labeling, and invite links lives on{" "}
              <Link href="/admin/access" className="font-semibold text-kit-accent underline">
                Access &amp; Balances
              </Link>
              .
            </p>
            {actionError ? (
              <p
                data-testid="cockpit-action-error"
                className="rounded-md border border-accent-danger/30 bg-accent-danger/10 px-3 py-2 text-xs text-accent-danger"
              >
                {actionError}
              </p>
            ) : null}
            {overview.helpers.length === 0 ? (
              <p className="py-6 text-center text-sm text-text-muted">
                No helper accounts added yet.
              </p>
            ) : (
              overview.helpers.map((helper) => {
                const paying = busyKey === `pay-${helper.user_id}`;
                const updatingRate = busyKey === `rate-${helper.user_id}`;
                return (
                  <div
                    key={helper.user_id}
                    data-testid={`helper-row-${helper.user_id}`}
                    className="rounded-lg border border-surface-border bg-surface-elevated p-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-semibold text-text-primary">
                          {helper.display_name}
                          <span className="ml-2 rounded bg-surface-card px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-secondary">
                            {helper.access_level}
                          </span>
                        </p>
                        <p className="text-[11px] text-text-muted">{helper.email_masked}</p>
                      </div>
                      <div className="text-right font-mono tabular-nums">
                        <p className="text-sm font-bold text-text-primary">
                          {formatCents(helper.unpaid_balance_cents)} owed
                        </p>
                        <p className="text-[11px] text-text-secondary">
                          {formatCents(helper.lifetime_paid_cents)} paid lifetime
                        </p>
                      </div>
                    </div>

                    <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-text-secondary tabular-nums">
                      <span>{helper.duels_today} today</span>
                      <span>{helper.duels_7d} 7d</span>
                      <span>{helper.duels_total} total</span>
                      <span>{helper.attentiveness_pct}% attentive</span>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[11px] text-text-muted">Rate:</span>
                        {RATE_PRESETS.map((cents) => {
                          const active = helper.rate_cents === cents;
                          return (
                            <button
                              key={cents}
                              type="button"
                              disabled={updatingRate}
                              data-testid={`rate-${helper.user_id}-${cents}`}
                              onClick={() => void handleRate(helper.user_id, cents)}
                              className={`rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold tabular-nums transition-colors ${
                                active
                                  ? "bg-accent-brand text-text-inverse"
                                  : "border border-surface-border bg-surface-card text-text-primary hover:border-accent-brand"
                              } disabled:opacity-60`}
                            >
                              {formatCents(cents)}
                            </button>
                          );
                        })}
                      </div>

                      <button
                        type="button"
                        disabled={paying || helper.unpaid_balance_cents <= 0}
                        data-testid={`mark-paid-${helper.user_id}`}
                        onClick={() => void handlePaid(helper)}
                        className="rounded-lg bg-accent-brand px-3 py-1.5 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-40"
                      >
                        {paying
                          ? "Recording…"
                          : helper.unpaid_balance_cents > 0
                            ? `Mark paid (${formatCents(helper.unpaid_balance_cents)})`
                            : "All paid"}
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </div>
  );
}
