"use client";

// One real game to call before it is played (#15273). The call stays in this browser, and
// `SinceYouPlayed.tsx` says how it went when the player comes back.

import Link from "next/link";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import {
  calledSide,
  callOutcome,
  changeable,
  endWith,
  fetchLiveCall,
  fetchTonightGames,
  liveCallOn,
  makeLiveCall,
  markCallTold,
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
import { whenSeen } from "./whenSeen";

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

// Clear of the site header, and of the tab bar and the privacy notice, when a tap brings it into view.
const CARD =
  `${PANEL} min-w-0 scroll-mt-20 scroll-mb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+8px)] ` +
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-brand/40";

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
  const panel = useRef<HTMLElement>(null);
  const detail = useRef<HTMLParagraphElement>(null);
  /** Where the focus goes after a tap, because the button that was tapped goes away. */
  const focusNext = useRef<"panel" | "chosen" | null>(null);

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

  // A result that was on the screen here is no news tomorrow.
  const over = call && state?.status === "settled" && calledSide(call, state) ? call.event_id : undefined;
  useEffect(() => (over && detail.current ? whenSeen(detail.current, () => markCallTold(over)) : undefined), [over]);

  useBeforePaint(() => {
    const box = panel.current;
    const next = focusNext.current;
    // The team they called comes up only once the games have loaded.
    if (!box || !next || (next === "chosen" && !offering)) return;
    focusNext.current = null;
    // They may have moved on to something else while the games loaded.
    const at = document.activeElement;
    if (at && at !== document.body && !box.contains(at)) return;
    const chosen = next === "chosen" ? box.querySelector<HTMLElement>('[aria-pressed="true"]') : null;
    (chosen ?? box).focus({ preventScroll: true });
    if (next === "panel") box.scrollIntoView?.({ block: "nearest" });
  });

  const made = offering ? null : call;
  if (!offering && !made) return null;

  const words = offerWords(offered, now);
  const choose = (game: TonightGame, side: CallSide) => {
    const at = Date.now();
    const kept = makeLiveCall(game, side, day, at);
    focusNext.current = "panel";
    setNow(at);
    if (kept) setCall(kept);
    if (kept || (call && !changeable(call, at))) {
      setChanging(false);
      setGames(null);
    }
  };
  const waiting = made !== null && changeable(made, now);
  const outcome = made && (waiting ? `Starts ${startWords(made.starts_at, now)}.` : callOutcome(made, state, now, true));

  return (
    <section
      ref={panel}
      tabIndex={-1}
      className={CARD}
      aria-labelledby={offering ? "live-call-tonight" : undefined}
      aria-label={offering ? undefined : "Your live call"}
      data-testid="live-call-tonight"
      data-state={offering ? "offer" : "called"}
    >
      {offering && (
        <>
          <h2 id="live-call-tonight" className="text-base font-black leading-tight text-text-primary">
            {words.heading}
          </h2>
          <p className="mt-1 text-sm text-text-secondary">{words.line}</p>
        </>
      )}

      {/* On the page before there is anything in it, or a screen reader would not say what comes. */}
      <div role="status">
        {made && (
          <>
            <p className="text-base font-black leading-tight text-text-primary" data-testid="live-call-made">
              Your call: {made.name}, {made.percent_display}.
            </p>
            <p ref={detail} className="mt-1 text-sm text-text-secondary" data-testid="live-call-detail">
              {endWith(matchup(made, state))} {outcome}
            </p>
            {changing && games !== null && <p className="mt-1 text-sm text-text-secondary">No other games to show right now.</p>}
          </>
        )}
      </div>

      {offering && call && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-2" data-testid="live-call-now">
          <p className="min-w-0 flex-1 basis-36 text-balance break-words text-sm font-bold text-text-primary">
            Your call now: {call.name}, {call.percent_display}.
          </p>
          <button
            type="button"
            className={`${QUIET} shrink-0`}
            onClick={() => {
              focusNext.current = "panel";
              setChanging(false);
              setGames(null);
            }}
            data-testid="live-call-keep"
          >
            Keep it
          </button>
        </div>
      )}
      {offering && (
        <ul className="mt-3 space-y-3">
          {offered.map((game) => {
            const starts = `Starts ${startWords(game.starts_at, now)}`;
            return (
              <li key={game.event_id} data-testid={`live-call-game-${game.event_id}`}>
                <p className="text-xs font-bold text-text-secondary">{game.sport_name ? `${game.sport_name} · ${starts}` : starts}</p>
                {/* One column where two would break a name inside a word: large text, or the narrowest phones. */}
                <div
                  className="mt-1 grid grid-cols-[repeat(auto-fit,minmax(min(100%,8.5rem),1fr))] gap-2"
                  role="group"
                  aria-label={`${game.away.name} vs ${game.home.name}`}
                >
                  {SIDES.map((side) => {
                    const picked = call?.event_id === game.event_id && calledSide(call, game) === side;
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
      )}

      {/* It comes up where a team was just tapped, so a double tap must not press it. */}
      {made && (
        <FirstMomentShield className="mt-2 flex flex-wrap gap-2">
          {/* No prefetch: asking for the page before a tap would tell the site which game was called. */}
          <Link href={`/events/${made.event_id}`} prefetch={false} className={`${QUIET} inline-flex items-center`} data-testid="live-call-open">
            See the game
          </Link>
          {waiting && (
            <button
              type="button"
              className={QUIET}
              onClick={() => {
                const can = changeable(made);
                focusNext.current = can ? "chosen" : "panel";
                setNow(Date.now());
                setChanging(can);
              }}
              data-testid="live-call-change"
            >
              Change
            </button>
          )}
        </FirstMomentShield>
      )}
    </section>
  );
}
