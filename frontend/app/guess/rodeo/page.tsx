"use client";

// /guess/rodeo — THE RODEO (#14919). An unlisted prototype.
//
// Sliders, one after another, for as long as a person lasts. Within 20 of the
// world's number keeps the run going; the first card outside 20 ends it. No
// clock. The handicap (average miss over the last 20 cards) and the lines under
// it say what a person is doing well and what is costing them.
//
// The cards: the served ones when the server hands them out (the Daily's
// hand-written slider cards, with numbers read at that moment; #14961), and the
// page's own starter bank when it does not. Everything a person does stays on
// their device. The page says both on its face.

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import {
  trackGuessRodeoCardLock,
  trackGuessRodeoRunEnd,
  trackGuessRodeoStartOver,
} from "@/lib/guess/analytics";
import {
  byTopic,
  currentRunPlays,
  dealUnplayedFirst,
  handicap,
  HANDICAP_CARDS,
  hasRodeoCardWords,
  insightLines,
  isSafe,
  MIN_CARDS_FOR_A_LEAN,
  MIN_CARDS_FOR_A_LINE,
  missOf,
  oneDecimal,
  resumeRodeo,
  RODEO_WINDOW,
  sanitizeRodeoBank,
  SPREAD_DEAL_NEAR,
  topicLabel,
  type RodeoCard,
  type RodeoPlay,
  yardstickLine,
} from "@/lib/guess/rodeo";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { isServedRodeoCardId, loadVotedDownCardIds } from "@/lib/guess/api";
import { useRodeoDeck, type ServedDeckSourceState } from "@/lib/guess/rodeoServed";
import {
  clearRodeo,
  loadRodeo,
  loadShowdownSeen,
  saveRodeo,
  saveShowdownSeen,
  type RodeoCardInProgress,
} from "@/lib/guess/rodeoStorage";
import { pacificTodayPackId } from "@/lib/guess/storage";
import {
  ACCOUNT_SAVE_RETRY_COPY,
  buildRodeoRunSyncPayload,
  flushPendingGuessSaves,
  loadPendingGuessSaves,
  newClientGameToken,
  saveOrQueueGuessGame,
} from "@/lib/guess/sync";

import CardRatingBar from "../CardRatingBar";
import SignInGate from "../SignInGate";

const PRIMARY =
  "min-h-[52px] w-full rounded-2xl bg-text-primary px-5 py-2.5 text-base font-black text-white transition-transform active:scale-95";
const QUIET =
  "min-h-[44px] rounded-2xl border-2 border-surface-border bg-surface-card px-4 text-sm font-bold text-text-primary active:scale-95";
const PANEL = "rounded-3xl border-2 border-surface-border bg-surface-card p-3.5 sm:p-4";

type Phase = "guess" | "reveal";

/** A miss, said with its unit: the sliders are in percent, so a miss is in points. */
function points(miss: number | null): string {
  return miss === 1 ? "1 point" : `${miss} points`;
}

function Stat({ label, value, testId }: { label: string; value: string; testId: string }) {
  return (
    <div className="min-w-0 rounded-xl border-2 border-surface-border bg-surface-card px-2 py-1 text-center sm:rounded-2xl sm:px-3 sm:py-2 sm:text-left">
      <div className="text-[10px] font-black uppercase tracking-wide leading-none text-text-secondary sm:text-xs">
        {label}
      </div>
      <div className="mt-0.5 text-base font-black tabular-nums leading-none text-text-primary sm:text-2xl" data-testid={testId}>
        {value}
      </div>
    </div>
  );
}

/** The line from 0 to 100 with the within-20 window, the world's number and the guess on it. */
function WindowTrack({ answer, guess }: { answer: number; guess: number }) {
  const low = Math.max(0, answer - RODEO_WINDOW);
  const high = Math.min(100, answer + RODEO_WINDOW);
  const side = (at: number) => (at > 62 ? { right: `${100 - at}%` } : { left: `${at}%` });
  return (
    <div className="relative py-7" data-testid="rodeo-track">
      <span className="absolute top-0 whitespace-nowrap text-sm font-black tabular-nums text-text-primary" style={side(answer)}>
        World {answer}%
      </span>
      <div className="relative h-4 rounded-full border border-surface-border bg-surface-elevated">
        <div
          className="absolute inset-y-0 border-x-2 border-accent-brand bg-surface-card"
          style={{ left: `${low}%`, width: `${high - low}%` }}
        />
        <div className="absolute -top-2 h-8 w-1 -translate-x-1/2 rounded bg-accent-brand" style={{ left: `${answer}%` }} />
        <div className="absolute -top-1 h-6 w-1 -translate-x-1/2 rounded bg-text-primary" style={{ left: `${guess}%` }} />
      </div>
      <span className="absolute bottom-0 whitespace-nowrap text-sm font-black tabular-nums text-text-primary" style={side(guess)}>
        You {guess}%
      </span>
    </div>
  );
}

