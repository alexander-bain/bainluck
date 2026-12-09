"use client";

// /guess/showdown — SHOWDOWN, THE TEN-SLIDER VERSION (#14919). An unlisted prototype.
//
// One phone, read aloud, no clock. Ten sliders; every miss goes into a player's
// average; the lowest average wins. After every card it shows what the owner
// ruled the group game keeps: everyone's score, Pure Luck, and each seat's
// chance to win. It is played side by side with today's game (/guess) before
// one of the two is chosen.
//
// The cards are the Rodeo's: the served ones when the server hands them out
// (the Daily's hand-written slider cards, with numbers read at that moment;
// #14961), and the page's own starter bank when it does not. The names and the
// guesses never leave the device; a game started and a game finished are
// counted (how many players, whether Pure Luck won) and the page says so.

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { trackGuessShowdownFinish, trackGuessShowdownStart } from "@/lib/guess/analytics";
import { isServedRodeoCardId } from "@/lib/guess/api";
import { oneDecimal, type RodeoCard } from "@/lib/guess/rodeo";
import { useRodeoDeck } from "@/lib/guess/rodeoServed";
import { loadRodeo, loadShowdownSeen, saveShowdownSeen } from "@/lib/guess/rodeoStorage";
import { pacificTodayPackId } from "@/lib/guess/storage";
import {
  ACCOUNT_SAVE_RETRY_COPY,
  buildShowdownSyncPayload,
  flushPendingGuessSaves,
  loadPendingGuessSaves,
  newClientGameToken,
  saveOrQueueGuessGame,
} from "@/lib/guess/sync";
import {
  averageMiss,
  dealRound,
  drawPureLuckRound,
  MAX_NAME_LENGTH,
  MAX_PLAYERS,
  PURE_LUCK,
  PURE_LUCK_GUESS,
  type Seat,
  seatName,
  SHOWDOWN_CARDS,
  shownChance,
  standingsByAverage,
  unseenCount,
  winChancesPlainDraw,
  winners,
} from "@/lib/guess/showdown";

import CardRatingBar from "../CardRatingBar";
import { LineChart, type ChartSeries } from "../GameCharts";
import SignInGate from "../SignInGate";

const LINES = [
  "text-emerald-600",
  "text-violet-600",
  "text-amber-500",
  "text-sky-600",
  "text-rose-500",
  "text-teal-600",
  "text-fuchsia-600",
  "text-orange-500",
];
const HOUSE_LINE = "text-text-muted";

const PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 text-base font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95";
const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-4";

type Phase = "setup" | "guess" | "reveal" | "final";

/** The estimate wobbles a point or two between plays of the same game; a change smaller than this is not said. */
const MIN_CHANGE_SHOWN = 3;

