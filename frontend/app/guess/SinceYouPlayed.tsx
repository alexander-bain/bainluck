"use client";

// What happened to the cards a returning player answered, and to the live calls they made
// (#15273). Both are read from this browser. Nothing is on the page until there is something
// certain to say, so it sits below whatever must not move.

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import usePacificDay from "@/hooks/usePacificGuessDay";
import { formatDayLabel } from "@/lib/guess/api";
import { callOutcome, callsToTell, endWith, fetchLiveCall, markCallTold, matchup, type LiveCall } from "@/lib/guess/liveCall";
import { BIG_MOVE_POINTS, fetchDayFollowUps, sinceYouPlayed, type SinceYouPlayed as Followed } from "@/lib/guess/livePulse";
import { dayBefore, lastDayAnswered } from "@/lib/guess/yesterday";

import { LivePulseRow } from "./LiveCallsPulseCard";
import { PANEL } from "./playStyles";
import { whenSeen } from "./whenSeen";

const MOST_CALLS = 3;

interface ToldCall {
  call: LiveCall;
  teams: string;
  outcome: string;
  /** Its game is over, so this is the last that there is to tell. */
  over: boolean;
}

interface Told {
  followed: Followed | null;
  /** When those cards were answered, in words. */
  when: string;
  called: ToldCall[];
}

/** The newest calls that anybody can say something about. A failed read is never a result. */
async function readCalls(today: string, signal: AbortSignal): Promise<ToldCall[]> {
  const told = await Promise.all(
    callsToTell(today).map(async (call) => {
      const state = await fetchLiveCall(call.event_id, { signal });
      const outcome = callOutcome(call, state);
      const over = state?.status === "settled";
      return outcome && (call.day < today || over) ? { call, teams: matchup(call, state), outcome, over } : null;
    }),
  );
  return told.filter((one): one is ToldCall => one !== null).slice(0, MOST_CALLS);
}

function CalledRow({ call, teams, outcome, over }: ToldCall) {
  const words = useRef<HTMLSpanElement>(null);
  const { event_id: game } = call;
  useEffect(() => (over && words.current ? whenSeen(words.current, () => markCallTold(game)) : undefined), [over, game]);
  // No prefetch: asking for the page before a tap would tell the site which game was called.
  return (
    <Link
      href={`/events/${game}`}
      prefetch={false}
      className="flex min-h-[44px] flex-col justify-center gap-0.5 rounded-2xl bg-surface-elevated px-3 py-2.5 transition-opacity active:opacity-75 motion-reduce:transition-none"
      data-testid="since-you-played-call"
    >
      <span ref={words} className="text-sm font-black leading-snug text-text-primary">
        You called {endWith(call.name)} {outcome}
      </span>
      <span className="text-xs leading-snug text-text-secondary-strong">
        {endWith(teams)} {call.percent_display} when you called it.
      </span>
    </Link>
  );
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
      last && !callOnly ? fetchDayFollowUps(last.day, { signal, asOf: last.asOf }) : null,
      readCalls(today, signal),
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

  if (!told || (!told.followed && told.called.length === 0)) return null;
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
              Since you played: <span className="inline-block">{counts.join(" · ")}</span>
            </>
          ) : (
            `Your live call${called.length > 1 ? "s" : ""}`
          )}
        </h2>
        {followed && (
          <p className="text-xs leading-relaxed text-text-secondary-strong" data-testid="since-you-played-note">
            From the cards you answered {when}.{followed.movedBig > 0 && ` Big means ${BIG_MOVE_POINTS} points or more.`}
          </p>
        )}
      </div>
      {called.map((one) => (
        <CalledRow key={one.call.event_id} {...one} />
      ))}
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