/** The game itself, on one deck for the whole visit. */
function RodeoGame({
  bank,
  readLabel,
  served,
  sourceState,
  onRetry,
}: {
  bank: RodeoCard[];
  readLabel: string;
  served: boolean;
  sourceState?: ServedDeckSourceState;
  onRetry?: () => void;
}) {
  const playableBank = useMemo(() => {
    const valid = sanitizeRodeoBank(bank);
    return valid.length > 0 ? valid : sanitizeRodeoBank(RODEO_BANK);
  }, [bank]);
  const auth = useOptionalAuthContext();
  const authUserKey = auth?.user?.uid ?? null;
  const [order, setOrder] = useState<number[]>(() => bank.map((_, i) => i));
  const [position, setPosition] = useState(0);
  const [dealt, setDealt] = useState(false);
  const [restored, setRestored] = useState<RodeoCardInProgress | null>(null);
  const [readyToSave, setReadyToSave] = useState(false);
  const cleared = useRef(false);
  const [guess, setGuess] = useState(50);
  const [phase, setPhase] = useState<Phase>("guess");
  const [plays, setPlays] = useState<RodeoPlay[]>([]);
  const [runPlays, setRunPlays] = useState<RodeoPlay[]>([]);
  const [best, setBest] = useState(0);
  const [run, setRun] = useState(0);
  const [accountSyncPending, setAccountSyncPending] = useState(false);
  const runIdRef = useRef<string>(newClientGameToken("r"));
  const ratingDay = useMemo(() => pacificTodayPackId(), []);

  const flushRodeoPending = useCallback(async () => {
    if (!auth?.isAuthenticated || auth.isLoading || !authUserKey) return;
    if (loadPendingGuessSaves(authUserKey).filter((item) => item.game_kind === "rodeo").length === 0) {
      setAccountSyncPending(false);
      return;
    }
    const res = await flushPendingGuessSaves(authUserKey, {
      gameKind: "rodeo",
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
      loadPendingGuessSaves(authUserKey).some((item) => item.game_kind === "rodeo"),
    );
    void flushRodeoPending();
    if (typeof window === "undefined") return;
    const onOnline = () => {
      void flushRodeoPending();
    };
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("online", onOnline);
    };
  }, [auth?.isAuthenticated, auth?.isLoading, authUserKey, flushRodeoPending]);

  // What the device remembers arrives after the first paint, so the server's
  // page and the browser's first page are the same page.
  // A reload in the middle of a run keeps the run, and deals the cards this
  // person has not played before the ones they have.
  useEffect(() => {
    const saved = loadRodeo();
    const resumed = resumeRodeo(
      saved.plays,
      saved.best,
      playableBank,
      Math.random,
      loadShowdownSeen(),
      saved.run,
      loadVotedDownCardIds(),
    );
    setPlays(saved.plays);
    setBest(resumed.best);
    const rawFrame = saved.current && hasRodeoCardWords(saved.current.card) ? saved.current : undefined;
    const frame = rawFrame && !(served && !rawFrame.served && saved.plays.length === 0) ? rawFrame : undefined;
    const index = frame ? playableBank.findIndex((c) => c.id === frame.card.id) : -1;
    if (frame) {
      setOrder(index < 0 ? resumed.order : [index, ...resumed.order.filter((i) => i !== index)]);
      setRun(frame.run);
      setRunPlays(currentRunPlays(saved.plays, frame.run));
    } else {
      setRun(resumed.run);
      setRunPlays(currentRunPlays(saved.plays, resumed.run));
      setOrder(resumed.order);
    }
    setPhase(frame?.phase ?? "guess");
    setGuess(frame?.guess ?? 50);
    setRestored(frame ?? null);
    setReadyToSave(true);
    setDealt(true);
  }, [playableBank]);

  const card: RodeoCard = restored?.card ?? playableBank[order[position % order.length]];
  const currentRead = restored?.readLabel ?? readLabel;
  const currentServed = restored?.served ?? served;
  const occupiesDeckPosition = !restored || playableBank[order[position % order.length]].id === restored.card.id;

  useEffect(() => {
    if (!readyToSave) return;
    if (cleared.current && plays.length === 0 && guess === 50) return;
    cleared.current = false;
    const missNow = phase === "reveal" && plays.length > 0 ? missOf(plays[plays.length - 1]) : null;
    const persistedRun = missNow !== null && !isSafe(missNow) ? 0 : run;
    saveRodeo({
      plays,
      best,
      run: persistedRun,
      current: { card, phase, guess, run, readLabel: currentRead, served: currentServed },
    });
  }, [readyToSave, plays, best, card, phase, guess, run, currentRead, currentServed]);

  // A reveal is drawn from the play behind it, and only when there is one.
  const lastMiss = phase === "reveal" && plays.length > 0 ? missOf(plays[plays.length - 1]) : null;
  const revealing = lastMiss !== null;
  const safe = revealing && isSafe(lastMiss);

  const playsRef = useRef(plays);
  playsRef.current = plays;

  useEffect(() => {
    if (!dealt || revealing) return;
    function remember() {
      // A locked card is already known to both games through its scored play.
      if (
        playsRef.current.some((play) => play.cardId === card.id) ||
        loadRodeo().plays.some((play) => play.cardId === card.id)
      ) {
        return;
      }
      const seen = loadShowdownSeen();
      if (!seen.includes(card.id)) saveShowdownSeen([...seen, card.id]);
    }
    function onVisibility() {
      if (document.visibilityState === "hidden") remember();
    }
    window.addEventListener?.("pagehide", remember);
    document.addEventListener?.("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener?.("pagehide", remember);
      document.removeEventListener?.("visibilitychange", onVisibility);
      remember();
    };
  }, [card.id, dealt, revealing]);

  const lock = useCallback(() => {
    const play: RodeoPlay = {
      cardId: card.id,
      topic: card.topic,
      answer: card.answer,
      guess,
      // #16675: the card's market travels with the play, so the saved answer names it.
      ...(card.marketId !== undefined ? { marketId: card.marketId } : {}),
    };
    const miss = missOf(play);
    const cardSafe = isSafe(miss);
    const nextPlays = [...plays, play];
    const nextRunPlays = [...runPlays, play];
    const nextRun = cardSafe ? run + 1 : run;
    const nextBest = Math.max(best, nextRun);
    playsRef.current = nextPlays;
    setPlays(nextPlays);
    setRunPlays(nextRunPlays);
    setRun(nextRun);
    setBest(nextBest);
    setPhase("reveal");
    trackGuessRodeoCardLock({
      topic: card.topic,
      miss,
      is_safe: cardSafe,
      run_length: nextRun,
    });
    if (!cardSafe) {
      const currentHandicap = handicap(nextPlays);
      trackGuessRodeoRunEnd({
        run_length: run,
        cards_played: nextPlays.length,
        handicap: currentHandicap !== null ? Math.round(currentHandicap * 10) / 10 : miss,
      });
      if (auth?.isAuthenticated && !auth.isLoading && authUserKey) {
        const finishedRunId = runIdRef.current;
        void saveOrQueueGuessGame(
          authUserKey,
          buildRodeoRunSyncPayload(nextRunPlays, run, finishedRunId, {
            dayPt: pacificTodayPackId(),
            source: "live",
          }),
          { getToken: auth.getToken },
        ).then((res) => {
          setAccountSyncPending(!res.saved);
        });
      }
      setRunPlays([]);
      runIdRef.current = newClientGameToken("r");
    }
  }, [auth, authUserKey, best, card, guess, plays, run, runPlays]);

  const next = useCallback(() => {
    if (!safe) {
      setRun(0);
      setRunPlays([]);
    }
    setRestored(null);
    let nextPosition = occupiesDeckPosition ? position + 1 : position;
    if (occupiesDeckPosition && nextPosition % order.length === 0) {
      const recentTailIds = order
        .slice(-SPREAD_DEAL_NEAR)
        .map((idx) => playableBank[idx]?.id)
        .filter((id): id is string => Boolean(id));
      setOrder(
        dealUnplayedFirst(
          playableBank,
          [...plays.map((p) => p.cardId), ...loadShowdownSeen()],
          Math.random,
          card?.id ?? null,
          recentTailIds,
          loadVotedDownCardIds(),
        ),
      );
      // A deal without the cards voted down can be shorter than the last one,
      // so each deal is read from its own first card.
      nextPosition = 0;
    }
    setPosition(nextPosition);
    setGuess(50);
    setPhase("guess");
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [card?.id, occupiesDeckPosition, order, playableBank, plays, position, safe]);

  const startOver = useCallback(() => {
    const cardsPlayed = plays.length;
    cleared.current = true;
    clearRodeo();
    setPlays([]);
    setRunPlays([]);
    runIdRef.current = newClientGameToken("r");
    setBest(0);
    setRun(0);
    // Starting over while a card's answer is showing: that card is spent and
    // there is no play behind it any more, so deal the next one. Left in
    // "reveal" the page had a verdict to print and nothing to print it from.
    if (phase === "reveal") {
      setRestored(null);
      if (occupiesDeckPosition) setPosition((at) => at + 1);
    }
    setGuess(50);
    setPhase("guess");
    trackGuessRodeoStartOver({ cards_played: cardsPlayed, run_length: run });
  }, [occupiesDeckPosition, phase, plays.length, run]);

  const score = useMemo(() => handicap(plays), [plays]);
  const recent = useMemo(() => plays.slice(-HANDICAP_CARDS), [plays]);
  const topics = useMemo(() => byTopic(recent), [recent]);
  const insights = useMemo(() => insightLines(recent), [recent]);
  const yardstick = useMemo(() => yardstickLine(plays), [plays]);
  const counted = Math.min(HANDICAP_CARDS, plays.length);

  return (
    <>
        <div className="grid grid-cols-3 gap-2">
          <Stat label="This run" value={String(run)} testId="rodeo-run" />
          <Stat label="Best run" value={String(best)} testId="rodeo-best" />
          <Stat label="Handicap" value={score === null ? "none" : oneDecimal(score)} testId="rodeo-handicap" />
        </div>

        <div className={`${PANEL} space-y-2 sm:space-y-3`} data-testid="rodeo-card">
          <span className="inline-block rounded-full border-2 border-surface-border bg-surface-elevated px-3 py-0.5 text-sm font-bold text-text-primary">
            {topicLabel(card.topic)}
          </span>
          <h2 className="text-[21px] font-black leading-tight text-text-primary sm:text-2xl">{card.prompt}</h2>
          <p className="text-sm leading-snug text-text-secondary" data-testid="rodeo-context">{card.sub}</p>

          {!revealing ? (
            <>
              <p className="text-sm font-bold leading-tight text-text-primary sm:text-base">What chance does the world give this?</p>
              <div className="text-center text-4xl font-black tabular-nums leading-none text-text-primary sm:text-6xl" data-testid="rodeo-guess" aria-live="polite">
                {guess}%
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setGuess((g) => Math.max(1, Math.min(99, g - 1)))}
                  aria-label="Down 1"
                  disabled={guess <= 1}
                  data-testid="rodeo-step-down"
                  className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                >
                  −1
                </button>
                <input
                  id="rodeo-slider"
                  type="range"
                  min={1}
                  max={99}
                  step={1}
                  value={guess}
                  onChange={(e) => setGuess(Number(e.target.value))}
                  aria-label="Your guess, in percent"
                  data-testid="rodeo-slider"
                  className="h-10 min-w-0 flex-1 touch-none accent-accent-brand"
                />
                <button
                  type="button"
                  onClick={() => setGuess((g) => Math.max(1, Math.min(99, g + 1)))}
                  aria-label="Up 1"
                  disabled={guess >= 99}
                  data-testid="rodeo-step-up"
                  className="min-h-[44px] min-w-[44px] shrink-0 rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                >
                  +1
                </button>
              </div>
              <div className="flex justify-between text-sm font-semibold text-text-secondary">
                <span>1%</span>
                <span>50% even chance</span>
                <span>99%</span>
              </div>
              <button type="button" className={PRIMARY} onClick={lock} data-testid="rodeo-lock">
                Lock it in
              </button>
            </>
          ) : (
            <>
              <WindowTrack answer={card.answer} guess={guess} />
              <p
                className={`rounded-2xl border-2 px-3 py-2 text-lg font-black ${
                  safe ? "border-accent-brand text-text-primary" : "border-accent-danger text-accent-danger"
                }`}
                data-testid="rodeo-verdict"
                role="status"
              >
                {safe
                  ? `Safe. Off by ${points(lastMiss)}. The run is ${run}.`
                  : `Off by ${points(lastMiss)}. That is outside ${RODEO_WINDOW}, so the run ends at ${run}.`}
              </p>
              <button type="button" className={PRIMARY} onClick={next} data-testid="rodeo-next">
                {safe ? "Next card" : "Ride again"}
              </button>
              {auth?.isAuthenticated && accountSyncPending && (
                <button
                  type="button"
                  onClick={() => void flushRodeoPending()}
                  data-testid="rodeo-account-sync-retry"
                  className="min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
                >
                  {ACCOUNT_SAVE_RETRY_COPY}
                </button>
              )}
              {isServedRodeoCardId(card.id) && <CardRatingBar day={ratingDay} cardId={card.id} />}
            </>
          )}
        </div>

        {!revealing && auth?.isAuthenticated && accountSyncPending && (
          <button
            type="button"
            onClick={() => void flushRodeoPending()}
            data-testid="rodeo-account-sync-retry"
            className="min-h-[44px] text-xs font-bold text-accent-danger underline underline-offset-2"
          >
            {ACCOUNT_SAVE_RETRY_COPY}
          </button>
        )}

        <div className={`${PANEL} space-y-3`} data-testid="rodeo-scorecard">
          <h2 className="text-sm font-black uppercase tracking-wide text-text-secondary">Your handicap</h2>
          {score === null ? (
            <p className="text-base text-text-primary">
              Your handicap is your average miss over your last {HANDICAP_CARDS} cards. Lower is better, as in golf. Play a card to get one.
            </p>
          ) : (
            <>
              <p className="text-base text-text-primary">
                Average miss over your last {counted === 1 ? "card" : `${counted} cards`}:{" "}
                <strong className="font-black">{oneDecimal(score)}</strong>. Lower is better.
              </p>
              {yardstick !== null ? (
                <p className="text-base font-semibold text-text-primary" data-testid="rodeo-yardstick">
                  {yardstick}
                </p>
              ) : null}
              {insights.length > 0 ? (
                <ul className="space-y-2" data-testid="rodeo-insights">
                  {insights.map((line) => (
                    <li key={line} className="rounded-2xl border-2 border-surface-border bg-surface-elevated px-3 py-2 text-base font-semibold text-text-primary">
                      {line}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-base text-text-secondary" data-testid="rodeo-no-insight">
                  {plays.length < MIN_CARDS_FOR_A_LEAN
                    ? `Tips can start after ${MIN_CARDS_FOR_A_LINE} similar cards.`
                    : "Nothing stands out yet. Keep playing and this card says so when something does."}
                </p>
              )}
              <table className="w-full text-left text-base tabular-nums text-text-primary">
                <thead>
                  <tr className="text-xs font-black uppercase tracking-wide text-text-secondary">
                    <th className="py-1">Topic</th>
                    <th className="py-1 text-right">Cards</th>
                    <th className="py-1 text-right">Average miss</th>
                  </tr>
                </thead>
                <tbody>
                  {topics.map((line) => (
                    <tr key={line.topic} className="border-t border-surface-border">
                      <td className="py-1.5">{topicLabel(line.topic)}</td>
                      <td className="py-1.5 text-right">{line.cards}</td>
                      <td className="py-1.5 text-right">{oneDecimal(line.averageMiss)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button type="button" className={QUIET} onClick={startOver} data-testid="rodeo-start-over">
                Start over: clear my runs and handicap
              </button>
            </>
          )}
        </div>

        <p className="text-sm text-text-secondary" data-testid="rodeo-footnote">
          {currentServed
            ? `The numbers on these cards were read at ${currentRead}.`
            : `A prototype. The numbers on these cards were read at ${currentRead} and do not update.`}
        </p>

        {sourceState === "failed" && (
          <div
            data-testid="rodeo-served-deck-error"
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border-2 border-status-loss/40 bg-surface-card px-3 py-2 text-xs font-semibold text-text-primary"
          >
            <span>Live cards could not be loaded right now. Showing starter cards instead.</span>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                data-testid="rodeo-served-deck-retry"
                className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3 font-bold text-accent-brand"
              >
                Try again
              </button>
            )}
          </div>
        )}

        {sourceState === "not_found" && (
          <div
            data-testid="rodeo-served-deck-not-found"
            role="status"
            className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 text-xs text-text-secondary"
          >
            <span>Live cards were not found. Showing starter cards instead.</span>
            <Link
              href="/guess"
              className="inline-flex min-h-[44px] items-center font-bold text-accent-brand hover:underline"
            >
              Other ways to play
            </Link>
          </div>
        )}

        {sourceState === "empty" && (
          <div
            data-testid="rodeo-served-deck-empty"
            role="status"
            className="rounded-2xl border-2 border-surface-border bg-surface-card px-3 py-2 text-xs text-text-secondary"
          >
            No live cards are waiting right now. Showing starter cards instead.
          </div>
        )}
    </>
  );
}

/** Nothing is dealt until the page knows which cards it deals: the served ones, or its own. */
function RodeoTable() {
  const deck = useRodeoDeck();
  return (
    <div className="min-h-[680px] space-y-1.5 sm:space-y-4" data-testid="rodeo-table-slot">
      {!deck.ready ? (
        <>
          <div className="grid grid-cols-3 gap-2" aria-hidden="true" data-testid="rodeo-opening-stats">
            <div className="min-w-0 rounded-xl border-2 border-surface-border bg-surface-card px-2 py-1 sm:rounded-2xl sm:px-3 sm:py-2" data-testid="rodeo-opening-stat-0">
              <div className="text-[10px] font-black leading-none sm:text-xs">&nbsp;</div>
              <div className="mt-0.5 text-base font-black leading-none sm:text-2xl">&nbsp;</div>
            </div>
            <div className="min-w-0 rounded-xl border-2 border-surface-border bg-surface-card px-2 py-1 sm:rounded-2xl sm:px-3 sm:py-2" data-testid="rodeo-opening-stat-1">
              <div className="text-[10px] font-black leading-none sm:text-xs">&nbsp;</div>
              <div className="mt-0.5 text-base font-black leading-none sm:text-2xl">&nbsp;</div>
            </div>
            <div className="min-w-0 rounded-xl border-2 border-surface-border bg-surface-card px-2 py-1 sm:rounded-2xl sm:px-3 sm:py-2" data-testid="rodeo-opening-stat-2">
              <div className="text-[10px] font-black leading-none sm:text-xs">&nbsp;</div>
              <div className="mt-0.5 text-base font-black leading-none sm:text-2xl">&nbsp;</div>
            </div>
          </div>
          <div className={`${PANEL} min-h-[460px] flex flex-col justify-between`} data-testid="rodeo-opening-card">
            <p className="text-center text-base font-bold text-text-primary" data-testid="guess-deck-opening" role="status">
              Opening.
            </p>
            <div className="space-y-3" aria-hidden="true">
              <div className="h-5 w-4/5 rounded-full bg-surface-elevated" />
              <div className="h-4 w-3/5 rounded-full bg-surface-elevated" />
              <div className="h-10 w-full rounded-2xl bg-surface-elevated" />
              <div className="h-[52px] w-full rounded-2xl bg-surface-elevated" />
            </div>
          </div>
        </>
      ) : (
        <RodeoGame
          bank={deck.cards}
          readLabel={deck.readLabel}
          served={deck.served}
          sourceState={deck.sourceState}
          onRetry={deck.retry}
        />
      )}
    </div>
  );
}

export default function RodeoPage() {
  usePageTracking({ pageType: "guess", pageTitle: "Oddly Fun Rodeo" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  return (
    <div className="px-1 pb-[calc(57px+env(safe-area-inset-bottom)+var(--consent-banner-height,0px)+1.5rem)] md:pb-8">
      <div className="mx-auto max-w-md space-y-1.5 sm:space-y-4">
        <div className="pt-0.5 sm:pt-3 text-center" data-testid="rodeo-header">
          <h1 className="text-xl sm:text-3xl font-black leading-tight text-text-primary">Oddly Fun Rodeo</h1>
          <p className="mt-0.5 text-xs sm:text-base leading-tight text-text-secondary">
            One slider after another. Stay within {RODEO_WINDOW} points of what the world thinks and the run goes on.
          </p>
          <p className="mt-0.5 text-xs sm:text-base font-medium leading-tight text-text-primary">
            Nothing to bet, nothing to buy. Just a fun quiz.
          </p>
        </div>

        <SignInGate game="rodeo">
          <RodeoTable />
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