function Board({
  title,
  seats,
  chances,
  before,
  said,
  cardsRemain,
}: {
  title: string;
  seats: Seat[];
  chances: number[];
  before: number[] | null;
  said: number[] | null;
  cardsRemain: boolean;
}) {
  const rows = standingsByAverage(seats);
  return (
    <div className={`${PANEL} space-y-2`} data-testid="showdown-board">
      <h2 className="text-sm font-black uppercase tracking-wide text-text-secondary">{title}</h2>
      <table className="w-full text-left text-base tabular-nums text-text-primary">
        <thead>
          <tr className="align-bottom text-xs font-black uppercase tracking-wide text-text-secondary">
            <th className="py-1 pr-1">Player</th>
            {said && <th className="py-1 pl-2 text-right">This card</th>}
            <th className="py-1 pl-2 text-right">Average miss</th>
            {cardsRemain && <th className="py-1 pl-2 text-right">Chance to win</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const change = before ? Math.round(chances[row.seat] - before[row.seat]) : 0;
            return (
              <tr key={row.seat} className="border-t border-surface-border align-top">
                <td className={`py-1.5 pr-1 font-black ${row.isLuck ? "text-text-secondary" : "text-text-primary"}`}>{row.name}</td>
                {said && (
                  <td className="py-1.5 pl-2 text-right">
                    {said[row.seat]}%
                    <br />
                    {/* Kept on one line: at phone width "off by 25" broke after "by". */}
                    <span className="whitespace-nowrap">off by {row.last}</span>
                  </td>
                )}
                <td className="py-1.5 pl-2 text-right">{row.average === null ? "none" : oneDecimal(row.average)}</td>
                {cardsRemain && (
                  <td className="py-1.5 pl-2 text-right">
                    {shownChance(chances[row.seat], true)}%
                    {before && Math.abs(change) >= MIN_CHANGE_SHOWN && (
                      <span className={`ml-1 block text-sm font-black ${change > 0 ? "text-text-primary" : "text-accent-danger"}`}>
                        {change > 0 ? "up" : "down"} {Math.abs(change)}
                      </span>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The game itself, on one deck for the whole visit. */
function ShowdownGame({ bank, readLabel, served }: { bank: RodeoCard[]; readLabel: string; served: boolean }) {
  const auth = useOptionalAuthContext();
  const authUserKey = auth?.user?.uid ?? null;
  // Each card's answer in this deck, used to simulate remaining cards in winChances.
  const answers = useMemo(() => bank.map((c) => c.answer), [bank]);
  const bankIds = useMemo(() => bank.map((c) => c.id), [bank]);
  const ratingDay = useMemo(() => pacificTodayPackId(), []);

  const [phase, setPhase] = useState<Phase>("setup");
  const [typed, setTyped] = useState<string[]>(["", ""]);
  const [seats, setSeats] = useState<Seat[]>([]);
  const [cards, setCards] = useState<RodeoCard[]>([]);
  const [index, setIndex] = useState(0);
  const [guesses, setGuesses] = useState<number[]>([]);
  const [luckGuesses, setLuckGuesses] = useState<number[]>([]);
  const [history, setHistory] = useState<number[][]>([]);
  const [accountSyncPending, setAccountSyncPending] = useState(false);
  const roundIdRef = useRef<string>(newClientGameToken("s"));
  const primaryGuessesRef = useRef<number[]>([]);

  const flushShowdownPending = useCallback(async () => {
    if (!auth?.isAuthenticated || auth.isLoading || !authUserKey) return;
    if (loadPendingGuessSaves(authUserKey).filter((item) => item.game_kind === "showdown").length === 0) {
      setAccountSyncPending(false);
      return;
    }
    const res = await flushPendingGuessSaves(authUserKey, {
      gameKind: "showdown",
      getToken: auth.getToken,
    });
    setAccountSyncPending(res.remaining.length > 0);
  }, [auth, authUserKey]);

  useEffect(() => {
    if (!auth?.isAuthenticated || auth.isLoading || !authUserKey) {
      setAccountSyncPending(false);
      return;
    }
    setAccountSyncPending(
      loadPendingGuessSaves(authUserKey).some((item) => item.game_kind === "showdown"),
    );
    void flushShowdownPending();
    if (typeof window === "undefined") return;
    const onOnline = () => {
      void flushShowdownPending();
    };
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("online", onOnline);
    };
  }, [auth?.isAuthenticated, auth?.isLoading, authUserKey, flushShowdownPending]);
  // Every card this device has been dealt, in Showdown or in the Rodeo, so a
  // round deals the ones it has not seen first (#14964). What the device
  // remembers arrives after the first paint, as on the Rodeo's page, and well
  // before anyone can tap "Deal".
  const [seen, setSeen] = useState<string[]>([]);
  useEffect(() => {
    const remembered = [...loadShowdownSeen(), ...loadRodeo().plays.map((p) => p.cardId)];
    if (remembered.length > 0) setSeen((now) => [...remembered, ...now]);
  }, []);

  const players = seats.filter((s) => !s.isLuck).length;
  const card = cards[index];
  const luckGuess = luckGuesses[index] ?? PURE_LUCK_GUESS;

  const start = useCallback(() => {
    const names = typed.map((t, i) => seatName(t, i));
    const fresh: Seat[] = [...names.map((name) => ({ name, misses: [], isLuck: false })), { name: PURE_LUCK, misses: [], isLuck: true }];
    const dealt = dealRound(bankIds, seen).map((i) => bank[i]);
    const drawnLuck = drawPureLuckRound(SHOWDOWN_CARDS);
    setSeats(fresh);
    setCards(dealt);
    setLuckGuesses(drawnLuck);
    const nextSeen = [...seen, ...dealt.map((c) => c.id)];
    setSeen(nextSeen);
    saveShowdownSeen(nextSeen);
    setIndex(0);
    setGuesses(names.map(() => PURE_LUCK_GUESS));
    primaryGuessesRef.current = [];
    roundIdRef.current = newClientGameToken("s");
    setHistory([winChancesPlainDraw(fresh, SHOWDOWN_CARDS, answers)]);
    setPhase("guess");
    trackGuessShowdownStart({ player_count: typed.length });
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [answers, bank, bankIds, seen, typed]);

  const show = useCallback(() => {
    const firstPlayerGuess = guesses[0] ?? PURE_LUCK_GUESS;
    primaryGuessesRef.current = [...primaryGuessesRef.current.slice(0, index), firstPlayerGuess];
    const next = seats.map((seat, i) => ({
      ...seat,
      misses: [...seat.misses, Math.abs((seat.isLuck ? luckGuess : guesses[i]) - card.answer)],
    }));
    setSeats(next);
    setHistory((h) => [...h, winChancesPlainDraw(next, SHOWDOWN_CARDS - (index + 1), answers)]);
    setPhase("reveal");
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [answers, card, guesses, index, luckGuess, seats]);

  const advance = useCallback(() => {
    if (index + 1 < SHOWDOWN_CARDS) {
      setIndex(index + 1);
      setGuesses(guesses.map(() => PURE_LUCK_GUESS));
      setPhase("guess");
    } else {
      const luckSeat = seats.find((s) => s.isLuck);
      const luckAvg = luckSeat ? averageMiss(luckSeat.misses) : null;
      const bestAvg = Math.min(...seats.map((s) => averageMiss(s.misses) ?? Infinity));
      const pureLuckWon = luckAvg !== null && Math.abs(luckAvg - bestAvg) < 1e-9;
      trackGuessShowdownFinish({ player_count: players, pure_luck_won: pureLuckWon });
      if (auth?.isAuthenticated && !auth.isLoading && authUserKey) {
        void saveOrQueueGuessGame(
          authUserKey,
          buildShowdownSyncPayload(
            cards,
            primaryGuessesRef.current,
            seats,
            roundIdRef.current,
            { dayPt: pacificTodayPackId(), source: "live" },
          ),
          { getToken: auth.getToken },
        ).then((res) => {
          setAccountSyncPending(!res.saved);
        });
      }
      setPhase("final");
    }
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [auth, authUserKey, cards, guesses, index, players, seats]);

  const chances = history[history.length - 1] ?? [];
  const before = history.length > 1 ? history[history.length - 2] : null;
  const said = useMemo(() => seats.map((seat, i) => (seat.isLuck ? luckGuess : guesses[i])), [guesses, luckGuess, seats]);
  const won = phase === "final" ? winners(seats) : [];
  const wonAverage = phase === "final" ? standingsByAverage(seats)[0]?.average ?? null : null;
  const chanceSeries = useMemo<ChartSeries[]>(() => {
    if (phase !== "final" || seats.length === 0) return [];
    const perCard = history.slice(1);
    if (perCard.length === 0) return [];
    const ordered = standingsByAverage(seats);
    return ordered.map((row) => {
      const seat = seats[row.seat];
      return {
        name: seat.name,
        values: perCard.map((snap) => snap[row.seat] ?? 0),
        color: seat.isLuck ? HOUSE_LINE : LINES[row.seat % LINES.length],
        dashed: seat.isLuck,
      };
    });
  }, [history, phase, seats]);

  return (
    <>
        {phase === "setup" && (
          <div className={`${PANEL} space-y-3`} data-testid="showdown-setup">
            <ul className="list-disc space-y-1 pl-5 text-base text-text-primary">
              <li>Every miss goes into your average. The lowest average wins, as in golf.</li>
              <li>{PURE_LUCK} plays too, with a random guess on each card.</li>
              <li>Take your time. Talk it out.</li>
            </ul>
            <p className="text-base font-bold text-text-primary">Who is playing?</p>
            <div className="space-y-2">
              {typed.map((value, i) => (
                <input
                  key={i}
                  id={`showdown-name-${i}`}
                  type="text"
                  value={value}
                  maxLength={MAX_NAME_LENGTH}
                  autoComplete="off"
                  placeholder={`Player ${i + 1}`}
                  aria-label={`Player ${i + 1} name`}
                  onChange={(e) => setTyped(typed.map((t, k) => (k === i ? e.target.value : t)))}
                  className="min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-base font-semibold text-text-primary"
                />
              ))}
            </div>
            <div className="flex flex-wrap gap-2">
              {typed.length < MAX_PLAYERS && (
                <button type="button" className={QUIET} onClick={() => setTyped([...typed, ""])} data-testid="showdown-add">
                  Add a player
                </button>
              )}
              {typed.length > 1 && (
                <button type="button" className={QUIET} onClick={() => setTyped(typed.slice(0, -1))} data-testid="showdown-remove">
                  Remove the last player
                </button>
              )}
            </div>
            <button type="button" className={PRIMARY} onClick={start} data-testid="showdown-start">
              Deal ten cards
            </button>
            {auth?.isAuthenticated && accountSyncPending && (
              <button
                type="button"
                onClick={() => void flushShowdownPending()}
                data-testid="showdown-account-sync-retry"
                className="min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
              >
                {ACCOUNT_SAVE_RETRY_COPY}
              </button>
            )}
          </div>
        )}

        {(phase === "guess" || phase === "reveal") && card && (
          <>
            <p className="text-center text-base font-black text-text-primary" data-testid="showdown-count">
              Card {index + 1} of {SHOWDOWN_CARDS}
            </p>
            <div className={`${PANEL} space-y-3`} data-testid="showdown-card">
              <span className="inline-block rounded-full border-2 border-surface-border bg-surface-elevated px-3 py-0.5 text-sm font-bold text-text-primary">
                {card.topic}
              </span>
              <h2 className="text-2xl font-black leading-tight text-text-primary">{card.prompt}</h2>
              <p className="text-base text-text-secondary">{card.sub}</p>

              {phase === "guess" ? (
                <>
                  <p className="text-base font-bold text-text-primary">What chance does the world give this? Set a slider for each player.</p>
                  {seats.map((seat, i) =>
                    seat.isLuck ? (
                      <div key={seat.name} className="flex items-center justify-between border-t border-surface-border pt-2">
                        <span className="text-base font-black text-text-secondary">{seat.name}</span>
                        <span className="text-2xl font-black tabular-nums text-text-primary" data-testid="showdown-luck-guess">
                          {luckGuess}%
                        </span>
                      </div>
                    ) : (
                      <div key={i} className="border-t border-surface-border pt-2">
                        <div className="flex items-center justify-between">
                          <span className="min-w-0 break-words text-base font-black text-text-primary">{seat.name}</span>
                          <span className="text-2xl font-black tabular-nums text-text-primary" data-testid={`showdown-guess-${i}`}>
                            {guesses[i]}%
                          </span>
                        </div>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              setGuesses((prev) =>
                                prev.map((g, k) => (k === i ? Math.max(1, Math.min(99, g - 1)) : g)),
                              )
                            }
                            aria-label={`Down 1 for ${seat.name}`}
                            data-testid={`showdown-step-down-${i}`}
                            className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                          >
                            −1
                          </button>
                          <input
                            id={`showdown-slider-${i}`}
                            type="range"
                            min={1}
                            max={99}
                            step={1}
                            value={guesses[i]}
                            onChange={(e) => setGuesses(guesses.map((g, k) => (k === i ? Number(e.target.value) : g)))}
                            aria-label={`${seat.name}, guess in percent`}
                            className="h-10 min-w-0 flex-1 touch-none accent-accent-brand"
                          />
                          <button
                            type="button"
                            onClick={() =>
                              setGuesses((prev) =>
                                prev.map((g, k) => (k === i ? Math.max(1, Math.min(99, g + 1)) : g)),
                              )
                            }
                            aria-label={`Up 1 for ${seat.name}`}
                            data-testid={`showdown-step-up-${i}`}
                            className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                          >
                            +1
                          </button>
                        </div>
                      </div>
                    ),
                  )}
                  <button type="button" className={PRIMARY} onClick={show} data-testid="showdown-show">
                    Show the world&apos;s number
                  </button>
                </>
              ) : (
                <>
                  <div className="text-center text-6xl font-black tabular-nums text-text-primary" data-testid="showdown-answer">
                    {card.answer}%
                  </div>
                  <p className="text-center text-base font-bold text-text-primary">is what the world gives it</p>
                  <button type="button" className={PRIMARY} onClick={advance} data-testid="showdown-next">
                    {index + 1 < SHOWDOWN_CARDS ? "Next card" : "See who won"}
                  </button>
                  {isServedRodeoCardId(card.id) && <CardRatingBar day={ratingDay} cardId={card.id} />}
                </>
              )}
            </div>
            {(phase === "reveal" || index > 0) && (
              <Board
                title={phase === "reveal" ? `After card ${index + 1}` : `Standings after ${index === 1 ? "1 card" : `${index} cards`}`}
                seats={seats}
                chances={chances}
                before={before}
                said={phase === "reveal" ? said : null}
                cardsRemain={phase === "guess" || index + 1 < SHOWDOWN_CARDS}
              />
            )}
            <p className="text-center text-base text-text-secondary">Playing: {players === 1 ? "1 player" : `${players} players`} and {PURE_LUCK}.</p>
          </>
        )}

        {phase === "final" && (
          <>
            <div className={`${PANEL} space-y-3`} data-testid="showdown-final">
              <h2 className="text-2xl font-black leading-tight text-text-primary">
                {won.join(" and ")} {won.length > 1 ? "tie" : "wins"}
                {wonAverage !== null ? ` with an average miss of ${oneDecimal(wonAverage)}` : ""}
              </h2>
              <p className="text-base text-text-primary">The lowest average wins.</p>
              {auth?.isAuthenticated && accountSyncPending && (
                <button
                  type="button"
                  onClick={() => void flushShowdownPending()}
                  data-testid="showdown-account-sync-retry"
                  className="min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
                >
                  {ACCOUNT_SAVE_RETRY_COPY}
                </button>
              )}
              <button type="button" className={PRIMARY} onClick={start} data-testid="showdown-again">
                {unseenCount(bankIds, seen) >= SHOWDOWN_CARDS ? "Same players, ten new cards" : "Same players, ten more cards"}
              </button>
              <button type="button" className={`${QUIET} w-full`} onClick={() => setPhase("setup")} data-testid="showdown-change">
                Change players
              </button>
            </div>
            <Board title="Final standings" seats={seats} chances={chances} before={null} said={null} cardsRemain={false} />
            {chanceSeries.length > 0 && (
              <div data-testid="showdown-end-chart">
                <LineChart
                  title="Chance of winning, card by card"
                  note="Our estimate after each card, from the cards played so far."
                  series={chanceSeries}
                  yMax={100}
                  yLabel={(v) => `${Math.round(v)}%`}
                  roundAt={0}
                  xTicks={
                    chanceSeries[0].values.length >= 10
                      ? [0, 4, chanceSeries[0].values.length - 1]
                      : undefined
                  }
                  xLabel={(i) => `card ${i + 1}`}
                />
              </div>
            )}
          </>
        )}

        <p className="text-sm text-text-secondary" data-testid="showdown-footnote">
          {served
            ? `The numbers on these cards were read at ${readLabel}.`
            : `A prototype. The numbers on these cards were read at ${readLabel} and do not update.`}
        </p>
    </>
  );
}

/** Nothing is dealt until the page knows which cards it deals: the served ones, or its own. */
function ShowdownTable() {
  const deck = useRodeoDeck();
  if (!deck.ready) {
    return (
      <p className={`${PANEL} text-center text-base font-bold text-text-primary`} data-testid="guess-deck-opening" role="status">
        Opening.
      </p>
    );
  }
  return <ShowdownGame bank={deck.cards} readLabel={deck.readLabel} served={deck.served} />;
}

export default function ShowdownPage() {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun Showdown" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  return (
    <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-8">
      <div className="mx-auto max-w-md space-y-4">
        <div className="pt-4 text-center">
          <h1 className="text-3xl font-black text-text-primary">Oddly Fun Showdown</h1>
          <p className="mt-1 text-base text-text-secondary">Ten sliders. One phone, read aloud. No clock.</p>
          <p className="mt-1 text-base text-text-primary">Nothing to bet, nothing to buy. Just a fun quiz.</p>
        </div>

        <SignInGate game="showdown">
          <ShowdownTable />
        </SignInGate>
        <p className="text-center">
          <Link href="/guess/start" className="text-base font-bold text-text-primary underline">
            Back to Oddly Fun
          </Link>
        </p>
      </div>
    </div>
  );
}
