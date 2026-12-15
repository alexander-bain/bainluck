"use client";

import { useEffect, useRef, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";

export type Amount = { cents: number };
export interface EarningDetail {
  since_payment: Amount;
  ready: Amount;
  counted: number;
  checks_correct: number;
  checks_total: number;
  accuracy_applies: boolean;
  pending_catches: number;
  limit_reached: boolean;
  provisional: boolean;
  unpaid_answers: number;
  missing_rate?: boolean;
}
export type Hourly = { kind: string; per_hour: Amount | null };
export type Catch = { receipt: string; kind: string; day: string; answer: string; note: string };
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
export const money = (amount: Amount) => usd.format(amount.cents / 100);
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
export const validAmount = (a: Amount) => !!a && count(a.cents);
export const validEarning = (d: EarningDetail) =>
  !!d && validAmount(d.since_payment) && validAmount(d.ready) && d.ready.cents <= d.since_payment.cents &&
  (d.missing_rate === undefined || typeof d.missing_rate === "boolean") &&
  [d.counted, d.checks_correct, d.checks_total, d.pending_catches, d.unpaid_answers].every(count) &&
  d.checks_correct <= d.checks_total && [d.accuracy_applies, d.limit_reached, d.provisional].every((v) => typeof v === "boolean");
export type EarningsView = { amount: Amount; detail?: EarningDetail } | null;

// If a reviewer opens a set before progress arrives, the inbox request is
// cancelled. Refresh on that transition and when returning from another app.
export function useCardEarnings(active: boolean, secret: string, view: EarningsView | undefined,
  update: (view: EarningsView) => void) {
  useEffect(() => {
    if (!active) return;
    let pending: AbortController | undefined;
    const reload = async () => {
      pending?.abort();
      const controller = new AbortController();
      pending = controller;
      try {
        const { personal } = await adminFetchJSON<{ personal: { earning_detail?: EarningDetail } }>(
          "/api/admin/ranking/label/progress?personal_only=true", secret,
          { cache: "no-store", signal: controller.signal },
        );
        const d = personal.earning_detail;
        if (!controller.signal.aborted) update(d && validEarning(d) ? { detail: d, amount: d.since_payment } : null);
      } catch {
        if (!controller.signal.aborted && view === undefined) update(null);
      }
    };
    if (view === undefined) void reload();
    let hidden = document.hidden;
    const resume = () => {
      if (hidden && !document.hidden) void reload();
      hidden = document.hidden;
    };
    document.addEventListener("visibilitychange", resume);
    return () => {
      pending?.abort();
      document.removeEventListener("visibilitychange", resume);
    };
  }, [active, secret, view, update]);
}

function Accuracy({ detail: d }: { detail: EarningDetail }) {
  return <>{d.checks_total ? `${d.checks_correct} of ${d.checks_total} checks right` : "No checks yet"}
    {!d.accuracy_applies && " · full rate"}</>;
}

// Use the receipt for the latest answer. Never estimate a balance in the browser.
export function EarningsStrip({ view, cardKey }: { view?: EarningsView; cardKey?: string }) {
  const [opened, setOpened] = useState<string>();
  const detail = view?.detail;
  const expanded = !cardKey || opened === cardKey;
  const amount = view ? <>{detail?.provisional && "Estimate "}<strong>{money(view.amount)}</strong></>
    : view === undefined ? "Checking…" : "Unavailable";
  const warning = detail?.missing_rate
    ? detail.limit_reached
      ? "Saved without pay. No rate for this card. Daily limit reached."
      : "Saved without pay. No rate for this kind of card."
    : detail?.limit_reached ? "Daily limit reached. More answers today are saved but unpaid." : null;
  return (
    <section data-testid="earnings-strip" aria-label="Your earnings" aria-live="polite"
      className="mb-3 rounded-xl border border-surface-border bg-surface-card px-3 text-xs leading-4 tabular-nums text-text-primary">
      {cardKey ? (
        <button type="button" aria-expanded={expanded} onClick={() => setOpened(expanded ? undefined : cardKey)}
          className="flex min-h-11 w-full flex-wrap items-center justify-between gap-x-2 text-left text-sm">
          <span><span className="sr-only">Since last payment </span>{amount}</span>
          {detail && <span>{detail.counted} counted</span>}
          <span className="font-medium">{expanded ? "Less" : "Details"}</span>
        </button>
      ) : (
        <div className="flex flex-wrap items-baseline justify-between gap-x-2 pt-2 text-sm">
          <strong>Since last payment</strong><span>{amount}</span>
        </div>
      )}
      {warning && <p className="mb-2 rounded bg-accent-warning/10 px-1 py-1 font-semibold">{warning}</p>}
      {expanded && <div className="pb-2">
        {cardKey && <p>Since last payment</p>}
        {detail ? (
          <>
            <p>{detail.counted} {detail.counted === 1 ? "answer" : "answers"} counted · <Accuracy detail={detail} /></p>
            {detail.pending_catches > 0 && <p>{detail.pending_catches} {detail.pending_catches === 1 ? "note" : "notes"} waiting for review</p>}
            {detail.unpaid_answers > 0 && <p>{detail.unpaid_answers} unpaid</p>}
            <p className="mt-1 text-text-secondary-strong">{detail.provisional
              ? "Today’s pay is final at midnight Pacific."
              : "Practice and skips do not count."}</p>
          </>
        ) : <p className="mt-1 text-text-secondary-strong">{view === undefined ? "Checking your latest balance." :
          view ? "Open your progress for the breakdown." : "Your balance cannot be shown right now."}</p>}
      </div>}
    </section>
  );
}

const reviewDay = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
});
export function reviewDate(day: string) {
  if (typeof day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(Date.parse(day))) return null;
  const date = new Date(day);
  return date.toISOString().slice(0, 10) === day ? reviewDay.format(date) : null;
}

