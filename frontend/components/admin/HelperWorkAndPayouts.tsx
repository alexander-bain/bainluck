"use client";

import { useCallback, useEffect, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON } from "@/lib/adminFetch";

export interface HelperWorkBucket {
  key: string;
  label: string;
  count: number;
}

export interface HelperPayoutReceipt {
  at: string;
  amount_cents: number;
  note: string;
  recorded_by?: number;
}

export interface UnifiedHelperRow {
  user_id: number;
  display_name: string;
  email: string | null;
  access_level: string;
  effective_level: string;
  rate_cents: number;
  rate_is_custom: boolean;
  owed_cents: number;
  lifetime_earned_cents: number;
  lifetime_paid_cents: number;
  last_paid_at: string | null;
  last_active_at: string | null;
  total_items: number;
  items_today: number;
  items_7d: number;
  items_since_last_paid: number;
  arena_booked_items: number;
  extra_items: number;
  by_surface: HelperWorkBucket[];
  recent_payouts: HelperPayoutReceipt[];
}

export interface UnifiedHelperPayoutsResponse {
  summary: {
    total_owed_cents: number;
    total_paid_cents: number;
    active_helpers_count: number;
    helpers_count: number;
  };
  helpers: UnifiedHelperRow[];
  default_helper_rate_cents: number;
}

const RATE_PRESETS = [0, 15, 25, 50] as const;

export function formatUsdCents(cents: number): string {
  const safe = Number.isFinite(cents) ? cents : 0;
  return `$${(safe / 100).toFixed(2)}`;
}

