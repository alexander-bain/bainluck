"use client";

// What happened to the cards a returning player answered, and to the one live call they made
// (#15273). Both are read from this browser. Nothing is on the page until there is something
// certain to say, so it sits below whatever must not move.

import Link from "next/link";
import { useEffect, useState } from "react";

import usePacificDay from "@/hooks/usePacificGuessDay";
import { formatDayLabel } from "@/lib/guess/api";
import { callOutcome, callsToTell, endWith, fetchLiveCall, matchup, type LiveCall } from "@/lib/guess/liveCall";
import { BIG_MOVE_POINTS, fetchDayFollowUps, sinceYouPlayed, type SinceYouPlayed as Followed } from "@/lib/guess/livePulse";
import { dayBefore, lastDayAnswered } from "@/lib/guess/yesterday";

import { LivePulseRow } from "./LiveCallsPulseCard";
import { PANEL } from "./playStyles";

interface ToldCall {
  call: LiveCall;
  outcome: string;
}

interface Told {
  followed: Followed | null;
  /** When those cards were answered, in words. */
  when: string;
  called: ToldCall | null;
}

/** The newest call that anybody can say something about. A failed read is never a result. */
async function readCall(today: string, lastPlayed: string | null, signal: AbortSignal): Promise<ToldCall | null> {
  for (const call of callsToTell(today, lastPlayed)) {
    const state = await fetchLiveCall(call.event_id, { signal });
    const outcome = callOutcome(call, state);
    if (outcome && (call.day < today || state?.status === "settled")) return { call, outcome };
  }
  return null;
}

/**
 * `callOnly` leaves out the cards, for a player whose account already lists them on the same page
 * (`YourCallsRecapStrip`).
 */
export default function SinceYouPlayed({ callOnly = false }: { callOnly?: boolean }) {
  const today = usePacificDay();
  const [told, setTold] = useState<Told | null>(null);

  useEffect(() => {
    if (!today) return;
    const controller = new AbortController();
    const { signal } = controller;
    const last = lastDayAnswered(today);
    void Promise.all([
      last && !callOnly ? fetchDayFollowUps(last.day, { signal }) : null,
      readCall(today, last?.day ?? null, signal),
    ]).then(([cards, called]) => {
      if (signal.aborted) return;
      setTold({
        followed: last && cards ? sinceYouPlayed(cards, last.cardNumbers) : null,
        when: !last || last.day === dayBefore(today) ? "yesterday" : `on ${formatDayLabel(last.day)}`,
        called,
      });
    });
    return () => controller.abort();
  }, [today, callOnly]);

  if (!told || (!told.followed && !told.called)) return null;
  const { followed, when, called } = told;
  const counts = followed
    ? [
        followed.settled > 0 ? `${followed.settled} settled` : null,
        followed.movedBig > 0 ? `${followed.movedBig} moved big` : null,
      ].filter(Boolean)
    : [];

  return (
    <section className={`${PANEL} min-w-0 space-y-3 text-left`} aria-labelledby="since-you-played" data-testid="since-you-played">
      <div className="space-y-1">
        <h2 id="since-you-played" className="text-base font-black leading-tight text-text-primary">
          {followed ? (
            <>
              Since you played: <span className="whitespace-nowrap">{counts.join(" · ")}</span>
            </>
          ) : (
            "Your live call"
          )}
        </h2>
        {followed && (
          <p className="text-xs leading-relaxed text-text-secondary-strong" data-testid="since-you-played-note">
            From the cards you answered {when}.{followed.movedBig > 0 && ` Big means ${BIG_MOVE_POINTS} points or more.`}
          </p>
        )}
      </div>
      {called && (
        <Link
          href={`/events/${called.call.event_id}`}
          className="flex min-h-[44px] flex-col justify-center gap-0.5 rounded-2xl bg-surface-elevated px-3 py-2.5 transition-opacity active:opacity-75 motion-reduce:transition-none"
          data-testid="since-you-played-call"
        >
          <span className="text-sm font-black leading-snug text-text-primary">
            You called {endWith(called.call.name)} {called.outcome}
          </span>
          <span className="text-xs leading-snug text-text-secondary-strong">
            {endWith(matchup(called.call))} {called.call.percent_display} when you called it.
          </span>
        </Link>
      )}
      {followed && (
        <ul className="divide-y divide-surface-border" data-testid="since-you-played-cards">
          {followed.rows.map((card) => (
            <LivePulseRow key={card.card_id} item={card} />
          ))}
        </ul>
      )}
    </section>
  );
}
