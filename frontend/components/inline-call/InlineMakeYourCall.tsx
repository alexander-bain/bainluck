"use client";

// One tap on a page about a live chance: say what you would give it, see how far that is from Bain
// Luck's number, and go on to today's five cards (#15273).
//
// The page has printed its number already, so nothing here acts as if it were hidden. What a call
// was compared with is kept from the moment of the tap: live updates never rewrite it.

import Link from "next/link";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import SectionErrorBoundary from "@/components/SectionErrorBoundary";

import {
  INLINE_CALL_CHANCES,
  inlineCallLines,
  inlineCallWayIn,
  loadInlineCall,
  saveInlineCall,
  type InlineCall,
  type InlineCallKind,
} from "./inlineCall";

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

const FOCUS_RING = "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40";

// Clear of the site header, and of the tab bar and the privacy notice, when a tap brings up the answer.
const CARD =
  "scroll-mt-20 scroll-mb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] " +
  `rounded-card bg-surface-card p-4 shadow-card ${FOCUS_RING}`;

export interface InlineMakeYourCallProps {
  kind: InlineCallKind;
  id: number;
  /** Whose chance it is, as the page names them. */
  subject: string;
  /** The whole percent the page prints for them, and the way it prints it. */
  percent: number | null;
  printed: string;
  /** False when the page has no live chance to compare with: over, stopped, called off, or not our own number. */
  open: boolean;
  /** False where the page has its own button into the game right under this card. */
  showPlay?: boolean;
}

export default function InlineMakeYourCall(props: InlineMakeYourCallProps) {
  return (
    <SectionErrorBoundary label="Your call" resetKey={props.id}>
      {/* Another game, or another team, starts from nothing. */}
      <MakeYourCall key={`${props.kind}-${props.id}-${props.subject}`} {...props} />
    </SectionErrorBoundary>
  );
}

function MakeYourCall({ kind, id, subject, percent, printed, open, showPlay = true }: InlineMakeYourCallProps) {
  const card = useRef<HTMLElement>(null);
  const chips = useRef<HTMLDivElement>(null);
  const [call, setCall] = useState<InlineCall | null>(null);
  const [choosing, setChoosing] = useState(true);
  const [moved, setMoved] = useState(false);
  // What the last tap asks of the page once it is drawn. Never set by a reload.
  const [tapped, setTapped] = useState<"chance" | "change" | null>(null);

  // After mount, so that the first render is the server's, and before paint, so that no one sees the chips go.
  useBeforePaint(() => {
    const saved = loadInlineCall(kind, id, subject);
    setCall(saved);
    setChoosing(saved === null);
  }, [kind, id, subject]);

  const showing = open && percent !== null;

  // Latched: a number that moves away and back doesn't flip the words each time. Only a number the
  // reader could see counts, so not one that came while the card was away.
  useBeforePaint(() => {
    if (showing && call && call.printed !== printed) setMoved(true);
  }, [showing, call, printed]);

  useBeforePaint(() => {
    if (tapped === "chance") {
      card.current?.focus({ preventScroll: true });
      card.current?.scrollIntoView?.({ block: "nearest" });
    } else if (tapped === "change") {
      chips.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus({ preventScroll: true });
    }
  }, [tapped]);

  if (!showing) return null;

  const say = (said: number) => {
    const next: InlineCall = { kind, id, subject, said, percent, printed };
    saveInlineCall(next);
    setCall(next);
    setMoved(false);
    setChoosing(false);
    setTapped("chance");
  };
  const change = () => {
    setChoosing(true);
    setTapped("change");
  };

  const headingId = `inline-call-${kind}-${id}`;
  const answered = call !== null && !choosing;
  const lines = answered ? inlineCallLines(call, moved) : null;
  const wayIn = answered && showPlay ? inlineCallWayIn() : null;

  return (
    <section ref={card} tabIndex={-1} aria-labelledby={headingId} data-testid="inline-make-your-call" className={CARD}>
      <div className="flex items-start justify-between gap-3">
        <h2
          id={headingId}
          className={`min-w-0 break-words text-balance leading-snug ${
            answered ? "text-[13px] font-semibold text-text-secondary" : "text-[15px] font-bold text-text-primary"
          }`}
        >
          What chance would you give {subject} to win?
        </h2>
        {answered && (
          <button
            type="button"
            onClick={change}
            data-testid="inline-call-change"
            className={`-my-3 -mr-2 min-h-[44px] shrink-0 rounded-lg px-2 text-[13px] font-semibold text-text-primary underline ${FOCUS_RING}`}
          >
            Change
          </button>
        )}
      </div>

      {!answered && (
        <>
          <p className="mt-0.5 text-[13px] text-text-secondary">One tap. Then see how far you are from Bain Luck.</p>
          <div ref={chips} role="group" aria-labelledby={headingId} className="mt-3 grid grid-cols-5 gap-1.5 sm:gap-2">
            {INLINE_CALL_CHANCES.map((chance) => (
              <button
                key={chance}
                type="button"
                aria-pressed={call ? call.said === chance : undefined}
                onClick={() => say(chance)}
                data-testid={`inline-call-${chance}`}
                className={`min-h-[48px] rounded-xl border text-[15px] font-bold tabular-nums transition-colors motion-reduce:transition-none ${FOCUS_RING} ${
                  call?.said === chance
                    ? "border-text-primary bg-text-primary text-text-inverse"
                    : "border-surface-border bg-surface-elevated text-text-primary hover:border-accent-brand active:border-accent-brand"
                }`}
              >
                {chance}%
              </button>
            ))}
          </div>
        </>
      )}

      <div role="status">
        {lines && (
          <>
            {/* When they don't fit on one line, the break comes between the two sentences. */}
            <p className="mt-2 text-[17px] font-bold leading-snug tabular-nums text-text-primary" data-testid="inline-call-said">
              <span className="inline-block">{lines[0]}</span> <span className="inline-block">{lines[1]}</span>
            </p>
            <p className="mt-0.5 break-words text-[13px] tabular-nums text-text-secondary" data-testid="inline-call-gap">
              {lines[2]}
            </p>
          </>
        )}
      </div>

      {wayIn && (
        <>
          {/* No prefetch: nothing on this card asks the network for anything until the reader goes. */}
          <Link
            href={wayIn.href}
            prefetch={false}
            data-testid="inline-call-play"
            className={`mt-3 flex min-h-[48px] items-center justify-between rounded-xl bg-text-primary px-4 text-[15px] font-bold text-text-inverse transition-opacity hover:opacity-90 motion-reduce:transition-none ${FOCUS_RING}`}
          >
            <span>{wayIn.words}</span>
            <span aria-hidden="true">&rarr;</span>
          </Link>
          <p className="mt-1.5 text-center text-xs text-text-secondary">Free. No account.</p>
        </>
      )}
    </section>
  );
}
