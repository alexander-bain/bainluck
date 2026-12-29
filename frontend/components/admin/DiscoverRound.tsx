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
  /** `saved` is whether the server confirmed a grade while this was open. */
  close: (saved: boolean) => void;
  skips: React.MutableRefObject<Set<number>>;
};

/** The inbox stays mounted under the dialog, including any unfinished edits. */
export default function DiscoverRound(props: RoundProps) {
  const { mode, accessLevel, secret } = useAdminAuth();
  if (mode !== "account" || accessLevel !== "owner" || !secret) return null;
  return <Review {...props} secret={secret} />;
}

/** A card the round has been past. */
interface Past {
  /** The grade chosen. Null is a skip. */
  label: Verdict | null;
  /**
   * "held" is chosen and not sent yet, so it can still change. "unsure" was sent and got no reply, so
   * it can be tried again. "refused" is the server's no: nothing new is stored. "unknown" is a no after
   * a try without a reply, when the first try may be the one that is stored.
   */
  is: "held" | "unsure" | "unknown" | "saved" | "refused" | "skipped";
}
const REFUSED = "The card changed or is unavailable, or you already reviewed this story.";
/** The second tap of a double tap must not grade the card that has just come up. */
const DOUBLE_TAP_MS = 300;

/**
 * The server keeps one row per card and preserves earlier answers when `revise` is set
 * (#16314 / 905 A). The newest unanswered grade waits here until the owner goes on,
 * finishes or leaves; saved grades can also be revised via Back with history preserved.
 */