function formatPtDate(iso: string | null): string {
  if (!iso) return "Never";
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return "Never";
  return new Date(parsed).toLocaleDateString("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function makeIdempotencyKey(userId: number): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return `payout-${userId}-${rand}`.slice(0, 80);
}

/**
 * Single clean view of every helper's work and unified balance owed across
 * Labeling, Taste Arena, and Friends & Family invite links (issue 16556).
 */
export default function HelperWorkAndPayouts({
  initialData = null,
}: {
  initialData?: UnifiedHelperPayoutsResponse | null;
}) {
  const { secret, accessLevel } = useAdminAuth();
  const isOwner = accessLevel === "owner";

  const [data, setData] = useState<UnifiedHelperPayoutsResponse | null>(initialData);
  const [loading, setLoading] = useState(!initialData);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [confirmUserId, setConfirmUserId] = useState<number | null>(null);
  const [confirmKey, setConfirmKey] = useState<string>("");
  const [payNote, setPayNote] = useState<string>("");
  const [customRates, setCustomRates] = useState<Record<number, string>>({});
  const [refreshStale, setRefreshStale] = useState(false);

  const load = useCallback(async (): Promise<boolean> => {
    if (!isOwner) {
      setLoading(false);
      return true;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await adminFetchJSON<UnifiedHelperPayoutsResponse>(
        "/api/admin/helper-payouts",
        secret,
        { cache: "no-store" },
      );
      setData(res);
      setRefreshStale(false);
      return true;
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Could not load helper work and balances.",
      );
      return false;
    } finally {
      setLoading(false);
    }
  }, [isOwner, secret]);

  useEffect(() => {
    if (!initialData) {
      void load();
    }
  }, [initialData, load]);

  if (!isOwner) return null;

  const updateRate = async (userId: number, rateCents: number) => {
    setBusyKey(`rate-${userId}`);
    setError(null);
    setNotice(null);
    try {
      await adminFetchJSON<{ status: string; helper: UnifiedHelperRow }>(
        "/api/admin/helper-payouts/rate",
        secret,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ user_id: userId, rate_cents: rateCents }),
        },
      );
      setNotice(`Rate updated to ${formatUsdCents(rateCents)} per item.`);
      setCustomRates((prev) => {
        const next = { ...prev };
        delete next[userId];
        return next;
      });
      await load();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not update rate.");
    } finally {
      setBusyKey(null);
    }
  };

  const submitCustomRate = async (userId: number) => {
    const raw = (customRates[userId] ?? "").trim();
    const parsed = Number(raw);
    if (!raw || !Number.isInteger(parsed) || parsed < 0 || parsed > 500) {
      setError("Enter a rate between 0 and 500 cents per item.");
      return;
    }
    await updateRate(userId, parsed);
  };

  const startConfirmPaid = (helper: UnifiedHelperRow) => {
    setConfirmUserId(helper.user_id);
    setConfirmKey(makeIdempotencyKey(helper.user_id));
    setPayNote("");
    setError(null);
    setNotice(null);
  };

  const confirmPaid = async (helper: UnifiedHelperRow) => {
    if (helper.owed_cents <= 0) return;
    setBusyKey(`pay-${helper.user_id}`);
    setError(null);
    setNotice(null);
    try {
      const res = await adminFetchJSON<{
        status: string;
        paid_cents: number;
        idempotent_replay?: boolean;
        helper: UnifiedHelperRow;
      }>("/api/admin/helper-payouts/mark-paid", secret, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: helper.user_id,
          amount_cents: helper.owed_cents,
          note: payNote.trim() || "Recorded payout",
          idempotency_key: confirmKey || makeIdempotencyKey(helper.user_id),
        }),
      });
      setConfirmUserId(null);
      setPayNote("");
      if (res.helper && typeof res.helper.owed_cents === "number") {
        setData((prev) => {
          if (!prev) return prev;
          const nextHelpers = prev.helpers.map((row) =>
            row.user_id === res.helper.user_id ? res.helper : row,
          );
          return {
            ...prev,
            helpers: nextHelpers,
            summary: {
              ...prev.summary,
              total_owed_cents: nextHelpers.reduce((sum, r) => sum + r.owed_cents, 0),
              total_paid_cents: nextHelpers.reduce((sum, r) => sum + r.lifetime_paid_cents, 0),
              active_helpers_count: nextHelpers.filter((r) => r.total_items > 0).length,
            },
          };
        });
      } else {
        setRefreshStale(true);
      }
      setNotice(
        res.idempotent_replay
          ? `Already recorded ${formatUsdCents(res.paid_cents)} paid to ${helper.display_name}.`
          : `Marked ${formatUsdCents(res.paid_cents)} paid to ${helper.display_name}. No money was sent.`,
      );
      const refreshed = await load();
      if (!refreshed) {
        setRefreshStale(true);
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not confirm that payout. Refresh or try again safely.",
      );
    } finally {
      setBusyKey(null);
    }
  };

  const summary = data?.summary;
  const helpers = data?.helpers ?? [];

  return (
    <section
      id="helpers"
      aria-label="Helpers and payouts"
      data-testid="unified-helper-payouts"
      className="min-w-0 max-w-full space-y-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-text-primary">
            Helpers &amp; Balances
          </h2>
          <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
            One balance per person across Labeling, Taste Arena, and invite links.
            Paid helpers keep earning their rate even when they open a link you sent them.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="min-h-[36px] rounded-lg border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-medium text-text-secondary hover:bg-surface-elevated disabled:opacity-50"
        >
          {loading ? "Refreshing…" : "Refresh balances"}
        </button>
      </div>

      {summary && (
        <div className="grid grid-cols-3 gap-2 sm:gap-3">
          <div className="min-w-0 rounded-xl border border-surface-border bg-surface-card p-2.5 sm:p-3">
            <p className="truncate text-[11px] font-medium text-text-secondary">Owed now</p>
            <p
              data-testid="summary-total-owed"
              className="mt-1 font-mono text-base font-bold tabular-nums text-text-primary sm:text-xl"
            >
              {formatUsdCents(summary.total_owed_cents)}
            </p>
          </div>
          <div className="min-w-0 rounded-xl border border-surface-border bg-surface-card p-2.5 sm:p-3">
            <p className="truncate text-[11px] font-medium text-text-secondary">Paid total</p>
            <p
              data-testid="summary-total-paid"
              className="mt-1 font-mono text-base font-bold tabular-nums text-text-primary sm:text-xl"
            >
              {formatUsdCents(summary.total_paid_cents)}
            </p>
          </div>
          <div className="min-w-0 rounded-xl border border-surface-border bg-surface-card p-2.5 sm:p-3">
            <p className="truncate text-[11px] font-medium text-text-secondary">
              Active<span className="hidden sm:inline"> helpers</span>
            </p>
            <p className="mt-1 font-mono text-base font-bold tabular-nums text-text-primary sm:text-xl">
              {summary.active_helpers_count}
            </p>
          </div>
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-medium text-kit-accent"
        >
          {notice}
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-medium text-accent-danger"
        >
          {error}
        </div>
      )}

      {loading && !data ? (
        <div className="rounded-xl border border-surface-border bg-surface-card px-4 py-6 text-sm text-text-muted">
          Loading helper work and balances…
        </div>
      ) : helpers.length === 0 ? (
        <div className="rounded-xl border border-surface-border bg-surface-card px-4 py-6 text-sm text-text-muted">
          No helper activity recorded yet.
        </div>
      ) : (
        <div className="space-y-3">
          {helpers.map((helper) => {
            const paying = busyKey === `pay-${helper.user_id}`;
            const updatingRate = busyKey === `rate-${helper.user_id}`;
            const confirming = confirmUserId === helper.user_id;
            const customRate = customRates[helper.user_id] ?? "";
            return (
              <article
                key={helper.user_id}
                data-testid={`unified-helper-card-${helper.user_id}`}
                className="rounded-xl border border-surface-border bg-surface-card p-4"
              >
                <div className="flex min-w-0 flex-col gap-2.5 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-bold text-text-primary">
                        {helper.display_name}
                      </h3>
                      <span className="rounded-full bg-surface-elevated px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-text-secondary">
                        {helper.effective_level}
                      </span>
                    </div>
                    {helper.email && (
                      <p className="mt-0.5 truncate text-xs text-text-muted">
                        {helper.email}
                      </p>
                    )}
                    <p className="mt-1 text-xs text-text-secondary">
                      {helper.last_paid_at
                        ? `Last paid ${formatPtDate(helper.last_paid_at)}`
                        : "Never paid"}
                      {helper.last_active_at
                        ? ` · Last graded ${formatPtDate(helper.last_active_at)}`
                        : ""}
                    </p>
                  </div>

                  <div className="rounded-lg bg-surface-elevated px-3 py-2 text-left font-mono tabular-nums sm:shrink-0 sm:bg-transparent sm:p-0 sm:text-right">
                    <p className="text-[11px] font-medium text-text-secondary">
                      Owed since last paid
                    </p>
                    <p
                      data-testid={`unified-owed-${helper.user_id}`}
                      className="text-2xl font-bold text-text-primary"
                    >
                      {formatUsdCents(helper.owed_cents)}
                    </p>
                    <p className="text-[11px] text-text-muted">
                      {formatUsdCents(helper.lifetime_earned_cents)} earned ·{" "}
                      {formatUsdCents(helper.lifetime_paid_cents)} paid
                    </p>
                  </div>
                </div>

                <div className="mt-3 flex min-w-0 flex-wrap items-center gap-1.5 text-xs">
                  <span className="rounded-md bg-surface-elevated px-2 py-1 font-mono font-semibold tabular-nums text-text-primary">
                    {helper.total_items} total
                  </span>
                  {helper.items_today > 0 && (
                    <span className="rounded-md bg-surface-elevated px-2 py-1 font-mono tabular-nums text-text-secondary">
                      {helper.items_today} today
                    </span>
                  )}
                  {helper.items_7d > 0 && (
                    <span className="rounded-md bg-surface-elevated px-2 py-1 font-mono tabular-nums text-text-secondary">
                      {helper.items_7d} in 7d
                    </span>
                  )}
                  {helper.by_surface.map((bucket) => (
                    <span
                      key={bucket.key}
                      className="rounded-md border border-surface-border bg-surface-card px-2 py-1 text-text-secondary"
                    >
                      <span className="font-mono font-semibold tabular-nums text-text-primary">
                        {bucket.count}
                      </span>{" "}
                      {bucket.label}
                    </span>
                  ))}
                </div>

                <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-surface-border pt-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs text-text-muted">Rate per item:</span>
                    {RATE_PRESETS.map((cents) => {
                      const active = helper.rate_cents === cents;
                      return (
                        <button
                          key={cents}
                          type="button"
                          disabled={updatingRate}
                          data-testid={`unified-rate-${helper.user_id}-${cents}`}
                          onClick={() => void updateRate(helper.user_id, cents)}
                          className={`min-h-[32px] rounded-full px-2.5 font-mono text-xs font-semibold tabular-nums transition-colors disabled:opacity-50 ${
                            active
                              ? "bg-accent-brand text-text-inverse"
                              : "border border-surface-border bg-surface-card text-text-primary hover:bg-surface-elevated"
                          }`}
                        >
                          {formatUsdCents(cents)}
                        </button>
                      );
                    })}
                    <div className="flex items-center gap-1">
                      <input
                        type="number"
                        min={0}
                        max={500}
                        step={1}
                        inputMode="numeric"
                        value={customRate}
                        onChange={(e) =>
                          setCustomRates((prev) => ({
                            ...prev,
                            [helper.user_id]: e.target.value,
                          }))
                        }
                        placeholder="¢"
                        aria-label={`Custom rate in cents for ${helper.display_name}`}
                        className="h-8 w-16 rounded-md border border-surface-border bg-surface-deep px-2 font-mono text-xs text-text-primary"
                      />
                      <button
                        type="button"
                        disabled={updatingRate || !customRate.trim()}
                        onClick={() => void submitCustomRate(helper.user_id)}
                        className="min-h-[32px] rounded-md border border-surface-border bg-surface-card px-2 text-xs font-medium text-text-secondary hover:bg-surface-elevated disabled:opacity-40"
                      >
                        Set
                      </button>
                    </div>
                  </div>

                  {!confirming && (
                    <button
                      type="button"
                      disabled={paying || refreshStale || helper.owed_cents <= 0}
                      data-testid={`unified-mark-paid-${helper.user_id}`}
                      onClick={() => startConfirmPaid(helper)}
                      className="min-h-[36px] rounded-lg bg-accent-brand px-4 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-40"
                    >
                      {helper.owed_cents > 0
                        ? refreshStale
                          ? "Refresh balances first"
                          : `Mark paid (${formatUsdCents(helper.owed_cents)})`
                        : "All paid"}
                    </button>
                  )}
                </div>

                {confirming && (
                  <div className="mt-3 rounded-lg border border-surface-border bg-surface-elevated p-3">
                    <p className="text-xs text-text-primary">
                      Record that you paid{" "}
                      <strong>{helper.display_name}</strong>{" "}
                      <strong className="font-mono tabular-nums">
                        {formatUsdCents(helper.owed_cents)}
                      </strong>
                      ? This settles all {helper.items_since_last_paid} unpaid items
                      so later rate changes will not alter them. No money moves here.
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        value={payNote}
                        maxLength={120}
                        onChange={(e) => setPayNote(e.target.value)}
                        placeholder="Optional note (e.g. Venmo Dec 25)"
                        aria-label={`Payment note for ${helper.display_name}`}
                        className="min-h-[36px] min-w-0 flex-1 rounded-md border border-surface-border bg-surface-card px-2.5 text-xs text-text-primary"
                      />
                      <button
                        type="button"
                        disabled={paying}
                        onClick={() => setConfirmUserId(null)}
                        className="min-h-[36px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-medium text-text-secondary hover:bg-surface-elevated"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        disabled={paying || refreshStale}
                        data-testid={`unified-confirm-paid-${helper.user_id}`}
                        onClick={() => void confirmPaid(helper)}
                        className="min-h-[36px] rounded-lg bg-kit-accent px-4 text-xs font-semibold text-text-inverse disabled:opacity-50"
                      >
                        {paying ? "Recording…" : "Confirm paid"}
                      </button>
                    </div>
                  </div>
                )}

                {helper.recent_payouts.length > 0 && (
                  <details className="mt-2.5 border-t border-surface-border pt-2">
                    <summary className="cursor-pointer py-1 text-xs font-medium text-text-secondary">
                      Payment history ({helper.recent_payouts.length})
                    </summary>
                    <ul className="mt-1 space-y-1 text-xs text-text-secondary">
                      {[...helper.recent_payouts].reverse().map((p, idx) => (
                        <li
                          key={`${p.at}-${idx}`}
                          className="flex items-center justify-between gap-2"
                        >
                          <span>
                            {formatPtDate(p.at)} · {p.note}
                          </span>
                          <span className="font-mono font-semibold tabular-nums text-text-primary">
                            {formatUsdCents(p.amount_cents)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
