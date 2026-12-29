"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import LabelPlanEditor, { type PlanEditor, validPlanEditor } from "@/components/admin/LabelPlanEditor";
import {
  OwnerBreakdown, ReviewCatches, money, reviewDate, validAmount, validEarning,
  type Amount, type Catch, type EarningDetail, type EarningsView, type Hourly,
} from "@/components/admin/LabelEarnings";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { hasLabelText, type FlaggedChange } from "@/lib/ranking/unifiedLabelSession";
import type { LocalInbox } from "@/lib/ranking/localSearchLabel";

// The snapshots establish sequence only. A card can leave Discover for other reasons.
export function FlagUpdates({ changes }: { changes: FlaggedChange[] }) {
  const rows = Array.isArray(changes) ? changes.filter((row) =>
    row && hasLabelText(row.title) &&
    (row.action === "fix" || row.action === "drop") &&
    (row.change === "changed" || row.change === "removed") &&
    reviewDate(row.day),
  ) : [];
  if (!rows.length) return null;
  return (
    <details className="mt-3 rounded-xl border border-surface-border bg-surface-card px-3 text-text-primary">
      <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold">
        Updates on cards you flagged ({rows.length})
      </summary>
      <ul className="max-h-64 divide-y divide-surface-border overflow-y-auto pb-1">
        {rows.map((row, index) => (
          <li key={index} className="py-2.5 text-sm [overflow-wrap:anywhere]">
            <p className="font-medium">{row.title}</p>
            <p className="mt-1 text-xs leading-relaxed text-text-secondary-strong">
              You chose {row.action === "fix" ? "Fix" : "Drop"} on {reviewDate(row.day)}.
              {" "}{row.change === "changed" ? "The card changed later." : "It later left Discover."}
            </p>
          </li>
        ))}
      </ul>
    </details>
  );
}

type Score = { correct: number; total: number };
interface Earnings {
  today: Amount;
  week: Amount;
  all_time: Amount;
  since_payment: Amount;
  unpaid: Amount;
  last_paid_at: string | null;
  by_kind: { kind: string; count: number; useful: number; amount: Amount }[];
}

interface IdeasSetting {
  active: boolean;
  revision: string;
}

export interface ReviewSummary {
  guess_ideas?: IdeasSetting;
  label: string;
  facts: Score;
  fact_windows?: { recent: number; previous: number } | null;
  trial_counts?: { kept: number; discarded: number; waiting: number; excluded: number } | null;
  consistency: Score;
  pending: number;
  held: number;
  effects: { text: string; stage: "proposed" | "verified" }[];
  earnings: Earnings | null;
  settlement_id: string | null;
  earning_detail?: EarningDetail | null;
  hourly?: Hourly[];
  catches?: Catch[];
}

interface Progress {
  personal: ReviewSummary;
  helpers: ReviewSummary[];
  plan_editor?: PlanEditor;
}

const day = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", year: "numeric", timeZone: "America/Los_Angeles",
});
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const validScore = (s: Score) => count(s.correct) && count(s.total) && s.correct <= s.total;

function validPaidAt(value: string | null) {
  if (value === null) return true;
  if (typeof value !== "string" ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) ||
      !Number.isFinite(Date.parse(value))) return false;
  // Date.parse rolls some impossible calendar dates into the next month.
  const date = value.slice(0, 10);
  return new Date(date).toISOString().slice(0, 10) === date;
}