function Review({ secret, close, skips }: RoundProps & { secret: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const drawing = useRef<AbortController | null>(null);
  const working = useRef(false);
  const hideWhileWorking = useRef(false);
  const pendingUnmountFlush = useRef(false);
  const unmounted = useRef(false);
  const anySaved = useRef(false);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState<Round>();
  const [counts, setCounts] = useState<Counts>();
  const [past, setPast] = useState<Past[]>([]);
  // Keep refs updated in lockstep with React state so visibility/unmount handlers
  // firing right after a reply resolves (before React re-renders) never see a stale
  // list or re-send an already-saved card (#16314).
  const pastRef = useRef<Past[]>([]);
  const roundRef = useRef<Round | undefined>(undefined);
  // The earlier card index being looked at again. Null means the next unanswered card.
  const [again, setAgain] = useState<number | null>(null);
  const [finished, setFinished] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const quietUntil = useRef(0);

  function commitPast(nextPast: Past[]) {
    pastRef.current = nextPast;
    setPast(nextPast);
  }
  function commitRound(nextRound: Round | undefined) {
    roundRef.current = nextRound;
    setRound(nextRound);
  }

  const next = round?.items[past.length];
  const last = past.at(-1);
  const place = again ?? past.length;
  const card = round?.items[place];
  const done = round && (!card || finished);
  const looking = again !== null && !done ? past[again] : undefined;
  const open = !looking || looking.is !== "refused";
  const many = (...kinds: Past["is"][]) => past.filter(({ is }) => kinds.includes(is)).length;
  const unconfirmed = many("unsure", "unknown");
  const named = (value?: Verdict | null) => round?.choices.find((choice) => choice.value === value)?.label;

  function flushHeldOnHide() {
    const currentRound = roundRef.current;
    const currentPast = pastRef.current;
    const currentLast = currentPast.at(-1);
    if (!currentRound || currentLast?.is !== "held") return;
    void run(async () => {
      const sent = await sendLast(currentLast, currentPast, currentRound);
      commitPast(sent.past);
    });
  }

  function flushHeldOnUnmount() {
    const currentRound = roundRef.current;
    const currentPast = pastRef.current;
    const currentLast = currentPast.at(-1);
    if (!currentRound) return;
    if (working.current) {
      // Arm deferred unmount flush even when currentLast is not yet "held"
      // (e.g., goOn saving card 1 or retrying an "unsure" card before recording card 2).
      pendingUnmountFlush.current = true;
      return;
    }
    if (currentLast?.is !== "held") return;
    const targetCard = currentRound.items[currentPast.length - 1];
    if (!targetCard) return;
    commitPast([...currentPast.slice(0, -1), { ...currentLast, is: "saved" }]);
    judge(secret, new AbortController().signal, targetCard, currentLast.label!).catch(() => {});
  }

  useEffect(() => {
    unmounted.current = false;
    pendingUnmountFlush.current = false;
    const node = dialog.current!;
    node.showModal();
    // A phone may drop a page once it is put away, and says nothing more.
    const away = () => {
      if (document.visibilityState === "hidden") {
        if (working.current) hideWhileWorking.current = true;
        else flushHeldOnHide();
      } else {
        hideWhileWorking.current = false;
      }
    };
    document.addEventListener("visibilitychange", away);
    return () => {
      unmounted.current = true;
      document.removeEventListener("visibilitychange", away);
      drawing.current?.abort();
      flushHeldOnUnmount();
      node.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (dialog.current) dialog.current.scrollTop = 0;
  }, [card, done]);

  async function run(task: () => Promise<void>) {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await task();
    } finally {
      hideWhileWorking.current = false;
      pendingUnmountFlush.current = false;
      working.current = false;
      setBusy(false);
    }
  }

  function start() {
    void run(async () => {
      const request = new AbortController();
      drawing.current = request;
      try {
        const drawn = await drawRound(secret, request.signal);
        // Filter only after the complete draw has passed validation. Keep served ranks.
        commitRound({ ...drawn, items: drawn.items.filter(item => !skips.current.has(item.market_id)) });
        setCounts(drawn);
        commitPast([]);
        setAgain(null);
        setFinished(false);
      } catch {
        if (!request.signal.aborted) setError("Could not load a verified round. Try again.");
      } finally {
        drawing.current = null;
      }
    });
  }

  /** Send the last grade if it is still held/unsure. `sure` is false when no reply came. */
  async function sendLast(
    entry = pastRef.current.at(-1),
    basePast = pastRef.current,
    currentRound = roundRef.current,
  ): Promise<{ past: Past[]; sure: boolean }> {
    if (!currentRound || (entry?.is !== "held" && entry?.is !== "unsure")) {
      return { past: basePast, sure: true };
    }
    const targetCard = currentRound.items[basePast.length - 1];
    if (!targetCard) return { past: basePast, sure: true };
    const now = (is: Past["is"], label: Verdict | null = entry.label) => [
      ...basePast.slice(0, -1),
      { ...entry, label, is },
    ];
    try {
      const receipt = await judge(secret, new AbortController().signal, targetCard, entry.label!, entry.is === "unsure");
      if (receipt !== "stale") {
        anySaved.current = true;
        setCounts(receipt);
        const updated = now("saved");
        pastRef.current = updated;
        return { past: updated, sure: true };
      }
      setError(entry.is === "held" ? `Your last grade was not saved. ${REFUSED}` : "Could not confirm your last grade. It may be saved.");
      const updated = now(entry.is === "held" ? "refused" : "unknown");
      pastRef.current = updated;
      return { past: updated, sure: true };
    } catch {
      setError("Could not confirm your last grade. Try again.");
      const updated = now("unsure");
      pastRef.current = updated;
      return { past: updated, sure: false };
    }
  }

  /** Answer or skip the next card, once the grade before it is stored. */
  function goOn(label: Verdict | null) {
    const currentRound = roundRef.current;
    const currentNext = currentRound?.items[pastRef.current.length];
    if (!currentRound || !currentNext || Date.now() < quietUntil.current) return;
    void run(async () => {
      const { past: sent, sure } = await sendLast();
      if (!sure) return commitPast(sent);
      const ends = sent.length + 1 === currentRound.items.length;
      const entry: Past = { label, is: label ? "held" : "skipped" };
      let nextPast: Past[] = [...sent, entry];
      // Update pastRef synchronously right after the previous reply resolves so
      // a visibilitychange event firing before React re-renders sees the new
      // held choice and never re-sends the already-saved card.
      commitPast(nextPast);
      if (!label) skips.current.add(currentNext.market_id);
      const flushNow =
        Boolean(label) &&
        ((hideWhileWorking.current &&
          document.visibilityState === "hidden" &&
          !unmounted.current) ||
          (unmounted.current && pendingUnmountFlush.current));
      hideWhileWorking.current = false;
      pendingUnmountFlush.current = false;
      if (flushNow) {
        const exitSend = await sendLast(entry, nextPast, currentRound);
        nextPast = exitSend.past;
        commitPast(nextPast);
        if (!unmounted.current) {
          setAgain(ends && !exitSend.sure ? nextPast.length - 1 : null);
          quietUntil.current = Date.now() + DOUBLE_TAP_MS;
        }
        return;
      }
      if (unmounted.current) return;
      // No card comes after the last one to go back from, so its grade stays in sight until it is saved.
      setAgain(ends && Boolean(label) ? nextPast.length - 1 : null);
      if (!label) setNotice("Skipped");
      else if (!ends) setNotice(`You chose ${named(label)}. Tap Back to change it.`);
      quietUntil.current = Date.now() + DOUBLE_TAP_MS;
    });
  }

  /** Flush any held choice at the end if the page hid or unmounted while work was in flight. */
  async function flushHeldAfterWork(): Promise<{ flushed: boolean; sure: boolean }> {
    const currentRound = roundRef.current;
    const currentPast = pastRef.current;
    const currentLast = currentPast.at(-1);
    const hiddenExit =
      hideWhileWorking.current &&
      document.visibilityState === "hidden" &&
      !unmounted.current;
    const unmountExit = unmounted.current && pendingUnmountFlush.current;
    hideWhileWorking.current = false;
    pendingUnmountFlush.current = false;
    if ((!hiddenExit && !unmountExit) || !currentRound || currentLast?.is !== "held") {
      return { flushed: false, sure: true };
    }
    const exitSend = await sendLast(currentLast, currentPast, currentRound);
    commitPast(exitSend.past);
    return { flushed: true, sure: exitSend.sure };
  }

  /** Revise an earlier card (held, skipped, unsure, unknown, or already saved). */
  function answer(label: Verdict) {
    if (again === null || !looking) return goOn(label);
    if (Date.now() < quietUntil.current) return;
    const currentRound = roundRef.current;
    const targetCard = currentRound?.items[again];
    if (working.current || !currentRound || !targetCard || looking.is === "refused") return;

    const index = again;
    const advanceAfter = () => {
      if (index + 1 < pastRef.current.length) setAgain(index + 1);
      else if (currentRound.items[pastRef.current.length]) setAgain(null);
      else setAgain(index);
    };

    // Re-tapping the already-chosen saved/held grade is a no-op that moves forward.
    if (looking.label === label && (looking.is === "held" || looking.is === "saved")) {
      setError("");
      setNotice("");
      advanceAfter();
      quietUntil.current = Date.now() + DOUBLE_TAP_MS;
      return;
    }

    void run(async () => {
      const currentPast = pastRef.current;
      const isLastSlot = index === currentPast.length - 1;
      // Only a held grade at the very end can be changed locally before sending.
      if (looking.is === "held" || (looking.is === "skipped" && isLastSlot)) {
        const entry: Past = { label, is: "held" };
        const updated = currentPast.map((old, i) => (i === index ? entry : old));
        commitPast(updated);
        skips.current.delete(targetCard.market_id);
        if (label !== looking.label) setNotice(`Changed to ${named(label)}.`);
        advanceAfter();
        quietUntil.current = Date.now() + DOUBLE_TAP_MS;
        return;
      }

      // Send saved revision / retry / earlier-skip grade immediately with opt-in `revise`.
      const revise = looking.is === "saved" || looking.is === "unsure" || looking.is === "unknown";
      try {
        try {
          const receipt = await judge(secret, new AbortController().signal, targetCard, label, revise);
          if (receipt !== "stale") {
            anySaved.current = true;
            setCounts(receipt);
            const updated = pastRef.current.map((old, i) =>
              i === index ? { label, is: "saved" as const } : old,
            );
            commitPast(updated);
            skips.current.delete(targetCard.market_id);
            if (label !== looking.label) setNotice(`Changed to ${named(label)}.`);
            advanceAfter();
            quietUntil.current = Date.now() + DOUBLE_TAP_MS;
            return;
          }
          // 409 refusal: preserve any previously saved answer intact!
          if (looking.is === "saved") {
            setError(`No new answer saved. ${REFUSED}`);
          } else {
            setError(
              looking.is === "skipped"
                ? `Your last grade was not saved. ${REFUSED}`
                : "Could not confirm your last grade. It may be saved.",
            );
            const nextState: Past["is"] = looking.is === "skipped" ? "refused" : "unknown";
            commitPast(
              pastRef.current.map((old, i) =>
                i === index ? { ...old, is: nextState } : old,
              ),
            );
          }
        } catch {
          setError("Could not confirm your last grade. Try again.");
          commitPast(
            pastRef.current.map((old, i) =>
              i === index ? { label, is: "unsure" as const } : old,
            ),
          );
        }
      } finally {
        await flushHeldAfterWork();
      }
    });
  }

  function stepBack() {
    if (working.current || place === 0) return;
    setError("");
    setNotice("");
    setFinished(false);
    setAgain(place - 1);
  }

  function stepNext() {
    if (working.current || again === null) return;
    setError("");
    setNotice("");
    setFinished(false);
    setAgain(again + 1 < past.length ? again + 1 : null);
  }

  function finish() {
    void run(async () => {
      const sent = await sendLast();
      commitPast(sent.past);
      setAgain(null);
      setFinished(true);
    });
  }

  function leave() {
    if (busy) return;
    if (card && past.length && !finished) finish();
    else close(anySaved.current);
  }

  return (
    <dialog ref={dialog} aria-label="Discover cards" onCancel={(event) => { event.preventDefault(); leave(); }}
      className="m-auto max-h-[94dvh] w-[calc(100%-1rem)] max-w-md overscroll-contain rounded-2xl bg-surface-deep p-4 text-text-primary shadow-lg backdrop:bg-text-primary/50">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Discover cards</h2>
        <button type="button" disabled={busy} className="min-h-11 min-w-11 text-sm font-semibold text-kit-accent" onClick={leave}>
          {card && past.length && !finished ? "Finish now" : "Back to inbox"}
        </button>
      </div>
      {notice && <p role="status" className="mb-3 text-sm font-semibold text-kit-accent">{notice}</p>}
      {error && <p role="alert" className="mb-3 text-sm font-semibold text-kit-warn">{error}</p>}
      {!round ? (
        <div className="space-y-4">
          <p className="text-sm leading-relaxed">Help choose what readers see first. Review up to 20 cards from the current feed. Stop after any card.</p>
          <p className="text-sm text-text-secondary-strong">Drop records a grade. It does not remove the card. Skip leaves it unanswered.</p>
          <p className="text-sm text-text-secondary-strong">Back lets you revise earlier grades while keeping your first answer in history.</p>
          <button type="button" disabled={busy} className={primary} onClick={start}>{busy ? "Loading…" : "Start round"}</button>
        </div>
      ) : done ? (
        <div className="space-y-4">
          <h3 className="text-xl font-semibold">{round.items.length ? "Round complete" : "No new cards to review"}</h3>
          <p className="text-sm text-text-secondary-strong">These grades help us check which cards belong on Discover.</p>
          <dl className="divide-y divide-surface-border rounded-xl bg-surface-card px-4 text-sm tabular-nums">
            {[
              ["Answered this round", many("saved")],
              ["Skipped this round", many("skipped")],
              ...(many("refused") ? [["Not saved", many("refused")] as const] : []),
              ...(unconfirmed ? [["Not confirmed", unconfirmed] as const] : []),
              // A grade that was saved without a reply is not in these two.
              ["Discover judgments stored", `${unconfirmed ? "At least " : ""}${counts?.total}`],
              ["Held back for testing", `${unconfirmed ? "At least " : ""}${counts?.held_back}`],
            ].map(([title, n]) => (
              <div key={title} className="flex justify-between gap-2 py-3"><dt>{title}</dt><dd className="font-semibold">{n}</dd></div>
            ))}
          </dl>
          <button type="button" className={primary} disabled={busy} onClick={start}>{busy ? "Loading…" : "Start a fresh round"}</button>
          {past.length > 0 && (
            <button type="button" className={secondary + " w-full"} disabled={busy} onClick={stepBack}>Back to last card</button>
          )}
        </div>
      ) : card && (
        <>
          <div className="mb-3 flex items-center gap-2 text-sm font-medium">
            <button type="button" disabled={busy || place === 0} className={secondary} onClick={stepBack}>← Back</button>
            {again !== null && next && <button type="button" disabled={busy} className={secondary} onClick={stepNext}>Next →</button>}
            <div aria-live="polite" className="flex grow flex-wrap items-center justify-between gap-x-2">
              <span>{again === null && selection[card.selection_reason]}</span>
              <span className="tabular-nums text-text-secondary-strong">{place + 1} of {round.items.length}</span>
            </div>
          </div>
          {looking && (
            <p data-testid="discover-last-grade" className="mb-3 text-sm text-text-secondary-strong">
              {looking.is === "held" || looking.is === "saved"
                ? <>You chose <strong className="text-text-primary">{named(looking.label)}</strong>. Tap another to change it.</>
                : looking.is === "unsure" ? "Could not confirm your grade on this card. Choose again."
                : looking.is === "unknown" ? "Could not confirm your grade on this card. It may be saved."
                : looking.is === "refused" ? `No new answer saved. ${REFUSED}`
                : "You skipped this card."}
            </p>
          )}
          <div className="[overflow-wrap:anywhere]"><LabelingCard inbox card={card} /></div>
          {open && (
            <div className="mt-4 grid grid-cols-2 gap-2">
              {round.choices.map(({ value, label, hint }) => (
                <button
                  key={value}
                  type="button"
                  disabled={busy}
                  aria-pressed={Boolean(looking && (looking.is === "held" || looking.is === "saved") && looking.label === value)}
                  className={secondary + " py-2 aria-pressed:border-kit-accent aria-pressed:bg-kit-accent/10"}
                  onClick={() => answer(value)}
                >
                  {label}<span className="block text-xs font-normal text-text-secondary-strong">{hint}</span>
                </button>
              ))}
              {!looking && <button type="button" disabled={busy} className={secondary} onClick={() => goOn(null)}>Skip</button>}
            </div>
          )}
          {again !== null && !next && (
            <button type="button" disabled={busy} className={primary + " mt-4"} onClick={finish}>
              {last?.is === "held" || last?.is === "unsure" ? "Save and finish" : "Finish"}
            </button>
          )}
        </>
      )}
    </dialog>
  );
}