export function OwnerBreakdown({ detail, hourly }: { detail: EarningDetail; hourly?: Hourly[] }) {
  return (
    <div className="mt-2 rounded-lg bg-surface-elevated px-3 py-2 text-xs leading-relaxed tabular-nums">
      <p className="text-sm font-semibold">Ready to record · {money(detail.ready)}</p>
      <p>Only completed days count toward a payment.</p>
      <p>{detail.counted} counted · {detail.unpaid_answers} unpaid · <Accuracy detail={detail} /></p>
      {detail.pending_catches > 0 && <p>{detail.pending_catches} {detail.pending_catches === 1 ? "note" : "notes"} waiting for review</p>}
      {Array.isArray(hourly) && hourly.length > 0 && (
        <details className="mt-1">
          <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold">Earnings per hour by card type</summary>
          <dl className="divide-y divide-surface-border">
            {hourly.map((row, i) => row && typeof row.kind === "string" && row.kind.trim() && (
              <div key={i} className="flex flex-wrap justify-between gap-2 py-1">
                <dt className="[overflow-wrap:anywhere]">{row.kind}</dt>
                <dd className="font-semibold">{row.per_hour && validAmount(row.per_hour)
                  ? `${money(row.per_hour)} per hour` : "Not enough time recorded"}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </div>
  );
}

export function ReviewCatches({ catches, blocked, onStart, onRefresh }: {
  catches: Catch[];
  blocked: boolean;
  onStart: () => void;
  onRefresh: (message: string) => void;
}) {
  const { accessLevel, mode, secret } = useAdminAuth();
  const pending = useRef<AbortController | null>(null);
  const [selected, setSelected] = useState<string>();
  useEffect(() => () => pending.current?.abort(), []);
  if (accessLevel !== "owner" || mode !== "account" || !Array.isArray(catches)) return null;
  const rows = catches.filter((c) => c && typeof c.receipt === "string" && /^[0-9a-f]{64}$/.test(c.receipt) &&
    [c.kind, c.note, c.day, c.answer].every((s) => typeof s === "string" && s.trim()) && reviewDate(c.day) && /^(fix|drop)$/i.test(c.answer));
  if (!rows.length) return null;

  async function confirm(receipt: string) {
    if (blocked || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSelected(receipt);
    onStart();
    let message = "Could not confirm this catch. Check the latest list.";
    try {
      const response = await adminFetch("/api/admin/ranking/label/catch", secret, {
        method: "POST", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ receipt }),
      });
      if (response.status === 409) message = "That catch changed. Check the latest list.";
      else if (response.ok && (await response.json()).status === "ok") message = "Good catch confirmed. The bonus counts today.";
    } catch {
      // Never echo a note or server response. Check the current list before another attempt.
    }
    if (!controller.signal.aborted) onRefresh(message);
  }

  return (
    <details className="mt-2">
      <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold">Review good catches ({rows.length})</summary>
      <ul className="divide-y divide-surface-border text-sm">
        {rows.map((c) => (
          <li key={c.receipt} className="py-2 [overflow-wrap:anywhere]">
            <p className="text-xs font-medium">{c.kind} · {reviewDate(c.day)} · {c.answer.toLowerCase() === "fix" ? "Fix" : "Drop"}</p>
            <p className="my-2 whitespace-pre-wrap">{c.note}</p>
            <button type="button" disabled={blocked} onClick={() => void confirm(c.receipt)}
              className="min-h-11 w-full rounded-lg border border-surface-border font-semibold disabled:opacity-50">
              {selected === c.receipt ? "Confirming…" : "Mark as a good catch"}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}