function validReview(r: ReviewSummary) {
  const e = r.earnings;
  const d = r.earning_detail;
  if (d != null && !validEarning(d)) return false;
  return typeof r.label === "string" && !!r.label.trim() &&
    validScore(r.facts) && validScore(r.consistency) && count(r.pending) && count(r.held) &&
    Array.isArray(r.effects) && r.effects.every((effect) => typeof effect.text === "string" &&
      (effect.stage === "proposed" || effect.stage === "verified")) &&
    (r.settlement_id === null || typeof r.settlement_id === "string") &&
    (e === null || (
      [e.today, e.week, e.all_time, e.since_payment, e.unpaid].every(validAmount) &&
      validPaidAt(e.last_paid_at) && e.since_payment.cents <= e.all_time.cents &&
      (d ? d.since_payment.cents === e.since_payment.cents &&
        (e.unpaid.cents === d.ready.cents || e.unpaid.cents === d.since_payment.cents)
        : e.unpaid.cents === e.since_payment.cents) &&
      Array.isArray(e.by_kind) && e.by_kind.every((row) => typeof row.kind === "string" &&
        count(row.count) && count(row.useful) && row.useful <= row.count && validAmount(row.amount))
    ));
}

function Measure({ title, score, empty }: { title: string; score: Score; empty: string }) {
  const percent = score.total ? Math.round(score.correct / score.total * 100) : null;
  return (
    <div className="rounded-lg bg-surface-elevated p-3">
      <dt className="text-xs font-medium text-text-secondary-strong">{title}</dt>
      <dd className="mt-0.5 text-sm font-semibold tabular-nums text-text-primary">
        {percent === null ? empty : `${score.correct} of ${score.total} · ${percent}%`}
      </dd>
    </div>
  );
}

function CompletedFactChecks({ review }: { review: ReviewSummary }) {
  const { facts, fact_windows: windows } = review;
  if (!windows || facts.total < 20) return null;
  const { recent, previous } = windows;
  if (!count(recent) || recent > 10 || !count(previous) || previous > 10) return null;
  // Lifetime results must account for the hits and misses in both groups.
  const correct = recent + previous;
  if (correct > facts.correct || 20 - correct > facts.total - facts.correct) return null;
  return (
    <div>
      <h3 className="font-semibold">Your last two sets of 10 checks</h3>
      <dl className="mt-1 grid grid-cols-2 gap-2 text-sm tabular-nums">
        <div>
          <dt className="text-xs text-text-secondary-strong">Most recent</dt>
          <dd>{recent} of 10 correct</dd>
        </div>
        <div>
          <dt className="text-xs text-text-secondary-strong">Previous</dt>
          <dd>{previous} of 10 correct</dd>
        </div>
      </dl>
    </div>
  );
}

