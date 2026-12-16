"use client";

import { useEffect, useRef, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import LabelingCard from "@/components/admin/LabelingCard";
import {
  badReasons, drawRound, judge, selection, undo,
  type Counts, type Reason, type Receipt, type Round, type Verdict,
} from "@/lib/ranking/discoverRound";

const actions = [
  ["love", "Love", "Move up"],
  ["fine", "Fine", "Keep here"],
  ["bad", "Bad", "Move down"],
  ["kill", "Kill", "Hide for all"],
] as const;
const secondary = "min-h-11 rounded-xl border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-primary disabled:opacity-50";
const primary = "min-h-12 w-full rounded-xl bg-kit-accent px-4 text-base font-semibold text-text-inverse disabled:opacity-50";

export function DiscoverRow({ open, title, start }: {
  open: () => void; title: string; start: React.ReactNode;
}) {
  return (
    <button type="button" data-testid="label-inbox-discover" aria-haspopup="dialog"
      onClick={open}
      className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left hover:bg-surface-elevated">
      {start}
      <span className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-semibold text-text-primary">{title}</span>
        <span className="rounded border border-surface-border bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong">Up to 20</span>
      </span>
      <span className="mt-1 block text-xs text-text-secondary-strong">Help decide what appears first in Discover.</span>
    </button>
  );
}

/** The inbox stays mounted under the dialog, including any unfinished edits. */
export default function DiscoverRound({ close }: { close: () => void }) {
  const { mode, accessLevel, secret } = useAdminAuth();
  if (mode !== "account" || accessLevel !== "owner" || !secret) return null;
  return <Review secret={secret} close={close} />;
}

function Review({ secret, close }: { secret: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState<Round>();
  const [counts, setCounts] = useState<Counts>();
  // A null entry is a local skip. It has no receipt to delete.
  const [history, setHistory] = useState<(Receipt | null)[]>([]);
  const [finished, setFinished] = useState(false);
  const [choice, setChoice] = useState<"bad" | "kill" | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [stale, setStale] = useState<number[]>([]);
  const card = round?.items[history.length];
  const done = round && (!card || finished);
  const answered = history.filter(Boolean).length;
  const hidden = history.filter((entry) => entry?.hidden).length;

  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => {
      pending.current?.abort();
      node.close();
    };
  }, []);
  useEffect(() => {
    if (dialog.current) dialog.current.scrollTop = 0;
  }, [card, done]);

  async function run(task: (signal: AbortSignal) => Promise<void>, failure: string) {
    if (pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await task(request.signal);
    } catch {
      if (!request.signal.aborted) setError(failure);
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }

  function start() {
    void run(async (signal) => {
      const next = await drawRound(secret, signal);
      setRound(next);
      setCounts(next);
      setHistory([]);
      setStale([]);
      setChoice(null);
      setFinished(false);
    }, "Could not load a verified round. Try again.");
  }

  function answer(label: Verdict, reason?: Reason) {
    if (!card || stale.includes(card.market_id)) return;
    void run(async (signal) => {
      const receipt = await judge(secret, signal, card, label, reason);
      setChoice(null);
      if (receipt === "stale") {
        setStale([...stale, card.market_id]);
        return;
      }
      setCounts(receipt);
      setHistory([...history, receipt]);
      setNotice(receipt.hidden
        ? (receipt.in_roundup ? "Hidden from everyone, with the roundup it sits in." : "Hidden from everyone")
        : "Saved for Discover ranking");
    }, "Could not confirm this answer. Check before trying again.");
  }

  function undoLast() {
    if (!history.length) return;
    void run(async (signal) => {
      const last = history[history.length - 1];
      if (last) setCounts(await undo(secret, signal, last));
      setHistory(history.slice(0, -1));
      setChoice(null);
      setFinished(false);
      setNotice(last ? "Answer removed" : "Skip undone");
    }, "Could not confirm the undo. Check before trying again.");
  }

  function leave() {
    if (busy) return;
    if (choice) setChoice(null);
    else if (card && history.length && !finished) setFinished(true);
    else close();
  }

  return (
    <dialog ref={dialog} aria-label="Discover cards" onCancel={(event) => { event.preventDefault(); leave(); }}
      className="m-auto max-h-[94dvh] w-[calc(100%-1rem)] max-w-md overscroll-contain rounded-2xl bg-surface-deep p-4 text-text-primary shadow-lg backdrop:bg-text-primary/50">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Discover cards</h2>
        <button type="button" disabled={busy} className="min-h-11 min-w-11 text-sm font-semibold text-kit-accent" onClick={leave}>
          {choice ? "Back" : card && history.length && !finished ? "Finish now" : "Back to inbox"}
        </button>
      </div>
      {notice && <p role="status" className="mb-3 text-sm font-semibold text-kit-accent">{notice}</p>}
      {error && <p role="alert" className="mb-3 text-sm font-semibold text-kit-warn">{error}</p>}
      {!round ? (
        <div className="space-y-4">
          <p className="text-sm leading-relaxed">Help choose what readers see first. Review up to 20 cards from the current feed. Stop after any card.</p>
          <dl className="divide-y divide-surface-border rounded-xl bg-surface-card px-4 text-sm">
            {actions.map(([id, title, hint]) => (
              <div key={id} className="flex justify-between gap-2 py-3">
                <dt className="font-semibold">{title}</dt>
                <dd className="text-right text-text-secondary-strong">{id === "kill" ? "Hide from everyone" : id === "bad" ? "Move down, optional reason" : hint}</dd>
              </div>
            ))}
          </dl>
          <p className="text-sm text-text-secondary-strong">Skip leaves a card unanswered. Undo takes back your last action.</p>
          <button type="button" disabled={busy} className={primary} onClick={start}>{busy ? "Loading…" : "Start round"}</button>
        </div>
      ) : done ? (
        <div className="space-y-4">
          <h3 className="text-xl font-semibold">{round.items.length ? "Round complete" : "No new cards to review"}</h3>
          <p className="text-sm text-text-secondary-strong">Love, Fine and Bad help rank Discover. Kill hides a card from everyone.</p>
          <dl className="divide-y divide-surface-border rounded-xl bg-surface-card px-4 text-sm tabular-nums">
            {[
              ["Answered this round", answered],
              ["Hidden this round", hidden],
              ["Discover judgments stored", counts?.total],
              ["Held back for testing", counts?.held_back],
            ].map(([title, n]) => (
              <div key={title} className="flex justify-between gap-2 py-3"><dt>{title}</dt><dd className="font-semibold">{n}</dd></div>
            ))}
          </dl>
          <button type="button" className={primary} disabled={busy} onClick={start}>{busy ? "Loading…" : "Start a fresh round"}</button>
        </div>
      ) : card && (
        <>
          <div aria-live="polite" className="mb-3 flex flex-wrap justify-between gap-2 text-sm font-medium">
            <span>{selection[card.selection_reason]}</span>
            <span className="tabular-nums text-text-secondary-strong">{history.length + 1} of {round.items.length}</span>
          </div>
          <div className="[overflow-wrap:anywhere]"><LabelingCard inbox card={card} /></div>
          {stale.includes(card.market_id) ? (
            <p role="alert" className="mt-3 text-sm text-kit-warn">No new answer saved. The card changed or is unavailable, or you already reviewed this story.</p>
          ) : choice === "bad" ? (
            <div className="mt-4 space-y-2">
              <p className="font-semibold">Why Bad?</p>
              <p className="text-sm text-text-secondary-strong">Tap a reason to save, or save without one.</p>
              <div className="grid grid-cols-2 gap-2">
                {Object.entries(badReasons).map(([reason, title]) => (
                  <button key={reason} type="button" className={secondary} disabled={busy}
                    onClick={() => answer("bad", reason as Reason)}>{title}</button>
                ))}
              </div>
              <button type="button" disabled={busy} className={primary} onClick={() => answer("bad")}>Skip reason</button>
            </div>
          ) : choice === "kill" ? (
            <div className="mt-4 space-y-3">
              <p className="font-semibold">
                {card.in_roundup ? "Hide this card and the roundup it sits in from everyone?" : "Hide this card from everyone on Discover?"}
              </p>
              <button type="button" disabled={busy} className="min-h-12 w-full rounded-xl border border-accent-danger bg-surface-card px-3 font-semibold text-text-primary disabled:opacity-50" onClick={() => answer("kill")}>Yes, hide from everyone</button>
            </div>
          ) : (
            <div className="mt-4 grid grid-cols-2 gap-2">
              {actions.map(([label, title, hint]) => (
                <button key={label} type="button" disabled={busy}
                  className={secondary + " py-2"} onClick={() => {
                    if (label === "bad" || label === "kill") {
                      setNotice("");
                      setError("");
                      setChoice(label);
                    } else answer(label);
                  }}>
                  {title}<span className="block text-xs font-normal text-text-secondary-strong">{hint}</span>
                </button>
              ))}
            </div>
          )}
        </>
      )}
      {!choice && (history.length > 0 || card) && (
        <div className="mt-3 flex justify-between gap-2">
          <button type="button" disabled={!history.length || busy} className={secondary} onClick={undoLast}>Undo</button>
          {!done && <button type="button" disabled={busy} className={secondary} onClick={() => {
            setError("");
            setNotice("Skipped");
            setHistory([...history, null]);
          }}>Skip</button>}
        </div>
      )}
    </dialog>
  );
}
