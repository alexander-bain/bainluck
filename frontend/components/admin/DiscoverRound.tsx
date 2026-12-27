"use client";

import { useEffect, useRef, useState } from "react";
import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import LabelingCard from "@/components/admin/LabelingCard";
import {
  drawRound, judge, selection,
  type Counts, type Receipt, type Round, type Verdict,
} from "@/lib/ranking/discoverRound";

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

type RoundProps = {
  close: () => void;
  skips: React.MutableRefObject<Set<number>>;
};

/** The inbox stays mounted under the dialog, including any unfinished edits. */
export default function DiscoverRound(props: RoundProps) {
  const { mode, accessLevel, secret } = useAdminAuth();
  if (mode !== "account" || accessLevel !== "owner" || !secret) return null;
  return <Review {...props} secret={secret} />;
}

function Review({ secret, close, skips }: RoundProps & { secret: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState<Round>();
  const [counts, setCounts] = useState<Counts>();
  // The last confirmed grade of each card so far. Null is a card without one, like a skip.
  const [history, setHistory] = useState<(Receipt | null)[]>([]);
  // Cards whose last save got no reply, so nobody knows which grade the server has.
  const [unsure, setUnsure] = useState<number[]>([]);
  // The earlier card being looked at again. Null is the next card nobody has seen yet.
  const [again, setAgain] = useState<number | null>(null);
  const [finished, setFinished] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [stale, setStale] = useState<number[]>([]);
  const place = again ?? history.length;
  const card = round?.items[place];
  const refused = Boolean(card && stale.includes(card.market_id));
  const doubt = Boolean(card && unsure.includes(card.market_id));
  const given = again === null || doubt ? null : history[again];
  const done = round && (!card || finished);
  const settled = history.filter((_, i) => !unsure.includes(round!.items[i].market_id));
  const answered = settled.filter(Boolean).length;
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

  async function run(task: (signal: AbortSignal) => Promise<void>, failed: () => void) {
    if (pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await task(request.signal);
    } catch {
      if (!request.signal.aborted) failed();
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }

  function start() {
    void run(async (signal) => {
      const next = await drawRound(secret, signal);
      // Filter only after the complete draw has passed validation. Keep served ranks.
      setRound({ ...next, items: next.items.filter(item => !skips.current.has(item.market_id)) });
      setCounts(next);
      setHistory([]);
      setUnsure([]);
      setStale([]);
      setFinished(false);
    }, () => setError("Could not load a verified round. Try again."));
  }

  /** One card back. Nothing is sent until another grade is chosen. */
  function back() {
    if (pending.current || place === 0) return;
    setError("");
    setNotice("");
    setFinished(false);
    setAgain(place - 1);
  }

  function next() {
    if (pending.current || again === null) return;
    setError("");
    setNotice("");
    setAgain(again + 1 < history.length ? again + 1 : null);
  }

  function answer(label: Verdict) {
    if (!card || refused) return;
    if (given?.label === label) return next();
    const id = card.market_id;
    const without = (ids: number[]) => ids.filter((other) => other !== id);
    /** Put this card's grade in its place, whether it is the newest card or an earlier one. */
    const record = (receipt: Receipt | null) =>
      setHistory(again === null ? [...history, receipt] : history.map((old, i) => (i === again ? receipt : old)));
    void run(async (signal) => {
      const receipt = await judge(secret, signal, card, label, doubt || Boolean(given));
      setUnsure(without);
      if (receipt === "stale") {
        setStale([...stale, id]);
        if (again !== null) record(null);
        return;
      }
      skips.current.delete(id);
      setCounts(receipt);
      record(receipt);
      if (again !== null) setAgain(again + 1 < history.length ? again + 1 : null);
      setNotice(given ? "Grade changed." : "Grade saved.");
    }, () => setUnsure((ids) => [...without(ids), id]));
  }

  function skip() {
    if (pending.current || !card) return;
    setError("");
    skips.current.add(card.market_id);
    setNotice("Skipped");
    setHistory([...history, null]);
  }

  function leave() {
    if (busy) return;
    if (card && history.length && !finished) {
      setAgain(null);
      setFinished(true);
    } else close();
  }

  return (
    <dialog ref={dialog} aria-label="Discover cards" onCancel={(event) => { event.preventDefault(); leave(); }}
      className="m-auto max-h-[94dvh] w-[calc(100%-1rem)] max-w-md overscroll-contain rounded-2xl bg-surface-deep p-4 text-text-primary shadow-lg backdrop:bg-text-primary/50">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Discover cards</h2>
        <button type="button" disabled={busy} className="min-h-11 min-w-11 text-sm font-semibold text-kit-accent" onClick={leave}>
          {card && history.length && !finished ? "Finish now" : "Back to inbox"}
        </button>
      </div>
      {notice && <p role="status" className="mb-3 text-sm font-semibold text-kit-accent">{notice}</p>}
      {error && <p role="alert" className="mb-3 text-sm font-semibold text-kit-warn">{error}</p>}
      {!round ? (
        <div className="space-y-4">
          <p className="text-sm leading-relaxed">Help choose what readers see first. Review up to 20 cards from the current feed. Stop after any card.</p>
          <p className="text-sm text-text-secondary-strong">Drop records a grade. It does not remove the card. Skip leaves it unanswered.</p>
          <button type="button" disabled={busy} className={primary} onClick={start}>{busy ? "Loading…" : "Start round"}</button>
        </div>
      ) : done ? (
        <div className="space-y-4">
          <h3 className="text-xl font-semibold">{round.items.length ? "Round complete" : "No new cards to review"}</h3>
          <p className="text-sm text-text-secondary-strong">These grades help us check which cards belong on Discover.</p>
          <dl className="divide-y divide-surface-border rounded-xl bg-surface-card px-4 text-sm tabular-nums">
            {[
              ["Answered this round", answered],
              ["Skipped this round", settled.length - answered],
              ...(unsure.length ? [["Not confirmed", unsure.length] as const] : []),
              // A grade that was saved without a reply is not in these two yet.
              ["Discover judgments stored", `${unsure.length ? "At least " : ""}${counts?.total}`],
              ["Held back for testing", `${unsure.length ? "At least " : ""}${counts?.held_back}`],
            ].map(([title, n]) => (
              <div key={title} className="flex justify-between gap-2 py-3"><dt>{title}</dt><dd className="font-semibold">{n}</dd></div>
            ))}
          </dl>
          <button type="button" className={primary} disabled={busy} onClick={start}>{busy ? "Loading…" : "Start a fresh round"}</button>
          {history.length > 0 && (
            <button type="button" className={secondary + " w-full"} disabled={busy} onClick={back}>Back to last card</button>
          )}
        </div>
      ) : card && (
        <>
          <div className="mb-3 flex items-center gap-2 text-sm font-medium">
            <button type="button" disabled={busy || place === 0} className={secondary} onClick={back}>← Back</button>
            {again !== null && <button type="button" disabled={busy} className={secondary} onClick={next}>Next →</button>}
            <div aria-live="polite" className="flex grow flex-wrap items-center justify-between gap-x-2">
              <span>{again === null && selection[card.selection_reason]}</span>
              <span className="tabular-nums text-text-secondary-strong">{place + 1} of {round.items.length}</span>
            </div>
          </div>
          {doubt ? (
            <p role="alert" data-testid="discover-earlier-grade" className="mb-3 text-sm font-semibold text-kit-warn">
              Could not confirm your grade on this card. Choose again.
            </p>
          ) : again !== null && !refused && (
            <p role="status" data-testid="discover-earlier-grade" className="mb-3 text-sm text-text-secondary-strong">
              {given ? <>You chose <strong className="text-text-primary">{round.choices.find(({ value }) => value === given.label)?.label}</strong>. Tap another to change it.</>
                : "This card has no grade yet."}
            </p>
          )}
          <div className="[overflow-wrap:anywhere]"><LabelingCard inbox card={card} /></div>
          {refused ? (
            <p role="alert" className="mt-3 text-sm text-kit-warn">No new answer saved. The card changed or is unavailable, or you already reviewed this story.</p>
          ) : (
            <div className="mt-4 grid grid-cols-2 gap-2">
              {round.choices.map(({ value, label, hint }) => (
                <button key={value} type="button" disabled={busy} aria-pressed={again === null ? undefined : given?.label === value}
                  className={secondary + " py-2 aria-pressed:border-kit-accent aria-pressed:bg-kit-accent/10"} onClick={() => answer(value)}>
                  {label}<span className="block text-xs font-normal text-text-secondary-strong">{hint}</span>
                </button>
              ))}
              {again === null && <button type="button" disabled={busy} className={secondary} onClick={skip}>Skip</button>}
            </div>
          )}
          {again === null && refused && <button type="button" disabled={busy}
            className={secondary + " mt-3"} onClick={skip}>Skip</button>}
        </>
      )}
    </dialog>
  );
}