function OfflineTests({ counts }: { counts: ReviewSummary["trial_counts"] }) {
  if (!counts) return null;
  const rows = [
    ["Worth another look", counts.kept],
    ["Ruled out by the test", counts.discarded],
    ["Need more votes", counts.waiting],
    ["Skipped because examples repeated", counts.excluded],
  ] as const;
  if (!rows.every(([, n]) => count(n)) || rows.every(([, n]) => n === 0)) return null;
  return (
    <div className="border-t border-surface-border pt-3">
      <h3 className="font-semibold">Tests of card order and layout</h3>
      <dl className="mt-2 space-y-1">
        {rows.map(([label, n]) => (
          <div key={label} className="flex flex-wrap justify-between gap-x-3">
            <dt className="text-text-secondary-strong">{label}</dt>
            <dd className="ml-auto font-semibold tabular-nums">{n.toLocaleString("en-US")}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function BalanceLine({ title, value }: { title: string; value: Amount }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3 py-1">
      <dt>{title}</dt>
      <dd className="ml-auto flex flex-wrap items-baseline justify-end gap-x-3 tabular-nums">
        <strong className="font-semibold">{money(value)}</strong>
      </dd>
    </div>
  );
}

function Review({ review, helper = false, owner = false, practice = false, payNotSetUp = false }: {
  review: ReviewSummary; helper?: boolean; owner?: boolean; practice?: boolean; payNotSetUp?: boolean;
}) {
  const e = review.earnings;
  const detail = review.earning_detail;
  const verified = review.effects.filter((effect) => effect.stage === "verified");
  const proposed = review.effects.filter((effect) => effect.stage === "proposed");
  const misses = review.facts.total - review.facts.correct;
  return (
    <div className="space-y-3 text-sm text-text-primary">
      <dl className="grid grid-cols-2 gap-2">
        <Measure title="Facts correct" score={review.facts} empty="No checks yet" />
        <Measure title="Same answer when asked twice" score={review.consistency} empty="No repeats yet" />
      </dl>
      {!helper && <CompletedFactChecks review={review} />}
      <p className="text-xs leading-relaxed text-text-secondary-strong">
        {misses > 0 && <strong>{misses} {misses === 1 ? "miss" : "misses"} on checked facts. </strong>}
        Only facts have a right answer. Giving the same answer twice does not change what you earn.
      </p>
      {owner && review.pending > 0 && <p>Waiting for a second look · {review.pending}</p>}
      {owner && review.held > 0 && <p>Answers set aside for testing · {review.held}</p>}
      {!helper && misses > 0 && (
        <p className="text-sm">Check the names, dates and numbers. If you can’t tell, skip the card.</p>
      )}
      <div className="border-t border-surface-border pt-3">
        <h3 className="font-semibold">{helper ? "What happened after these answers" : "What happened after you answered"}</h3>
        {verified.length > 0 && (
          <p className="mt-1 text-xs text-text-secondary-strong">A test can show an improvement before it reaches readers.</p>
        )}
        {owner && proposed.length > 0 && (
          <p className="mt-1 text-xs text-text-secondary-strong">
            {verified.length} verified · {proposed.length} awaiting verification
          </p>
        )}
        {review.effects.length ? (
          <ul className="mt-2 space-y-2">
            {[...verified, ...proposed].map((effect, i) => (
              <li key={i} className="text-sm [overflow-wrap:anywhere]">
                <span className={`mr-1.5 inline-block rounded px-1.5 py-0.5 text-xs font-semibold ${effect.stage === "verified"
                  ? "bg-accent-brand/10 text-text-primary" : "bg-surface-elevated text-text-secondary-strong"}`}>
                  {effect.stage === "verified" ? "Tested" : "Suggested"}
                </span>
                {effect.text}
              </li>
            ))}
          </ul>
        ) : <p className="mt-1 text-xs text-text-secondary-strong">No changes from these answers yet.</p>}
      </div>
      {owner && !helper && <OfflineTests counts={review.trial_counts} />}
      {!practice && (!owner || helper) && <div className="border-t border-surface-border pt-3">
        <h3 className="font-semibold">Earnings</h3>
        {!e ? (
          <p className="mt-1 text-xs text-text-secondary-strong">
            {payNotSetUp ? "Pay not set up yet." : "Earnings are unavailable."}
          </p>
        ) : (
          <>
            <div className="mt-2 rounded-lg bg-surface-elevated px-3 py-2">
              <dl className="font-semibold">
                <BalanceLine title={detail?.provisional ? "Since last payment, including today’s estimate" :
                  e.last_paid_at ? "Since last payment" : "Unpaid balance"} value={e.since_payment} />
                {detail && <BalanceLine title="Already final, through yesterday" value={detail.ready} />}
              </dl>
              {detail?.provisional && <p className="mt-1 text-xs text-text-secondary-strong">
                Only today’s pay can change. It becomes final at midnight Pacific.
              </p>}
              <p className="mt-1 text-xs text-text-secondary-strong">
                {e.last_paid_at ? `Last payment recorded ${day.format(new Date(e.last_paid_at))} PT.` : "No payment recorded yet."}
              </p>
            </div>
            <dl className="mt-2">
              <BalanceLine title={detail?.provisional ? "Today (estimate)" : "Today"} value={e.today} />
              <BalanceLine title={detail?.provisional ? "This week (estimate)" : "This week"} value={e.week} />
              <BalanceLine title={detail?.provisional ? "All time (estimate)" : "All time"} value={e.all_time} />
            </dl>
            <details className="mt-1">
              <summary className="cursor-pointer py-3 text-sm font-semibold">How credit works</summary>
              <p className="text-xs leading-relaxed text-text-secondary-strong">
                Each real answer counts once, including hidden checks. Skips and practice do not count.
                For some cards we already know the answer. How many you get right sets what each answer earns at the end of the Pacific day. Until then we show an estimate. You get the full rate until you have enough checks.
                After the daily limit, further answers are saved but unpaid. A Fix or Drop with a note can earn a bonus
                outside that limit when the owner confirms a good catch.
              </p>
            </details>
            {e.by_kind.length > 0 && (
              <details className="mt-1">
                <summary className="cursor-pointer py-3 text-sm font-semibold">Earnings by type</summary>
                <ul className="divide-y divide-surface-border">
                  {e.by_kind.map((result) => (
                    <li className="py-2" key={result.kind}>
                      <dl><BalanceLine title={result.kind} value={result.amount} /></dl>
                      <span className="text-xs text-text-secondary-strong">{detail ? `${result.count} answers saved` : `${result.useful} of ${result.count} labels used`}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </div>}
    </div>
  );
}

function AssignIdeas({ setting, blocked, onStart, onRefresh }: {
  setting?: IdeasSetting;
  blocked: boolean;
  onStart: () => void;
  onRefresh: (message: string) => void;
}) {
  const { accessLevel, mode, secret } = useAdminAuth();
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  if (accessLevel !== "owner" || mode !== "account" || !setting ||
      typeof setting.active !== "boolean" || !/^[0-9a-f]{64}$/.test(setting.revision)) return null;
  const { active, revision } = setting;
  async function change() {
    if (blocked || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    onStart();
    let message = "Couldn’t confirm this assignment. Check the current setting.";
    try {
      const response = await adminFetch("/api/admin/ranking/label/guess-ideas", secret, {
        method: "POST", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision, active: !active }),
      });
      if (response.status === 409) {
        message = "The assignment changed. Check the current setting before trying again.";
      } else if (response.ok && (await response.json()).status === "ok") {
        message = active ? "Practice sets paused. Answers are saved." : "Practice sets assigned.";
      }
    } catch {
      // A response can be lost after a successful save. Read back before retrying.
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) onRefresh(message);
    }
  }
  return (
    <section aria-label="Would you play?" className="my-2 rounded-lg border border-surface-border p-3">
      <h3 className="font-semibold">Would you play?</h3>
      <p className="mt-1 text-sm text-text-secondary-strong">
        Short sets of past markets help us learn which picks people enjoy. New sets appear as these are finished.
      </p>
      <button type="button" disabled={blocked} onClick={() => void change()}
        className="mt-2 min-h-11 w-full rounded-lg border border-surface-border text-sm font-semibold disabled:opacity-50">
        {active ? "Pause practice sets" : "Assign practice sets"}
      </button>
    </section>
  );
}

function RecordPayment({ helper, confirm, blocked, onConfirm, onRefresh }: {
  helper: ReviewSummary;
  confirm: boolean;
  blocked: boolean;
  onConfirm: (confirm: boolean) => void;
  onRefresh: (message: string) => void;
}) {
  const { accessLevel, mode, secret } = useAdminAuth();
  const [saving, setSaving] = useState(false);
  const id = helper.settlement_id;
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), [id]);
  const balance = helper.earning_detail ? helper.earning_detail.ready : helper.earnings?.unpaid;
  if (accessLevel !== "owner" || mode !== "account" || !id || !balance?.cents) return null;

  async function save() {
    if (!confirm || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSaving(true);
    let notice = "Could not confirm the record. Check the latest balance.";
    try {
      const response = await adminFetch("/api/admin/ranking/label/paid", secret, {
        method: "POST",
        signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: JSON.stringify({ settlement_id: id }),
      });
      if (response.status === 409) {
        notice = "The balance changed. Check the latest amount before confirming.";
      } else if (response.ok && (await response.json()).status === "ok") {
        notice = "Payment recorded. No money was sent.";
      }
    } catch {
      // Check the balance before offering another attempt.
    }
    if (!controller.signal.aborted) onRefresh(notice);
  }

  return confirm ? (
    <div className="mt-3 rounded-lg bg-surface-deep p-3">
      <p className="text-sm">Have you already paid <strong>{helper.label}</strong> the full <strong>{money(balance)}</strong>?</p>
      <p className="mt-1 text-xs text-text-secondary-strong">This only updates the record. No money moves.
        {helper.earning_detail && " This covers completed days only."}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <button type="button" disabled={saving} onClick={() => onConfirm(false)}
          className="min-h-11 rounded-lg border border-surface-border px-3 text-sm font-medium">Cancel</button>
        <button type="button" disabled={saving} onClick={() => void save()}
          className="min-h-11 grow rounded-lg bg-kit-accent px-3 text-sm font-semibold text-text-inverse disabled:opacity-50">
          {saving ? "Recording…" : "Yes, record payment"}
        </button>
      </div>
    </div>
  ) : (
    <button type="button" disabled={blocked} onClick={() => onConfirm(true)}
      className="mt-3 min-h-11 w-full rounded-lg border border-surface-border bg-surface-elevated text-sm font-semibold disabled:opacity-50">
      Record as paid
    </button>
  );
}

/** Explicitly opened, read-only rehearsal. Never use the account provider or show helper records. */
export function LocalLabelProgress({ local }: { local: LocalInbox }) {
  const [open, setOpen] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ local: LocalInbox; review: ReviewSummary | null }>();
  useEffect(() => {
    if (!open) return;
    let active = true;
    local.read<Progress>("/api/admin/ranking/label/progress?personal_only=true", "").then((response) => {
      if (!active) return;
      const review = { ...response.personal, settlement_id: null };
      if (!validReview(review)) throw new Error("Invalid progress");
      setResult({ local, review });
    }).catch(() => { if (active) setResult({ local, review: null }); });
    return () => { active = false; };
  }, [open, local, attempt]);
  const current = result?.local === local ? result.review : undefined;
  return (
    <section aria-label="Local progress" className="mb-3 rounded-xl border border-surface-border bg-surface-card px-4">
      <p className="pt-3 text-sm text-text-secondary-strong">
        Practice on this device is unpaid. Your answers stay here.
      </p>
      <button type="button" aria-expanded={open} className="min-h-11 w-full text-left text-sm font-semibold"
        onClick={() => { setResult(undefined); setOpen(!open); }}>
        {open ? "Hide local progress" : "View local progress"}
      </button>
      {open && <div className="pb-3">
        <p className="mb-3 text-xs text-text-secondary-strong">Totals cover all practice tasks on this device. Times are Pacific.</p>
        {current ? <Review review={current} practice /> : current === undefined
          ? <p role="status">Checking local progress…</p>
          : <p role="status">Local progress unavailable.</p>}
        {current !== undefined && (
          <button type="button" className="mt-2 min-h-11 text-sm font-semibold"
            onClick={() => { setResult(undefined); setAttempt((n) => n + 1); }}>
            Refresh local progress
          </button>
        )}
      </div>}
    </section>
  );
}

/** Mount only in the account inbox. Discard the prior response on any account change. */
export default function LabelProgress({ expanded = false, onEarnings }: {
  expanded?: boolean;
  onEarnings?: (view: EarningsView) => void;
}) {
  const { mode, accessLevel, secret } = useAdminAuth();
  const uid = useOptionalAuthContext()?.user?.uid;
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);
  const [open, setOpen] = useState(expanded);
  const [helpersOpen, setHelpersOpen] = useState(expanded);
  const owner = accessLevel === "owner";
  const latestRead = useMemo(() => async (signal: AbortSignal) => {
    const data = await adminFetchJSON<Progress>("/api/admin/ranking/label/progress", secret, {
      cache: "no-store", signal,
    });
    if (!validReview(data.personal) || !Array.isArray(data.helpers) ||
        (owner && !data.helpers.every(validReview))) throw new Error("Invalid progress");
    return { personal: data.personal, helpers: owner ? data.helpers : [],
      plan_editor: owner ? data.plan_editor : undefined };
  }, [secret, owner]);
  // A save refreshes every balance. Allow one unfinished action on this
  // snapshot, including during a token renewal for the same signed-in owner.
  const [action, setAction] = useState<{
    row: number; kind: "settings" | "payment" | "catch" | "ideas"; uid?: string; read: typeof latestRead;
  }>();
  const read = owner && uid && action?.uid === uid ? action.read : latestRead;
  const [result, setResult] = useState<{ read: typeof read; revision: number; data: Progress | null }>();
  const eligible = mode === "account" && (owner || accessLevel === "admin" || accessLevel === "labeler");
  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    const finish = (data: Progress | null) => {
      if (!controller.signal.aborted) {
        setAction(undefined);
        setResult({ read, revision, data });
        if (onEarnings) {
          const detail = data?.personal.earning_detail;
          const amount = data?.personal.earnings?.since_payment;
          onEarnings(detail ? { detail, amount: detail.since_payment } : amount ? { amount } : null);
        }
      }
    };
    read(controller.signal).then(finish, () => finish(null));
    return () => controller.abort();
  }, [eligible, read, revision, onEarnings]);

  // A payment can be recorded on another device while a helper is away.
  // Refresh on return without interrupting an owner's settings or confirmation.
  useEffect(() => {
    if (!eligible || owner) return;
    let away = document.visibilityState === "hidden";
    const leave = () => { away = true; };
    const resume = () => {
      if (document.visibilityState === "hidden") return leave();
      if (!away) return;
      away = false;
      setRevision((value) => value + 1);
    };
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", resume);
    return () => {
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("pageshow", resume);
    };
  }, [eligible, owner]);

  if (!eligible) return null;
  const current = result?.read === read && result.revision === revision ? result.data : undefined;
  const begin = (row: number, kind: "settings" | "payment" | "catch" | "ideas", active: boolean) => {
    setNotice("");
    setAction(active ? { row, kind, uid, read } : undefined);
  };
  const refresh = (message: string) => {
    setAction(undefined);
    setNotice(message);
    setRevision((v) => v + 1);
  };
  const payNotSetUp = Boolean(owner && current?.plan_editor && current.plan_editor.values === null);
  const showHelpersCard = Boolean(owner && current && (current.helpers.length > 0 || current.plan_editor !== undefined));
  const refreshButton = (
    <button type="button" disabled={!!action} onClick={() => refresh("")}
      className="mt-2 min-h-11 w-full rounded-lg border border-surface-border text-sm font-semibold disabled:opacity-50">
      Refresh progress
    </button>
  );
  const statusBanner = (
    <>
      {notice && <p role="status" className="pt-3 text-sm font-semibold">{notice}</p>}
      {current && action && <p role="status" className="pt-3 text-sm font-semibold">
        {action.kind === "ideas" ? "Updating the assignment…" : action.kind === "settings"
          ? "Save or discard your changes before refreshing or updating another balance."
          : action.kind === "catch" ? "Confirming a catch. Please wait before making other changes."
          : "Confirm or cancel the payment record before making other changes."}
      </p>}
    </>
  );
  const helpersList = current && owner ? (
    <>
      {current.plan_editor !== undefined && (
        current.plan_editor && validPlanEditor(current.plan_editor)
          ? <LabelPlanEditor key={current.plan_editor.revision} editor={current.plan_editor} onRefresh={refresh}
              blocked={!!action && action.row !== -1} onChange={(dirty) => begin(-1, "settings", dirty)} />
          : <p role="status" className="mb-3 text-sm">Shared pay settings unavailable.</p>
      )}
      {current.helpers.map((helper, i) => (
        <details key={i} className="border-t border-surface-border pb-2">
          <summary className="cursor-pointer py-3 text-sm font-medium [overflow-wrap:anywhere]">
            {helper.label}
            <span className="ml-2 text-xs font-semibold tabular-nums">
              {helper.earning_detail ? `${money(helper.earning_detail.since_payment)} ${helper.earning_detail.provisional ? "estimated " : ""}since last payment` :
                helper.earnings ? `${money(helper.earnings.unpaid)} ${helper.earnings.last_paid_at ? "since last payment" : "unpaid"}` :
                payNotSetUp ? "Pay not set up yet" : "Balance unavailable"}
            </span>
            {action?.row === i && <span className="ml-2 text-xs font-semibold">
              {action.kind === "ideas" ? "Updating" : action.kind === "settings" ? "Unsaved changes" : action.kind === "catch" ? "Confirming catch" : "Awaiting confirmation"}
            </span>}
          </summary>
          <AssignIdeas setting={helper.guess_ideas} blocked={!!action}
            onStart={() => begin(i, "ideas", true)} onRefresh={refresh} />
          {helper.earning_detail && <OwnerBreakdown detail={helper.earning_detail} hourly={helper.hourly} />}
          {helper.catches && <ReviewCatches catches={helper.catches} blocked={!!action}
            onStart={() => begin(i, "catch", true)} onRefresh={refresh} />}
          <RecordPayment helper={helper} onRefresh={refresh} blocked={!!action}
            confirm={action?.row === i && action.kind === "payment"}
            onConfirm={(active) => begin(i, "payment", active)} />
          <details className="mt-2">
            <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium">Review activity and earnings</summary>
            <Review review={helper} helper owner={owner} payNotSetUp={payNotSetUp} />
          </details>
        </details>
      ))}
    </>
  ) : null;

  return (
    <>
      {showHelpersCard && current && (
        <section aria-label="Helper balances" data-testid="helper-balances-card" className="mb-3 rounded-xl border border-surface-border bg-surface-card px-4 text-text-primary shadow-sm">
          {statusBanner}
          <details open={helpersOpen} onToggle={(event) => setHelpersOpen(event.currentTarget.open)}>
            <summary className="min-h-16 cursor-pointer py-3 text-sm font-semibold">
              Helper balances
              <span className="ml-2 text-xs font-normal text-text-secondary-strong">
                {current.helpers.length === 1 ? "1 helper" : `${current.helpers.length} helpers`}
              </span>
            </summary>
            <div className="pb-3">
              <p className="mb-2 text-xs text-text-secondary-strong">
                See one combined balance across Labeling, Arena, and invite links on{" "}
                <Link href="/admin/access" className="font-semibold text-kit-accent underline">
                  Access &amp; Balances
                </Link>
                .
              </p>
              {helpersList}
            </div>
          </details>
        </section>
      )}
      <section aria-label="Your progress" data-testid="your-progress-card" className="mb-3 rounded-xl border border-surface-border bg-surface-card px-4 text-text-primary shadow-sm">
        {!showHelpersCard && statusBanner}
        {current ? (
          <details open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
            <summary className="min-h-16 cursor-pointer py-3 text-sm font-semibold">
              Your progress
              <span className="ml-2 text-xs font-normal text-text-secondary-strong">
                {current.personal.facts.total > 0
                  ? `${current.personal.facts.correct} of ${current.personal.facts.total} facts correct`
                  : "No checks yet"}
                {owner && current.personal.pending > 0 && ` · ${current.personal.pending} waiting for a second look`}
                {!owner && !onEarnings && current.personal.earnings &&
                  ` · ${money(current.personal.earnings.since_payment)} ${current.personal.earnings.last_paid_at ? "since last payment" : "unpaid"}`}
              </span>
            </summary>
            <div className="pb-3">
              <p className="mb-3 text-xs text-text-secondary-strong">
                We check facts. Your opinions don’t have a right or wrong answer. All times Pacific.
              </p>
              <Review review={current.personal} owner={owner} />
              {refreshButton}
            </div>
          </details>
        ) : (
          <div role="status" className="flex min-h-16 flex-wrap items-center justify-between gap-x-3 py-3 text-sm">
            {current === undefined ? "Checking your progress…" : (
              <>Progress unavailable.<button type="button" className="min-h-11 font-semibold" onClick={() => refresh("")}>Try again</button></>
            )}
          </div>
        )}
      </section>
    </>
  );
}
