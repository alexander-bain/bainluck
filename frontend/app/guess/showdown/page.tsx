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
import type { RodeoCard } from "@/lib/guess/rodeo";
import { useRodeoDeck } from "@/lib/guess/rodeoServed";
import { loadRodeo, loadShowdownSeen, saveShowdownSeen } from "@/lib/guess/rodeoStorage";
import { loadShowdownRound, saveShowdownRound } from "@/lib/guess/showdownRound";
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
  bestHumanByCards,
  boardChances,
  cardsWonBySeat,
  dealRound,
  drawPureLuckRound,
  MAX_NAME_LENGTH,
  MAX_PLAYERS,
  placeChancesByCards,
  PURE_LUCK,
  PURE_LUCK_GUESS,
  type Seat,
  seatName,
  seededShowdownChanceRandom,
  SHOWDOWN_CARD_RULE_LINE,
  SHOWDOWN_CARDS,
  showdownRoundKey,
  standingsByCards,
  unseenCount,
  winnersByCards,
} from "@/lib/guess/showdown";

import CardRatingBar from "../CardRatingBar";
import { LineChart, type ChartSeries } from "../GameCharts";
import PureLuckFace from "../PureLuckFace";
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

function formatSignedChange(delta: number): string {
  if (delta > 0) return `+${delta}`;
  if (delta < 0) return `${delta}`;
  return "0";
}

