"use client";

// One real game to call before it is played (#15273). The call stays in this browser, and
// `SinceYouPlayed.tsx` says how it went when the player comes back.

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  callOutcome,
  changeable,
  endWith,
  fetchLiveCall,
  fetchTonightGames,
  liveCallOn,
  makeLiveCall,
  matchup,
  offerWords,
  pickForPlayer,
  startWords,
  type CallSide,
  type LiveCall,
  type LiveCallState,
  type TonightGame,
} from "@/lib/guess/liveCall";
import type { GamePack } from "@/lib/guess/types";

import { FirstMomentShield } from "./FirstMomentShield";
import { PANEL, QUIET } from "./playStyles";

/** The visitors first, as the site names a game. */
const SIDES: readonly CallSide[] = ["away", "home"];

/**
 * `onShown` is told whether there is anything here, once that is known, so that the page can leave
 * out what would say the same. With no game to offer and no call made, there is nothing here.
 */
export default function LiveCallTonight({
  pack,
  guesses,
  onShown,
}: {
  pack: GamePack;
  guesses: readonly (number | null)[];
  onShown?: (shown: boolean) => void;
}) {
  const day = pack.id;
  const [call, setCall] = useState<LiveCall | null>(null);
  const [state, setState] = useState<LiveCallState | null>(null);
  const [changing, setChanging] = useState(false);
  const [games, setGames] = useState<TonightGame[] | null>(null);
  /** When the page last looked at the clock: a game that has started since can't be called. */
  const [now, setNow] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const kept = liveCallOn(day);
    setCall(kept);
    setNow(Date.now());
    if (!kept || changing) {
      void fetchTonightGames({ signal }).then((found) => {
        if (signal.aborted) return;
        setNow(Date.now());
        setGames(found ?? []);
      });
    } else if (!changeable(kept)) {
      void fetchLiveCall(kept.event_id, { signal }).then((found) => {
        if (!signal.aborted) setState(found);
      });
    }
    return () => controller.abort();
  }, [day, changing]);

  const offered = games ? pickForPlayer(games.filter((game) => changeable(game, now)), pack, guesses, call?.event_id) : [];
  const offering = offered.length > 0 && (!call || changing);
  const shown = call !== null || offering;
  const known = call !== null || games !== null;
  useEffect(() => {
    if (known) onShown?.(shown);
  }, [known, shown, onShown]);

  if (offering) {
    const words = offerWords(offered, now);
    const choose = (game: TonightGame, side: CallSide) => {
      const at = Date.now();
      const made = makeLiveCall(game, side, day, at);
      setNow(at);
      if (made) setCall(made);
      if (made || (call && !changeable(call, at))) {
        setChanging(false);
        setGames(null);
      }
    };
    return (
      <section className={`${PANEL} min-w-0`} aria-labelledby="live-call-tonight" data-testid="live-call-tonight" data-state="offer">
        <h2 id="live-call-tonight" className="text-base font-black leading-tight text-text-primary">
          {words.heading}
        </h2>
        <p className="mt-1 text-sm text-text-secondary">{words.line}</p>
        {call && (
          <div className="mt-2 flex items-center justify-between gap-3" data-testid="live-call-now">
            <p className="min-w-0 text-balance break-words text-sm font-bold text-text-primary">
              Your call now: {call.name}, {call.percent_display}.
            </p>
            <button
              type="button"
              className={`${QUIET} shrink-0`}
              onClick={() => {
                setChanging(false);
                setGames(null);
              }}
              data-testid="live-call-keep"
            >
              Keep it
            </button>
          </div>
        )}
        <ul className="mt-3 space-y-3">
          {offered.map((game) => {
            const starts = `Starts ${startWords(game.starts_at, now)}`;
            return (
              <li key={game.event_id} data-testid={`live-call-game-${game.event_id}`}>
                <p className="text-xs font-bold text-text-secondary">{game.sport_name ? `${game.sport_name} · ${starts}` : starts}</p>
                <div className="mt-1 grid grid-cols-2 gap-2" role="group" aria-label={`${game.away.name} vs ${game.home.name}`}>
                  {SIDES.map((side) => {
                    const picked = call?.event_id === game.event_id && call.side === side;
                    return (
                      <button
                        key={side}
                        type="button"
                        aria-pressed={picked}
                        onClick={() => choose(game, side)}
                        className={`flex min-h-[52px] min-w-0 flex-col items-center justify-center rounded-2xl border-2 px-2 py-1.5 text-center active:scale-95 motion-reduce:transform-none ${
                          picked ? "border-text-primary bg-surface-elevated" : "border-surface-border bg-surface-card"
                        }`}
                        data-testid={`live-call-${game.event_id}-${side}`}
                      >
                        <span className="w-full break-words text-sm font-black leading-tight text-text-primary">{game[side].name}</span>
                        <span className="text-sm font-bold tabular-nums text-text-secondary-strong">{game[side].display}</span>
                      </button>
                    );
                  })}
                </div>
              </li>
            );
          })}
        </ul>
      </section>
    );
  }

  if (!call) return null;
  const waiting = changeable(call, now);
  const outcome = waiting ? `Starts ${startWords(call.starts_at, now)}.` : callOutcome(call, state, now, true);
  return (
    <section className={`${PANEL} min-w-0`} aria-label="Your live call" data-testid="live-call-tonight" data-state="called">
      <div role="status">
        <p className="text-base font-black leading-tight text-text-primary" data-testid="live-call-made">
          Your call: {call.name}, {call.percent_display}.
        </p>
        <p className="mt-1 text-sm text-text-secondary" data-testid="live-call-detail">
          {endWith(matchup(call))} {outcome}
        </p>
        {changing && games !== null && <p className="mt-1 text-sm text-text-secondary">No other games to show right now.</p>}
      </div>
      {/* It comes up where a team was just tapped, so a double tap must not press it. */}
      <FirstMomentShield className="mt-2 flex flex-wrap gap-2">
        <Link href={`/events/${call.event_id}`} className={`${QUIET} inline-flex items-center`} data-testid="live-call-open">
          See the game
        </Link>
        {waiting && (
          <button
            type="button"
            className={QUIET}
            onClick={() => {
              setNow(Date.now());
              setChanging(changeable(call));
            }}
            data-testid="live-call-change"
          >
            Change
          </button>
        )}
      </FirstMomentShield>
    </section>
  );
}
