"use client";

// /guess/showdown — SHOWDOWN, THE TEN-SLIDER VERSION (#14919, #15350).
//
// Asks the server for a 10-card round at the start (`POST /api/guess/showdown/rounds`).
// When the server grants one, answers and Pure Luck's draws stay hidden until the 10th
// card is submitted (`POST /api/guess/showdown/rounds/{code}/entries`), and the result
// screen offers "Send to a friend" plus "Rematch" once both sides have played. If the
// server deal fails or is refused, deals locally as before with no share link.

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import RadarProgressStrip from "@/components/radar/RadarProgressStrip";
import { useGuessSkillProfile } from "@/hooks/useGuessSkillProfile";
import { estimatePreAnswerReadout, type GuessSkillProfile } from "@/lib/guess/skillProfile";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import { trackGuessShowdownFinish, trackGuessShowdownStart } from "@/lib/guess/analytics";
import { isServedRodeoCardId, readerSafeRoundActionError } from "@/lib/guess/api";
import {
  cleanRodeoCardSub,
  hasRodeoCardWords,
  RODEO_TOPICS,
  sanitizeRodeoBank,
  topicLabel,
  type RodeoCard,
  type RodeoTopic,
} from "@/lib/guess/rodeo";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { useRodeoDeck, type ServedDeckSourceState } from "@/lib/guess/rodeoServed";
import { loadCardsSeenHere, saveShowdownSeen } from "@/lib/guess/rodeoStorage";
import {
  createShowdownRound,
  fetchShowdownRound,
  newShowdownToken,
  submitShowdownEntry,
  type ShowdownPublicCard,
  type ShowdownSubmittedRoundView,
} from "@/lib/guess/showdownApi";
import { loadShowdownRound, loadShowdownSeatToken, saveShowdownRound, saveShowdownSeatToken, type ShowdownRound } from "@/lib/guess/showdownRound";
import { pacificTodayPackId } from "@/lib/guess/storage";
import {
  ACCOUNT_SAVE_RETRY_COPY,
  buildShowdownSyncPayload,
  flushPendingGuessSaves,
  loadPendingGuessSaves,
  saveOrQueueGuessGame,
} from "@/lib/guess/sync";
import {
  bestHumanByCards,
  cardsWonBySeat,
  dealRound,
  drawPureLuckRound,
  MAX_NAME_LENGTH,
  MAX_PLAYERS,
  placeChancesByCards,
  PURE_LUCK,
  PURE_LUCK_GUESS,
  PURE_LUCK_SETUP_LINE,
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
import type { ChartSeries } from "../GameCharts";
import { showdownLuckResultPose } from "../PureLuckFace";
import SignInGate from "../SignInGate";
import {
  buildServerRoundState,
  buildShowdownChanceSeries,
  SHOWDOWN_PANEL,
  SHOWDOWN_PRIMARY,
  SHOWDOWN_QUIET,
  ShowdownBoard,
  ShowdownChanceChart,
  ShowdownResultRules,
  ShowdownSharedResult,
  ShowdownSliderList,
} from "./ShowdownSharedResult";
import ShowdownLinkRound from "./r/[roundCode]/ShowdownLinkRound";

type Phase = "setup" | "guess" | "reveal" | "final";

const MAX_LINK_PLAYERS = MAX_PLAYERS - 1;

function toPublicRodeoCard(card: ShowdownPublicCard): RodeoCard {
  const topic: RodeoTopic = RODEO_TOPICS.includes(card.topic as RodeoTopic)
    ? (card.topic as RodeoTopic)
    : "Sports";
  return {
    id: card.id,
    topic,
    prompt: card.prompt,
    sub: cleanRodeoCardSub(card.sub),
    answer: PURE_LUCK_GUESS,
  };
}

/** The game itself, on one deck for the whole visit. */
function ShowdownGame({
  bank,
  readLabel,
  served,
  sourceState,
  onRetryDeck,
}: {
  bank: RodeoCard[];
  readLabel: string;
  served: boolean;
  sourceState?: ServedDeckSourceState;
  onRetryDeck?: () => void;
}) {
  const playableBank = useMemo(() => {
    const valid = sanitizeRodeoBank(bank);
    return valid.length > 0 ? valid : sanitizeRodeoBank(RODEO_BANK);
  }, [bank]);
  const auth = useOptionalAuthContext();
  /** Rounds saved to the account on this page, so the radar's bar reads again after each. */
  const [savedRounds, setSavedRounds] = useState(0);
  // Latest saved skill profile (refreshed after each confirmed save for the NEXT deal).
  const skillProfile = useGuessSkillProfile({ refreshKey: savedRounds });
  // Per-round lock captured when card 1 is revealed (#16694): unlocked on card 1 before
  // reveal so an in-flight post-save refresh updates card 1 immediately, then locked for
  // the rest of the round (and final screen) so later saves never shift an active round.
  const [lockedRoundSkill, setLockedRoundSkill] = useState<{
    locked: boolean;
    profile: GuessSkillProfile | null;
  }>({ locked: false, profile: null });
  const activeSkill = lockedRoundSkill.locked ? lockedRoundSkill.profile : skillProfile;
  const lastInitialSkillRef = useRef<{ roundKey: string; profile: GuessSkillProfile | null } | null>(null);
  const authUserKey = auth?.user?.uid ?? null;
  const freshAnswers = useMemo(() => playableBank.map((c) => c.answer), [playableBank]);
  const [saved] = useState(() => loadShowdownRound(authUserKey, playableBank));
  const [answers, setAnswers] = useState(saved?.answers ?? freshAnswers);
  const [roundSource, setRoundSource] = useState(() => ({
    readLabel: saved?.readLabel ?? readLabel,
    served: saved?.served ?? served,
  }));
  const bankIds = useMemo(() => playableBank.map((c) => c.id), [playableBank]);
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
  const [serverRound, setServerRound] = useState<ShowdownRound["serverRound"]>(saved?.serverRound ?? null);
  const [finalServerRound, setFinalServerRound] = useState<ShowdownSubmittedRoundView | null>(null);
  const [activeLinkRoundCode, setActiveLinkRoundCode] = useState<string | null>(null);
  const [dealing, setDealing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [refreshingResult, setRefreshingResult] = useState(false);
  const [accountSyncPending, setAccountSyncPending] = useState(false);
  const prevAuthKeyRef = useRef<string | null | undefined>(undefined);
  const currentAuthKeyRef = useRef<string | null>(authUserKey);
  currentAuthKeyRef.current = authUserKey;
  const refreshSeqRef = useRef(0);
  const roundIdRef = useRef<string>(saved?.roundId ?? newShowdownToken("s"));
  const primaryGuessesRef = useRef<number[]>(saved?.primaryGuesses ?? []);

  useEffect(() => {
    const changed = prevAuthKeyRef.current !== undefined && prevAuthKeyRef.current !== authUserKey;
    prevAuthKeyRef.current = authUserKey;
    if (changed) {
      setSubmitting(false);
      setSubmitError(null);
    }
    if (changed && finalServerRound) {
      const targetAuthKey = authUserKey;
      const targetRoundCode = finalServerRound.round_code;
      const nextToken = loadShowdownSeatToken(targetRoundCode, targetAuthKey);
      if (!nextToken) {
        setActiveLinkRoundCode(targetRoundCode);
        setFinalServerRound(null);
      } else {
        const controller = new AbortController();
        void fetchShowdownRound(targetRoundCode, nextToken, controller.signal).then(
          (view) => {
            if (targetAuthKey !== currentAuthKeyRef.current) return;
            if ("viewer_seat" in view && typeof view.viewer_seat === "number") {
              setFinalServerRound(view);
            } else {
              setActiveLinkRoundCode(targetRoundCode);
              setFinalServerRound(null);
            }
          },
          (err) => {
            if (targetAuthKey !== currentAuthKeyRef.current) return;
            if (err instanceof Error && err.name === "AbortError") return;
            setActiveLinkRoundCode(targetRoundCode);
            setFinalServerRound(null);
          },
        );
        return () => controller.abort();
      }
    }
  }, [authUserKey, finalServerRound]);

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
        serverRound: serverRound ?? null,
        ...roundSource,
      });
    } else {
      saveShowdownRound(authUserKey, null);
    }
  }, [authUserKey, phase, typed, seats, cards, index, guesses, luckGuesses, history, secondHistory, answers, roundSource, serverRound]);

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
    if (res.remaining.length === 0) setSavedRounds((n) => n + 1);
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

  const [seen, setSeen] = useState<string[]>([]);
  useEffect(() => {
    const remembered = loadCardsSeenHere();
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

  const startLocalRound = useCallback(
    (nextRoundId: string) => {
      const fresh: Seat[] = [
        ...names.map((name) => ({ name, misses: [], isLuck: false })),
        { name: PURE_LUCK, misses: [], isLuck: true },
      ];
      const dealt = dealRound(playableBank, seen).map((i) => playableBank[i]);
      const drawnLuck = drawPureLuckRound(SHOWDOWN_CARDS);
      setServerRound(null);
      setFinalServerRound(null);
      setActiveLinkRoundCode(null);
      setSubmitError(null);
      setAnswers(freshAnswers);
      setRoundSource({ readLabel, served });
      setSeats(fresh);
      setCards(dealt);
      setLuckGuesses(drawnLuck);
      rememberShownCard(dealt[0].id);
      setIndex(0);
      setGuesses(names.map(() => PURE_LUCK_GUESS));
      primaryGuessesRef.current = [];
      roundIdRef.current = nextRoundId;
      const roundKey = showdownRoundKey(
        dealt.map((c) => c.id),
        nextRoundId,
      );
      const isSoloDeal = fresh.filter((s) => !s.isLuck).length === 1;
      const initialSkillOpts =
        isSoloDeal && skillProfile && skillProfile.total_picks > 0
          ? {
              remainingTopics: dealt.map((c) => c.topic),
              seatSkills: fresh.map((seat) => (seat.isLuck ? null : skillProfile)),
            }
          : undefined;
      lastInitialSkillRef.current = {
        roundKey,
        profile: initialSkillOpts ? skillProfile : null,
      };
      const initial = placeChancesByCards(
        fresh,
        SHOWDOWN_CARDS,
        freshAnswers,
        seededShowdownChanceRandom(roundKey, 0),
        4000,
        initialSkillOpts,
      );
      setHistory([initial.first]);
      setSecondHistory([initial.second]);
      setLockedRoundSkill({ locked: false, profile: null });
      setPhase("guess");
      trackGuessShowdownStart({ player_count: typed.length });
      if (typeof window !== "undefined") window.scrollTo(0, 0);
    },
    [freshAnswers, names, playableBank, readLabel, rememberShownCard, seen, served, skillProfile, typed.length],
  );

  const start = useCallback(() => {
    if (dealing) return;
    startLocalRound(newShowdownToken("s"));
  }, [dealing, startLocalRound]);

  const startLinkRound = useCallback(async () => {
    if (dealing || typed.length > MAX_LINK_PLAYERS) return;
    const nextRoundId = newShowdownToken("s");
    if (typeof fetch !== "function") {
      startLocalRound(nextRoundId);
      return;
    }
    setDealing(true);
    setSubmitError(null);
    try {
      const created = await createShowdownRound(nextRoundId, seen);
      if (created.cards.length !== SHOWDOWN_CARDS || created.cards.some((c) => !hasRodeoCardWords(c))) {
        throw new Error("Served round held a card without words.");
      }
      const fresh: Seat[] = [
        ...names.map((name) => ({ name, misses: [], isLuck: false })),
        { name: PURE_LUCK, misses: [], isLuck: true },
      ];
      const publicRodeoCards = created.cards.map(toPublicRodeoCard);
      const neutralAnswers = Array.from({ length: SHOWDOWN_CARDS }, () => PURE_LUCK_GUESS);
      const seatTokens = names.map(() => newShowdownToken("st"));
      setServerRound({
        roundCode: created.round_code,
        sharePath: created.share_path,
        cards: created.cards,
        seatTokens,
        guessesByCard: [],
      });
      setFinalServerRound(null);
      setActiveLinkRoundCode(null);
      setAnswers(neutralAnswers);
      setRoundSource({ readLabel, served: true });
      setSeats(fresh);
      setCards(publicRodeoCards);
      setLuckGuesses([]);
      rememberShownCard(publicRodeoCards[0].id);
      setIndex(0);
      setGuesses(names.map(() => PURE_LUCK_GUESS));
      primaryGuessesRef.current = [];
      roundIdRef.current = created.round_code;
      const initial = placeChancesByCards(
        fresh,
        SHOWDOWN_CARDS,
        neutralAnswers,
        seededShowdownChanceRandom(created.round_code, 0),
      );
      setHistory([initial.first]);
      setSecondHistory([initial.second]);
      setLockedRoundSkill({ locked: false, profile: null });
      setPhase("guess");
      trackGuessShowdownStart({ player_count: typed.length });
      if (typeof window !== "undefined") window.scrollTo(0, 0);
    } catch {
      // Server round unavailable or refused: deal locally as before with no share link.
      startLocalRound(nextRoundId);
    } finally {
      setDealing(false);
    }
  }, [dealing, names, readLabel, rememberShownCard, seen, startLocalRound, typed.length]);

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
    if (!lockedRoundSkill.locked) {
      setLockedRoundSkill({ locked: true, profile: activeSkill });
    }
    const humanSeats = next.filter((seat) => !seat.isLuck).length;
    const skillOpts =
      activeSkill && activeSkill.total_picks > 0 && humanSeats === 1
        ? {
            remainingTopics: cards.slice(index + 1).map((c) => c.topic),
            seatSkills: next.map((seat) => (seat.isLuck ? null : activeSkill)),
          }
        : undefined;
    const nextChances = placeChancesByCards(
      next,
      SHOWDOWN_CARDS - (index + 1),
      answers,
      seededShowdownChanceRandom(roundKey, index + 1),
      4000,
      skillOpts,
    );
    setHistory((h) => [...h, nextChances.first]);
    setSecondHistory((h) => [...h, nextChances.second]);
    setPhase("reveal");
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [activeSkill, answers, card, cards, guesses, index, lockedRoundSkill.locked, luckGuess, seats]);

  const submitServerRound = useCallback(async () => {
    if (!serverRound || submitting) return;
    const requestAuthKey = authUserKey;
    const allCardGuesses = [...serverRound.guessesByCard.slice(0, index), [...guesses]];
    let confirmed = serverRound.confirmedSeats ?? 0;
    let workingServerRound = { ...serverRound, guessesByCard: allCardGuesses, confirmedSeats: confirmed };
    setServerRound(workingServerRound);
    setSubmitting(true);
    setSubmitError(null);
    saveShowdownSeatToken(serverRound.roundCode, serverRound.seatTokens[0], requestAuthKey);
    try {
      let latestView: ShowdownSubmittedRoundView | null = null;
      for (let sIdx = confirmed; sIdx < names.length; sIdx += 1) {
        const seatGuesses = allCardGuesses.map((cardRow) => cardRow[sIdx] ?? PURE_LUCK_GUESS);
        latestView = await submitShowdownEntry(serverRound.roundCode, {
          nickname: names[sIdx],
          guesses: seatGuesses,
          seatToken: serverRound.seatTokens[sIdx],
          seenIds: seen,
        });
        if (requestAuthKey !== currentAuthKeyRef.current) return;
        confirmed = sIdx + 1;
        workingServerRound = { ...workingServerRound, confirmedSeats: confirmed };
        setServerRound(workingServerRound);
      }
      if (!latestView || requestAuthKey !== currentAuthKeyRef.current) return;
      saveShowdownSeatToken(serverRound.roundCode, serverRound.seatTokens[0], requestAuthKey);
      setFinalServerRound(latestView);
      const { seats: computedSeats } = buildServerRoundState(latestView);
      const pureLuckWon = winnersByCards(computedSeats).some((w) => w.isLuck);
      trackGuessShowdownFinish({ player_count: latestView.seats.length, pure_luck_won: pureLuckWon });

      if (auth?.isAuthenticated && !auth.isLoading && requestAuthKey) {
        const realCards: RodeoCard[] = latestView.cards.map((c) => ({
          ...toPublicRodeoCard(c),
          answer: c.answer,
        }));
        const firstPlayerGuesses = allCardGuesses.map((row) => row[0] ?? PURE_LUCK_GUESS);
        void saveOrQueueGuessGame(
          requestAuthKey,
          buildShowdownSyncPayload(realCards, firstPlayerGuesses, computedSeats, latestView.round_code, {
            dayPt: pacificTodayPackId(),
            source: "live",
          }),
          { getToken: auth.getToken },
        ).then((res) => {
          if (requestAuthKey === currentAuthKeyRef.current) {
            setAccountSyncPending(!res.saved);
            if (res.saved) setSavedRounds((n) => n + 1);
          }
        });
      }
      setPhase("final");
      if (typeof window !== "undefined") window.scrollTo(0, 0);
    } catch (err) {
      if (requestAuthKey !== currentAuthKeyRef.current) return;
      setSubmitError(
        readerSafeRoundActionError(err, "Could not save your guesses right now. Try again."),
      );
    } finally {
      if (requestAuthKey === currentAuthKeyRef.current) {
        setSubmitting(false);
      }
    }
  }, [auth, authUserKey, guesses, index, names, seen, serverRound, submitting]);

  const advanceServerCard = useCallback(() => {
    if (!serverRound) return;
    if (index === 0 && !lockedRoundSkill.locked) {
      setLockedRoundSkill({ locked: true, profile: activeSkill });
    }
    if (index + 1 < SHOWDOWN_CARDS) {
      const nextGuessesByCard = [...serverRound.guessesByCard.slice(0, index), [...guesses]];
      setServerRound({ ...serverRound, guessesByCard: nextGuessesByCard });
      rememberShownCard(cards[index + 1].id);
      setIndex(index + 1);
      setGuesses(names.map(() => PURE_LUCK_GUESS));
      setSubmitError(null);
      if (typeof window !== "undefined") window.scrollTo(0, 0);
      return;
    }
    void submitServerRound();
  }, [activeSkill, cards, guesses, index, lockedRoundSkill.locked, names, rememberShownCard, serverRound, submitServerRound]);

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
          if (res.saved) setSavedRounds((n) => n + 1);
        });
      }
      setPhase("final");
    }
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [auth, authUserKey, cards, guesses, index, players, rememberShownCard, seats]);

  const refreshFinalServerRound = useCallback(async () => {
    if (!finalServerRound) return;
    const targetAuthKey = authUserKey;
    const seq = ++refreshSeqRef.current;
    const tok = loadShowdownSeatToken(finalServerRound.round_code, targetAuthKey) ?? serverRound?.seatTokens[0];
    if (!tok) return;
    setRefreshingResult(true);
    try {
      const view = await fetchShowdownRound(finalServerRound.round_code, tok);
      if (targetAuthKey !== currentAuthKeyRef.current || seq !== refreshSeqRef.current) return;
      if ("viewer_seat" in view && typeof view.viewer_seat === "number") {
        setFinalServerRound(view);
      }
    } finally {
      if (targetAuthKey === currentAuthKeyRef.current && seq === refreshSeqRef.current) {
        setRefreshingResult(false);
      }
    }
  }, [authUserKey, finalServerRound, serverRound]);

  const resetToSetup = useCallback(() => {
    setActiveLinkRoundCode(null);
    setFinalServerRound(null);
    setServerRound(null);
    setSubmitError(null);
    setLockedRoundSkill({ locked: false, profile: null });
    lastInitialSkillRef.current = null;
    setPhase("setup");
  }, []);

  // If a post-save /api/radar/skill refresh finishes while the player is already
  // looking at Card 1 before reveal, recompute "Before card 1" odds so the new
  // deal matches a fresh page reload + deal identically (#16694).
  useEffect(() => {
    if (
      lockedRoundSkill.locked ||
      phase !== "guess" ||
      index !== 0 ||
      serverRound !== null ||
      cards.length !== SHOWDOWN_CARDS ||
      seats.length === 0 ||
      !seats.every((s) => s.misses.length === 0)
    ) {
      return;
    }
    const isSolo = seats.filter((s) => !s.isLuck).length === 1;
    if (!isSolo || !skillProfile || skillProfile.total_picks <= 0) return;
    const roundKey = showdownRoundKey(
      cards.map((c) => c.id),
      roundIdRef.current,
    );
    if (
      lastInitialSkillRef.current &&
      lastInitialSkillRef.current.roundKey === roundKey &&
      lastInitialSkillRef.current.profile === skillProfile
    ) {
      return;
    }
    lastInitialSkillRef.current = { roundKey, profile: skillProfile };
    const initial = placeChancesByCards(
      seats,
      SHOWDOWN_CARDS,
      answers,
      seededShowdownChanceRandom(roundKey, 0),
      4000,
      {
        remainingTopics: cards.map((c) => c.topic),
        seatSkills: seats.map((seat) => (seat.isLuck ? null : skillProfile)),
      },
    );
    setHistory([initial.first]);
    setSecondHistory([initial.second]);
  }, [answers, cards, index, lockedRoundSkill.locked, phase, seats, serverRound, skillProfile]);

  const chances = history[history.length - 1] ?? [];
  const secondChances = secondHistory[secondHistory.length - 1] ?? [];
  const before = history.length > 1 ? history[history.length - 2] : null;
  const beforeSecond = secondHistory.length > 1 ? secondHistory[history.length - 2] : null;
  const said = useMemo(() => seats.map((seat, i) => (seat.isLuck ? luckGuess : guesses[i])), [guesses, luckGuess, seats]);
  const finalRows = phase === "final" && !finalServerRound ? standingsByCards(seats) : [];
  const won = phase === "final" && !finalServerRound ? winnersByCards(seats) : [];
  const topCardsWon = phase === "final" && !finalServerRound && seats.length > 0 ? Math.max(...cardsWonBySeat(seats)) : 0;
  const luckStanding = finalRows.find((r) => r.isLuck) ?? null;
  const luckTookMostCards = phase === "final" && !finalServerRound && luckStanding !== null && luckStanding.cardsWon === topCardsWon;
  const bestHumans = phase === "final" && !finalServerRound ? bestHumanByCards(seats) : [];
  const chanceSeries = useMemo<ChartSeries[]>(() => {
    if (phase !== "final" || finalServerRound || seats.length === 0) return [];
    return buildShowdownChanceSeries(history, seats);
  }, [finalServerRound, history, phase, seats]);

  if (activeLinkRoundCode) {
    return (
      <ShowdownLinkRound
        initialRoundCode={activeLinkRoundCode}
        onBackToFresh={resetToSetup}
      />
    );
  }

  return (
    <>
      {phase === "setup" && (
        <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-setup">
          <p className="text-base font-bold text-text-primary" data-testid="showdown-rule-line">
            {SHOWDOWN_CARD_RULE_LINE}
          </p>
          <ul className="list-disc space-y-1 pl-5 text-base text-text-primary">
            <li>All ten cards always play.</li>
            <li>{PURE_LUCK_SETUP_LINE}</li>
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
              <button type="button" className={SHOWDOWN_QUIET} onClick={() => setTyped([...typed, ""])} data-testid="showdown-add">
                Add a player
              </button>
            )}
            {typed.length > 1 && (
              <button type="button" className={SHOWDOWN_QUIET} onClick={() => setTyped(typed.slice(0, -1))} data-testid="showdown-remove">
                Remove the last player
              </button>
            )}
          </div>
          {hasNameConflict && (
            <p role="status" className="text-sm font-semibold text-accent-danger">
              Give each player a different name. {PURE_LUCK} is the house player.
            </p>
          )}
          {typed.length <= MAX_LINK_PLAYERS ? (
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                className={`${SHOWDOWN_PRIMARY} px-3 text-sm`}
                onClick={start}
                disabled={hasNameConflict || dealing}
                data-testid="showdown-start"
              >
                Deal ten cards
              </button>
              <button
                type="button"
                className={`${SHOWDOWN_QUIET} min-h-[52px] w-full px-3`}
                onClick={() => void startLinkRound()}
                disabled={hasNameConflict || dealing}
                data-testid="showdown-start-link"
              >
                {dealing ? "Dealing..." : "Play and send a link"}
              </button>
            </div>
          ) : (
            <div className="space-y-2">
              <button
                type="button"
                className={SHOWDOWN_PRIMARY}
                onClick={start}
                disabled={hasNameConflict || dealing}
                data-testid="showdown-start"
              >
                Deal ten cards
              </button>
              <p className="text-sm text-text-secondary" data-testid="showdown-link-max-players-note">
                Link rounds take up to {MAX_LINK_PLAYERS} players here so a friend has a seat.
              </p>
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
        </div>
      )}

      {(phase === "guess" || phase === "reveal") && card && (
        <>
          <p className="text-center text-base font-black text-text-primary" data-testid="showdown-count">
            Card {index + 1} of {SHOWDOWN_CARDS}
          </p>
          <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-card">
            <span className="inline-block rounded-full border-2 border-surface-border bg-surface-elevated px-3 py-0.5 text-sm font-bold text-text-primary">
              {topicLabel(card.topic)}
            </span>
            <h2 className="text-2xl font-black leading-tight text-text-primary">{card.prompt}</h2>
            <p className="text-sm leading-snug text-text-secondary" data-testid="showdown-context">{card.sub}</p>
            {phase === "guess" &&
              seats.filter((seat) => !seat.isLuck).length === 1 &&
              (() => {
                const readout = estimatePreAnswerReadout({ kind: "chance", topic: card.topic }, activeSkill);
                return readout ? (
                  <p className="text-xs font-semibold text-text-secondary" data-testid="showdown-personal-hit-chance">
                    {readout.line}
                  </p>
                ) : null;
              })()}

            {phase === "guess" ? (
              <>
                <p className="text-base font-bold text-text-primary">What chance does the world give this? Set a slider for each player.</p>
                <ShowdownSliderList
                  seats={seats}
                  guesses={guesses}
                  onChangeGuess={(seatIndex, nextVal) =>
                    setGuesses((prev) => prev.map((g, k) => (k === seatIndex ? nextVal : g)))
                  }
                />
                {serverRound ? (
                  <>
                    {submitError && (
                      <p role="status" className="text-sm font-semibold text-accent-danger" data-testid="showdown-submit-error">
                        {submitError}
                      </p>
                    )}
                    <button
                      type="button"
                      className={SHOWDOWN_PRIMARY}
                      onClick={advanceServerCard}
                      disabled={submitting}
                      data-testid={index + 1 < SHOWDOWN_CARDS ? "showdown-next-card" : "showdown-submit"}
                    >
                      {submitting
                        ? "Saving..."
                        : index + 1 < SHOWDOWN_CARDS
                          ? "Next card"
                          : "See who won"}
                    </button>
                  </>
                ) : (
                  <button type="button" className={SHOWDOWN_PRIMARY} onClick={show} data-testid="showdown-show">
                    Show the world&apos;s number
                  </button>
                )}
              </>
            ) : (
              <>
                <div className="text-center text-6xl font-black tabular-nums text-text-primary" data-testid="showdown-answer">
                  {card.answer}%
                </div>
                <p className="text-center text-base font-bold text-text-primary">is what the world gives it</p>
                <button type="button" className={SHOWDOWN_PRIMARY} onClick={advance} data-testid="showdown-next">
                  {index + 1 < SHOWDOWN_CARDS ? "Next card" : "See who won"}
                </button>
                {isServedRodeoCardId(card.id) && <CardRatingBar day={ratingDay} cardId={card.id} />}
              </>
            )}
          </div>
          {serverRound ? (
            index === 0 ? (
              <ShowdownBoard
                title="Before card 1"
                seats={seats}
                chances={chances}
                secondChances={secondChances}
                before={null}
                beforeSecond={null}
                said={null}
                cardsRemain={true}
              />
            ) : (
              <p className="text-center text-sm text-text-secondary" data-testid="showdown-blind-note">
                Guesses stay hidden until card {SHOWDOWN_CARDS}.
              </p>
            )
          ) : (
            <ShowdownBoard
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
              pureLuckPose={(() => {
                if (phase !== "reveal") return "idle";
                const missesOnCard = seats.map((s) => s.misses[index] ?? Infinity);
                const best = Math.min(...missesOnCard);
                const luckSeat = seats.find((s) => s.isLuck);
                const luckMiss = luckSeat?.misses[index] ?? Infinity;
                return luckMiss === best ? "right" : "wrong";
              })()}
            />
          )}
          <p className="text-center text-base text-text-secondary">
            Playing: {players === 1 ? "1 player" : `${players} players`} and {PURE_LUCK}.
          </p>
        </>
      )}

      {phase === "final" && finalServerRound && (
        <ShowdownSharedResult
          round={finalServerRound}
          seatToken={serverRound?.seatTokens[0] ?? ""}
          onRefresh={refreshFinalServerRound}
          refreshing={refreshingResult}
          onOpenRound={(nextCode) => {
            if (typeof window !== "undefined") {
              window.history?.pushState?.(null, "", `/guess/showdown/r/${nextCode}`);
            }
            setActiveLinkRoundCode(nextCode);
          }}
          onStartFresh={resetToSetup}
        />
      )}

      {phase === "final" && !finalServerRound && (
        <>
          <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-final">
            <h2 className="text-2xl font-black leading-tight text-text-primary">
              {won.map((w) => w.name).join(" and ")} {won.length > 1 ? "tie" : "wins"} with {won[0]?.cardsWon ?? 0} of {SHOWDOWN_CARDS} cards
            </h2>
            <ShowdownResultRules standings={finalRows} winners={won} />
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
            <button type="button" className={SHOWDOWN_PRIMARY} onClick={() => void start()} data-testid="showdown-again">
              {unseenCount(bankIds, seen) >= SHOWDOWN_CARDS ? "Same players, ten new cards" : "Same players, ten more cards"}
            </button>
            <button
              type="button"
              className={`${SHOWDOWN_QUIET} w-full`}
              onClick={() => {
                setLockedRoundSkill({ locked: false, profile: null });
                lastInitialSkillRef.current = null;
                setPhase("setup");
              }}
              data-testid="showdown-change"
            >
              Change players
            </button>
          </div>
          <ShowdownBoard
            title="Final standings"
            seats={seats}
            chances={chances}
            secondChances={secondChances}
            before={null}
            beforeSecond={null}
            said={null}
            cardsRemain={false}
            pureLuckPose={(() => {
              const rows = standingsByCards(seats);
              const luckRow = rows.find((r) => r.isLuck);
              const topHuman = rows.find((r) => !r.isLuck);
              return luckRow && topHuman ? showdownLuckResultPose(topHuman, luckRow) : "idle";
            })()}
          />
          <ShowdownChanceChart series={chanceSeries} />
        </>
      )}

      {/* #16662: how far this round took the next edition of their radar. It reads
          again once the round is saved to the account. */}
      {phase === "final" && auth?.isAuthenticated && (
        <RadarProgressStrip surface="game" refreshKey={savedRounds} />
      )}

      <p className="text-sm text-text-secondary" data-testid="showdown-footnote">
        {(phase === "setup" ? served : roundSource.served)
          ? `The numbers on these cards were read at ${phase === "setup" ? readLabel : roundSource.readLabel}.`
          : `A prototype. The numbers on these cards were read at ${phase === "setup" ? readLabel : roundSource.readLabel} and do not update.`}
      </p>

      {phase === "setup" && sourceState === "failed" && (
        <div
          data-testid="showdown-served-deck-error"
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border-2 border-status-loss/40 bg-surface-card px-3 py-2 text-xs font-semibold text-text-primary"
        >
          <span>Live cards could not be loaded right now. Showing starter cards instead.</span>
          {onRetryDeck && (
            <button
              type="button"
              onClick={onRetryDeck}
              data-testid="showdown-served-deck-retry"
              className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-3 font-bold text-accent-brand"
            >
              Try again
            </button>
          )}
        </div>
      )}

      {phase === "setup" && sourceState === "not_found" && (
        <div
          data-testid="showdown-served-deck-not-found"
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

      {phase === "setup" && sourceState === "empty" && (
        <div
          data-testid="showdown-served-deck-empty"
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
function ShowdownTable() {
  const auth = useOptionalAuthContext();
  const deck = useRodeoDeck();
  return (
    <div className="min-h-[580px]" data-testid="showdown-table-slot">
      {!deck.ready ? (
        <div className={`${SHOWDOWN_PANEL} min-h-[540px] flex flex-col justify-between`}>
          <p className="text-center text-base font-bold text-text-primary" data-testid="guess-deck-opening" role="status">
            Opening.
          </p>
          <div className="space-y-3" aria-hidden="true">
            <div className="h-5 w-2/3 rounded-full bg-surface-elevated" />
            <div className="h-12 w-full rounded-2xl bg-surface-elevated" />
            <div className="h-12 w-full rounded-2xl bg-surface-elevated" />
            <div className="h-[52px] w-full rounded-2xl bg-surface-elevated" />
          </div>
        </div>
      ) : (
        <ShowdownGame
          key={auth?.user?.uid ? `user:${auth.user.uid}` : "guest"}
          bank={deck.cards}
          readLabel={deck.readLabel}
          served={deck.served}
          sourceState={deck.sourceState}
          onRetryDeck={deck.retry}
        />
      )}
    </div>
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