function Board({
  title,
  seats,
  chances,
  secondChances,
  before,
  beforeSecond,
  said,
  cardsRemain,
}: {
  title: string;
  seats: Seat[];
  chances: number[];
  secondChances: number[];
  before: number[] | null;
  beforeSecond: number[] | null;
  said: number[] | null;
  cardsRemain: boolean;
}) {
  const rows = standingsByCards(seats);
  const showSecond = cardsRemain && seats.length >= 3;
  const hasPlayedCards = seats.some((seat) => seat.misses.length > 0);
  const percentages = cardsRemain ? boardChances(chances) : [];
  const beforePercentages = cardsRemain && before ? boardChances(before) : null;
  const secondPercentages = showSecond ? boardChances(secondChances) : [];
  const beforeSecondPercentages = showSecond && beforeSecond ? boardChances(beforeSecond) : null;
  return (
    <div className={`${PANEL} space-y-2`} data-testid="showdown-board">
      <h2 className="text-sm font-black uppercase tracking-wide text-text-secondary">{title}</h2>
      <table className="w-full text-left text-sm tabular-nums text-text-primary sm:text-base">
        <thead>
          <tr className="align-bottom text-[11px] font-black uppercase tracking-wide text-text-secondary sm:text-xs">
            <th className="py-1 pr-1">Player</th>
            {said && <th className="py-1 pl-1.5 text-right">Card</th>}
            <th className="py-1 pl-1.5 text-right">Cards</th>
            {cardsRemain && (
              <th className="py-1 pl-1.5 text-right">
                {showSecond ? (
                  <>
                    Chance
                    <br />
                    1st
                  </>
                ) : (
                  <>
                    Chance
                    <br />
                    to win
                  </>
                )}
              </th>
            )}
            {showSecond && (
              <th className="py-1 pl-1.5 text-right" data-testid="showdown-second-header">
                Chance
                <br />
                2nd
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const change = beforePercentages ? percentages[row.seat] - beforePercentages[row.seat] : 0;
            const secondChange = beforeSecondPercentages
              ? (secondPercentages[row.seat] ?? 0) - (beforeSecondPercentages[row.seat] ?? 0)
              : 0;
            return (
              <tr key={row.seat} className="border-t border-surface-border align-top">
                <td
                  style={{ overflowWrap: "anywhere" }}
                  className={`py-1.5 pr-1 font-black ${row.isLuck ? "text-text-secondary" : "text-text-primary"}`}
                >
                  {row.name}
                </td>
                {said && (
                  <td className="py-1.5 pl-1.5 text-right">
                    {said[row.seat]}%
                    <br />
                    {/* Kept on one line: at phone width "off by 25" broke after "by". */}
                    <span className="whitespace-nowrap">off by {row.last}</span>
                  </td>
                )}
                <td className="py-1.5 pl-1.5 text-right font-bold">
                  {row.cardsWon}
                  {hasPlayedCards && (
                    <span className="block text-xs font-normal text-text-secondary">miss {row.totalMiss}</span>
                  )}
                </td>
                {cardsRemain && (
                  <td className="py-1.5 pl-1.5 text-right whitespace-nowrap">
                    {percentages[row.seat]}%
                    {beforePercentages && (
                      <>
                        {" "}
                        <span
                          className="text-xs font-normal text-text-primary"
                          data-testid={`showdown-chance-change-${row.seat}`}
                        >
                          {formatSignedChange(change)}
                        </span>
                      </>
                    )}
                  </td>
                )}
                {showSecond && (
                  <td className="py-1.5 pl-1.5 text-right whitespace-nowrap" data-testid={`showdown-second-${row.seat}`}>
                    {secondPercentages[row.seat] ?? 0}%
                    {beforeSecondPercentages && (
                      <>
                        {" "}
                        <span
                          className="text-xs font-normal text-text-primary"
                          data-testid={`showdown-second-change-${row.seat}`}
                        >
                          {formatSignedChange(secondChange)}
                        </span>
                      </>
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
  // Each card's answer in this deck, used to simulate remaining cards in placeChancesByCards.
  const freshAnswers = useMemo(() => bank.map((c) => c.answer), [bank]);
  const [saved] = useState(() => loadShowdownRound(authUserKey));
  const [answers, setAnswers] = useState(saved?.answers ?? freshAnswers);
  const [roundSource, setRoundSource] = useState(() => ({
    readLabel: saved?.readLabel ?? readLabel,
    served: saved?.served ?? served,
  }));
  const bankIds = useMemo(() => bank.map((c) => c.id), [bank]);
  const ratingDay = useMemo(() => pacificTodayPackId(), []);

  const [phase, setPhase] = useState<Phase>(saved?.phase ?? "setup");
  const [typed, setTyped] = useState<string[]>(saved?.names ?? ["", ""]);
  const [seats, setSeats] = useState<Seat[]>(saved?.seats ?? []);
  const [cards, setCards] = useState<RodeoCard[]>(saved?.cards ?? []);
  const [index, setIndex] = useState(saved?.index ?? 0);
  const [guesses, setGuesses] = useState<number[]>(saved?.guesses ?? []);
  const [luckGuesses, setLuckGuesses] = useState<number[]>(saved?.luckGuesses ?? []);
  const [history, setHistory] = useState<number[][]>(saved?.history ?? []);
  const [secondHistory, setSecondHistory] = useState<number[][]>(saved?.secondHistory ?? []);
  const [accountSyncPending, setAccountSyncPending] = useState(false);
  const roundIdRef = useRef<string>(saved?.roundId ?? newClientGameToken("s"));
  const primaryGuessesRef = useRef<number[]>(saved?.primaryGuesses ?? []);

  useEffect(() => {
    if (phase === "guess" || phase === "reveal") {
      saveShowdownRound(authUserKey, {
        phase,
        names: typed,
        seats,
        cards,
        index,
        guesses,
        luckGuesses,
        history,
        secondHistory,
        answers,
        primaryGuesses: primaryGuessesRef.current,
        roundId: roundIdRef.current,
        ...roundSource,
      });
    } else {
      saveShowdownRound(authUserKey, null);
    }
  }, [authUserKey, phase, typed, seats, cards, index, guesses, luckGuesses, history, secondHistory, answers, roundSource]);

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

  const rememberShownCard = useCallback(
    (id: string) => {
      const nextSeen = [...seen.filter((previous) => previous !== id), id];
      setSeen(nextSeen);
      saveShowdownSeen(nextSeen);
    },
    [seen],
  );

  const names = useMemo(() => typed.map((value, i) => seatName(value, i)), [typed]);
  const allNames = [...names, PURE_LUCK].map((name) => name.toLowerCase());
  const hasNameConflict = new Set(allNames).size !== allNames.length;

  const start = useCallback(() => {
    const fresh: Seat[] = [...names.map((name) => ({ name, misses: [], isLuck: false })), { name: PURE_LUCK, misses: [], isLuck: true }];
    const dealt = dealRound(bankIds, seen).map((i) => bank[i]);
    const drawnLuck = drawPureLuckRound(SHOWDOWN_CARDS);
    setAnswers(freshAnswers);
    setRoundSource({ readLabel, served });
    setSeats(fresh);
    setCards(dealt);
    setLuckGuesses(drawnLuck);
    rememberShownCard(dealt[0].id);
    setIndex(0);
    setGuesses(names.map(() => PURE_LUCK_GUESS));
    primaryGuessesRef.current = [];
    const nextRoundId = newClientGameToken("s");
    roundIdRef.current = nextRoundId;
    const roundKey = showdownRoundKey(
      dealt.map((c) => c.id),
      nextRoundId,
    );
    const initial = placeChancesByCards(
      fresh,
      SHOWDOWN_CARDS,
      freshAnswers,
      seededShowdownChanceRandom(roundKey, 0),
    );
    setHistory([initial.first]);
    setSecondHistory([initial.second]);
    setPhase("guess");
    trackGuessShowdownStart({ player_count: typed.length });
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [freshAnswers, bank, bankIds, readLabel, rememberShownCard, served, seen, typed]);

  const show = useCallback(() => {
    const firstPlayerGuess = guesses[0] ?? PURE_LUCK_GUESS;
    primaryGuessesRef.current = [...primaryGuessesRef.current.slice(0, index), firstPlayerGuess];
    const next = seats.map((seat, i) => ({
      ...seat,
      misses: [...seat.misses, Math.abs((seat.isLuck ? luckGuess : guesses[i]) - card.answer)],
    }));
    setSeats(next);
    const roundKey = showdownRoundKey(
      cards.map((c) => c.id),
      roundIdRef.current,
    );
    const nextChances = placeChancesByCards(
      next,
      SHOWDOWN_CARDS - (index + 1),
      answers,
      seededShowdownChanceRandom(roundKey, index + 1),
    );
    setHistory((h) => [...h, nextChances.first]);
    setSecondHistory((h) => [...h, nextChances.second]);
    setPhase("reveal");
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [answers, card, guesses, index, luckGuess, seats]);

  const advance = useCallback(() => {
    if (index + 1 < SHOWDOWN_CARDS) {
      rememberShownCard(cards[index + 1].id);
      setIndex(index + 1);
      setGuesses(guesses.map(() => PURE_LUCK_GUESS));
      setPhase("guess");
    } else {
      const pureLuckWon = winnersByCards(seats).some((w) => w.isLuck);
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
  }, [auth, authUserKey, cards, guesses, index, players, rememberShownCard, seats]);

  const chances = history[history.length - 1] ?? [];
  const secondChances = secondHistory[secondHistory.length - 1] ?? [];
  const before = history.length > 1 ? history[history.length - 2] : null;
  const beforeSecond = secondHistory.length > 1 ? secondHistory[secondHistory.length - 2] : null;
  const said = useMemo(() => seats.map((seat, i) => (seat.isLuck ? luckGuess : guesses[i])), [guesses, luckGuess, seats]);
  const finalRows = phase === "final" ? standingsByCards(seats) : [];
  const won = phase === "final" ? winnersByCards(seats) : [];
  const topCardsWon = phase === "final" && seats.length > 0 ? Math.max(...cardsWonBySeat(seats)) : 0;
  const luckStanding = finalRows.find((r) => r.isLuck) ?? null;
  const luckTookMostCards = phase === "final" && luckStanding !== null && luckStanding.cardsWon === topCardsWon;
  const bestHumans = phase === "final" ? bestHumanByCards(seats) : [];
  const chanceSeries = useMemo<ChartSeries[]>(() => {
    if (phase !== "final" || seats.length === 0) return [];
    const perCard = history.slice(1);
    if (perCard.length === 0) return [];
    const ordered = standingsByCards(seats);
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
            <p className="text-base font-bold text-text-primary" data-testid="showdown-rule-line">
              {SHOWDOWN_CARD_RULE_LINE}
            </p>
            <ul className="list-disc space-y-1 pl-5 text-base text-text-primary">
              <li>All ten cards always play.</li>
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
            {hasNameConflict && (
              <p role="status" className="text-sm font-semibold text-accent-danger">
                Give each player a different name. {PURE_LUCK} is the house player.
              </p>
            )}
            <button type="button" className={PRIMARY} onClick={start} disabled={hasNameConflict} data-testid="showdown-start">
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
                        <span className="inline-flex items-center" data-testid="showdown-luck-picking">
                          <PureLuckFace pose="picking" size={28} />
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
                            disabled={guesses[i] <= 1}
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
                            disabled={guesses[i] >= 99}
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
            {(phase === "guess" || phase === "reveal") && (
              <Board
                title={
                  phase === "reveal"
                    ? `After card ${index + 1}`
                    : index === 0
                      ? "Before card 1"
                      : `Standings after ${index === 1 ? "1 card" : `${index} cards`}`
                }
                seats={seats}
                chances={chances}
                secondChances={secondChances}
                before={before}
                beforeSecond={beforeSecond}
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
                {won.map((w) => w.name).join(" and ")} {won.length > 1 ? "tie" : "wins"} with {won[0]?.cardsWon ?? 0} of {SHOWDOWN_CARDS} cards
              </h2>
              <p className="text-base text-text-primary" data-testid="showdown-rule-line">
                {SHOWDOWN_CARD_RULE_LINE}
              </p>
              {luckTookMostCards && (
                <div className="space-y-1.5 rounded-2xl border border-surface-border bg-surface-elevated p-3">
                  <p className="text-sm font-bold text-text-primary" data-testid="showdown-luck-won-note">
                    {won.length === 1 && won[0].isLuck
                      ? `${PURE_LUCK} took the most cards with random guesses from 0 to 100.`
                      : won.some((w) => w.isLuck)
                        ? `${PURE_LUCK} tied for first with random guesses from 0 to 100.`
                        : `${PURE_LUCK} matched the top card count with random guesses from 0 to 100, and ${won.map((w) => w.name).join(" and ")} won the total-miss tiebreak.`}
                  </p>
                  <p className="text-sm text-text-secondary" data-testid="showdown-luck-guesses">
                    {PURE_LUCK}&apos;s guesses: {luckGuesses.slice(0, SHOWDOWN_CARDS).map((g) => `${g}%`).join(", ")}
                  </p>
                  {bestHumans.length > 0 && (
                    <p className="text-sm font-bold text-text-primary" data-testid="showdown-best-person">
                      Best person: {bestHumans.map((h) => h.name).join(" and ")} ({bestHumans[0].cardsWon}{" "}
                      {bestHumans[0].cardsWon === 1 ? "card" : "cards"}, miss {bestHumans[0].totalMiss})
                    </p>
                  )}
                </div>
              )}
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
            <Board
              title="Final standings"
              seats={seats}
              chances={chances}
              secondChances={secondChances}
              before={null}
              beforeSecond={null}
              said={null}
              cardsRemain={false}
            />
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
          {(phase === "setup" ? served : roundSource.served)
            ? `The numbers on these cards were read at ${phase === "setup" ? readLabel : roundSource.readLabel}.`
            : `A prototype. The numbers on these cards were read at ${phase === "setup" ? readLabel : roundSource.readLabel} and do not update.`}
        </p>
    </>
  );
}

/** Nothing is dealt until the page knows which cards it deals: the served ones, or its own. */
function ShowdownTable() {
  const auth = useOptionalAuthContext();
  const deck = useRodeoDeck();
  if (!deck.ready) {
    return (
      <p className={`${PANEL} text-center text-base font-bold text-text-primary`} data-testid="guess-deck-opening" role="status">
        Opening.
      </p>
    );
  }
  return (
    <ShowdownGame
      key={auth?.user?.uid ? `user:${auth.user.uid}` : "guest"}
      bank={deck.cards}
      readLabel={deck.readLabel}
      served={deck.served}
    />
  );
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
