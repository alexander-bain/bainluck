"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { usePlayChances } from "@/hooks/usePlayChances";
import { cleanDailyNickname, GuessApiError, isAllowedNicknameChars, readerSafeBoardError } from "@/lib/guess/api";
import { trackGuessShowdownFinish, trackGuessShowdownStart } from "@/lib/guess/analytics";
import { askAboutRound, chanceOfBeating, chanceOnCard } from "@/lib/guess/playChances";
import { cleanRodeoCardSub, RODEO_TOPICS, topicLabel, type RodeoCard, type RodeoTopic } from "@/lib/guess/rodeo";
import { loadCardsSeenHere, rememberShowdownCard } from "@/lib/guess/rodeoStorage";
import { pacificTodayPackId } from "@/lib/guess/storage";
import { buildShowdownSyncPayload, saveOrQueueGuessGame } from "@/lib/guess/sync";
import {
  MAX_NAME_LENGTH,
  placeChancesByCards,
  PURE_LUCK,
  PURE_LUCK_GUESS,
  PURE_LUCK_SETUP_LINE,
  type Seat,
  seatName,
  seededShowdownChanceRandom,
  SHOWDOWN_CARD_RULE_LINE,
  SHOWDOWN_CARDS,
  winnersByCards,
} from "@/lib/guess/showdown";
import {
  fetchShowdownRound,
  isValidShowdownRoundCode,
  newShowdownToken,
  submitShowdownEntry,
  type ShowdownSubmittedRoundView,
  type ShowdownUnsubmittedRoundView,
} from "@/lib/guess/showdownApi";
import { loadShowdownSeatToken, saveShowdownSeatToken } from "@/lib/guess/showdownRound";

import {
  buildServerRoundState,
  buildServerSeatDisplayNames,
  SHOWDOWN_PANEL,
  SHOWDOWN_PRIMARY,
  SHOWDOWN_QUIET,
  ShowdownBoard,
  ShowdownSharedResult,
  ShowdownSliderList,
} from "../../ShowdownSharedResult";
import YourChance from "../../../YourChance";

type LinkPhase = "loading" | "error" | "setup" | "play" | "final";

interface ShowdownLinkErrorView {
  title: string;
  message: string;
  canRetry: boolean;
}

function isRawTransportMessage(msg: string): boolean {
  const trimmed = msg.trim();
  return (
    /^(failed to fetch|load failed|networkerror|fetch failed|the internet connection appears to be offline|request timeout|request failed after \d+ attempts|abort|syntaxerror|typeerror|referenceerror|rangeerror)/i.test(
      trimmed,
    ) ||
    /\/api\/|https?:\/\/|unexpected token|not valid json|unexpected end of json|json\.parse|cannot read propert|undefined is not|null is not/i.test(
      trimmed,
    ) ||
    /\S{24,}/.test(trimmed) ||
    /\b(traceback|exception|sql|postgres|stack|errno|internal server|bad gateway|proxy)\b/i.test(
      trimmed,
    )
  );
}

function describeShowdownLinkError(status: number | null, detail: string | null): ShowdownLinkErrorView {
  const rawDetail = detail?.trim() || null;
  const cleanDetail = rawDetail && !isRawTransportMessage(rawDetail) ? rawDetail : null;
  if (status === 410) {
    return {
      title: "Round expired",
      message: "That Showdown link has expired. Start a fresh Showdown to play ten cards.",
      canRetry: false,
    };
  }
  if (status === 404) {
    return {
      title: "Round not found",
      message: "That Showdown link could not be found or is no longer open. Start a fresh Showdown to play ten cards.",
      canRetry: false,
    };
  }
  if (status === 429) {
    return {
      title: "Too many requests",
      message: "Too many requests from here right now. Wait a moment and try again, or start a fresh Showdown.",
      canRetry: true,
    };
  }
  if (status !== null) {
    return {
      title: "Could not open round",
      message: "Could not open this Showdown round right now.",
      canRetry: true,
    };
  }
  return {
    title: "Could not open round",
    message:
      cleanDetail === "This Showdown round has no cards ready right now." ||
      cleanDetail === "Could not refresh these Showdown results right now. Try again."
        ? cleanDetail
        : "Could not open this Showdown round right now.",
    canRetry: true,
  };
}

function isValidShowdownPercent(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100;
}

function hasValidCardList(cards: unknown, expectedCount: number, requireAnswer: boolean): boolean {
  if (!Array.isArray(cards) || cards.length !== expectedCount) return false;
  return cards.every((c) => {
    if (!c || typeof c !== "object") return false;
    const rec = c as Record<string, unknown>;
    if (typeof rec.id !== "string" || typeof rec.prompt !== "string") return false;
    if (requireAnswer) {
      return isValidShowdownPercent(rec.answer);
    }
    return true;
  });
}

function hasValidSubmittedRoundPayload(view: unknown, expectedCount: number): view is ShowdownSubmittedRoundView {
  if (!view || typeof view !== "object") return false;
  const v = view as Record<string, unknown>;
  const viewerSeat = v.viewer_seat;
  if (typeof viewerSeat !== "number" || !Number.isInteger(viewerSeat) || viewerSeat < 1) return false;
  if (!hasValidCardList(v.cards, expectedCount, true)) return false;
  if (
    !Array.isArray(v.luck_guesses) ||
    v.luck_guesses.length < expectedCount ||
    !v.luck_guesses.slice(0, expectedCount).every(isValidShowdownPercent)
  ) {
    return false;
  }
  if (!Array.isArray(v.seats) || v.seats.length === 0) return false;
  const seenSeats = new Set<number>();
  let hasViewerSeat = false;
  for (const s of v.seats) {
    if (!s || typeof s !== "object") return false;
    const seat = s as Record<string, unknown>;
    if (typeof seat.seat_number !== "number" || !Number.isInteger(seat.seat_number) || seat.seat_number < 1) {
      return false;
    }
    if (seenSeats.has(seat.seat_number)) return false;
    seenSeats.add(seat.seat_number);
    if (typeof seat.nickname !== "string" || !seat.nickname.trim()) return false;
    if (
      !Array.isArray(seat.guesses) ||
      seat.guesses.length !== expectedCount ||
      !seat.guesses.every(isValidShowdownPercent)
    ) {
      return false;
    }
    if (seat.seat_number === viewerSeat) hasViewerSeat = true;
  }
  return hasViewerSeat;
}

function hasValidOpenRoundPayload(view: unknown, expectedCount: number): view is ShowdownUnsubmittedRoundView {
  if (!view || typeof view !== "object") return false;
  const v = view as Record<string, unknown>;
  if (!hasValidCardList(v.cards, expectedCount, false)) return false;
  if (typeof v.seat_count !== "number" || !Number.isFinite(v.seat_count)) return false;
  if (typeof v.seats_remaining !== "number" || !Number.isFinite(v.seats_remaining)) return false;
  if (!Array.isArray(v.seats)) return false;
  const seenSeats = new Set<number>();
  return v.seats.every((s) => {
    if (!s || typeof s !== "object") return false;
    const seat = s as Record<string, unknown>;
    if (typeof seat.seat_number !== "number" || !Number.isInteger(seat.seat_number) || seat.seat_number < 1) {
      return false;
    }
    if (seenSeats.has(seat.seat_number)) return false;
    seenSeats.add(seat.seat_number);
    return typeof seat.nickname === "string";
  });
}

export default function ShowdownLinkRound({
  initialRoundCode,
  onBackToFresh,
}: {
  initialRoundCode: string;
  onBackToFresh?: () => void;
}) {
  const auth = useOptionalAuthContext();
  const authUserKey = auth?.user?.uid ?? null;
  const authLoading = Boolean(auth?.isLoading);
  const [activeCode, setActiveCode] = useState(initialRoundCode);
  const [phase, setPhase] = useState<LinkPhase>("loading");
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [openRound, setOpenRound] = useState<ShowdownUnsubmittedRoundView | null>(null);
  const [submittedRound, setSubmittedRound] = useState<ShowdownSubmittedRoundView | null>(null);
  const [typedName, setTypedName] = useState("");
  const hasEditedNameRef = useRef(false);
  const signedInFirstName = useMemo(() => {
    if (!auth?.isAuthenticated || !auth.user?.displayName) return "";
    const raw = auth.user.displayName.trim();
    if (!raw || raw.includes("@")) return "";
    const reserved = new Set(["you", PURE_LUCK.toLowerCase(), "together"]);
    const normalizedFull = raw
      .replace(/[\x00-\x1f\x7f]+/g, " ")
      .normalize("NFC")
      .replace(/[’‘ʼ]/g, "'")
      .replace(/\s+/g, " ")
      .trim();
    if (!normalizedFull || reserved.has(normalizedFull.toLowerCase())) return "";
    const firstToken = normalizedFull.split(/\s+/)[0] ?? "";
    if (!firstToken) return "";
    // Validate every character of the unclipped normalized first token before clipping to MAX_NAME_LENGTH
    // so curly apostrophes/decomposed accents pass while disallowed punctuation beyond char 12 fails cleanly.
    const allCharsAllowed = Array.from(firstToken).every(
      (ch) => ch === " " || ch === "." || ch === "'" || ch === "-" || isAllowedNicknameChars(ch),
    );
    if (!allCharsAllowed) return "";
    const capped = Array.from(cleanDailyNickname(firstToken)).slice(0, MAX_NAME_LENGTH).join("").trim();
    if (!capped || !isAllowedNicknameChars(capped)) return "";
    if (reserved.has(capped.toLowerCase())) return "";
    return capped;
  }, [auth?.isAuthenticated, auth?.user?.displayName]);
  const [cardIndex, setCardIndex] = useState(0);
  const [currentGuess, setCurrentGuess] = useState(PURE_LUCK_GUESS);
  const [guesses, setGuesses] = useState<number[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [nameNeedsChange, setNameNeedsChange] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const seatTokenRef = useRef<string | null>(null);
  const openRoundRef = useRef<ShowdownUnsubmittedRoundView | null>(null);
  openRoundRef.current = openRound;
  const submittedRoundRef = useRef<ShowdownSubmittedRoundView | null>(null);
  submittedRoundRef.current = submittedRound;
  const prevAuthKeyRef = useRef<string | null | undefined>(undefined);
  const currentAuthKeyRef = useRef<string | null>(authUserKey);
  currentAuthKeyRef.current = authUserKey;
  const loadSeqRef = useRef(0);
  const loadAbortRef = useRef<AbortController | null>(null);

  const loadRound = useCallback(async (code: string, quiet = false, ownerKey: string | null = authUserKey) => {
    const seq = ++loadSeqRef.current;
    if (!quiet) {
      loadAbortRef.current?.abort();
    }
    const controller = new AbortController();
    if (!quiet) {
      loadAbortRef.current = controller;
    }

    if (!isValidShowdownRoundCode(code)) {
      if (seq !== loadSeqRef.current || ownerKey !== currentAuthKeyRef.current) return;
      setErrorStatus(404);
      setErrorDetail("Showdown round not found.");
      setPhase("error");
      return;
    }
    if (!quiet) {
      setPhase("loading");
      setErrorDetail(null);
      setErrorStatus(null);
    } else {
      setRefreshing(true);
    }
    const storedToken = loadShowdownSeatToken(code, ownerKey);
    seatTokenRef.current = storedToken;
    try {
      const view = await fetchShowdownRound(code, storedToken, controller.signal);
      if (seq !== loadSeqRef.current || ownerKey !== currentAuthKeyRef.current) return;
      const expectedCardCount =
        submittedRoundRef.current?.cards.length ?? openRoundRef.current?.cards.length ?? SHOWDOWN_CARDS;
      const rawObj = view && typeof view === "object" ? (view as unknown as Record<string, unknown>) : null;
      const isSubmittedView = Boolean(rawObj && typeof rawObj.viewer_seat === "number");
      const hasCardCount = Boolean(rawObj && hasValidCardList(rawObj.cards, expectedCardCount, false));
      const validSubmitted =
        isSubmittedView && hasValidSubmittedRoundPayload(view, expectedCardCount) ? view : null;
      const validOpen =
        !isSubmittedView &&
        rawObj !== null &&
        !("luck_guesses" in rawObj) &&
        !("result" in rawObj) &&
        hasValidOpenRoundPayload(view, expectedCardCount)
          ? view
          : null;
      if (validSubmitted) {
        setSubmittedRound(validSubmitted);
        setOpenRound(null);
        setPhase("final");
      } else if (validOpen && !(quiet && submittedRoundRef.current !== null)) {
        setOpenRound(validOpen);
        setSubmittedRound(null);
        setPhase("setup");
      } else {
        if (quiet) {
          throw new Error("Could not refresh these Showdown results right now. Try again.");
        }
        setOpenRound(null);
        setSubmittedRound(null);
        setErrorStatus(null);
        setErrorDetail(
          hasCardCount
            ? "Could not open this Showdown round right now."
            : "This Showdown round has no cards ready right now.",
        );
        setPhase("error");
      }
    } catch (err) {
      if (seq !== loadSeqRef.current || ownerKey !== currentAuthKeyRef.current) return;
      if (err instanceof Error && err.name === "AbortError") return;
      const status = err instanceof GuessApiError ? err.status : null;
      const rawMessage = err instanceof Error && err.message ? err.message : null;
      if (!quiet) {
        setErrorStatus(status);
        setErrorDetail(rawMessage ?? "Could not open this Showdown round right now.");
        setPhase("error");
      } else {
        const cleanRefresh = describeShowdownLinkError(status, rawMessage).message;
        throw new Error(cleanRefresh);
      }
    } finally {
      if (seq === loadSeqRef.current && ownerKey === currentAuthKeyRef.current) {
        setRefreshing(false);
      }
    }
  }, [authUserKey]);

  useEffect(() => {
    if (authLoading) return;
    const accountChanged = prevAuthKeyRef.current !== undefined && prevAuthKeyRef.current !== authUserKey;
    prevAuthKeyRef.current = authUserKey;
    setActiveCode(initialRoundCode);
    if (accountChanged) {
      hasEditedNameRef.current = false;
      setTypedName("");
      setOpenRound(null);
      setSubmittedRound(null);
      setCardIndex(0);
      setGuesses([]);
      setCurrentGuess(PURE_LUCK_GUESS);
      setSubmitting(false);
      setSubmitError(null);
      setNameNeedsChange(false);
    }
    seatTokenRef.current = loadShowdownSeatToken(initialRoundCode, authUserKey);
    void loadRound(initialRoundCode, false, authUserKey);
    return () => {
      loadAbortRef.current?.abort();
    };
  }, [authLoading, authUserKey, initialRoundCode, loadRound]);

  useEffect(() => {
    if (authLoading || hasEditedNameRef.current) return;
    if (signedInFirstName) {
      setTypedName(signedInFirstName);
    } else if (!auth?.isAuthenticated) {
      setTypedName("");
    }
  }, [auth?.isAuthenticated, authLoading, signedInFirstName]);

  const handleOpenNextRound = useCallback(
    (nextCode: string) => {
      setActiveCode(nextCode);
      setOpenRound(null);
      setSubmittedRound(null);
      setCardIndex(0);
      setGuesses([]);
      setCurrentGuess(PURE_LUCK_GUESS);
      setSubmitError(null);
      setNameNeedsChange(false);
      seatTokenRef.current = loadShowdownSeatToken(nextCode, authUserKey);
      void loadRound(nextCode, false, authUserKey);
    },
    [authUserKey, loadRound],
  );

  const friendDisplayName = useMemo(
    () => seatName(typedName, openRound ? openRound.seat_count : 0),
    [openRound, typedName],
  );

  const playSeatLabels = useMemo(() => {
    if (!openRound) return [];
    return buildServerSeatDisplayNames([
      ...openRound.seats.map((s) => ({ seat_number: s.seat_number, nickname: s.nickname })),
      { seat_number: openRound.seat_count + 1, nickname: friendDisplayName },
    ]);
  }, [friendDisplayName, openRound]);

  const friendBoardName = openRound
    ? playSeatLabels[openRound.seats.length] ?? friendDisplayName
    : friendDisplayName;

  const playSeats = useMemo<Seat[]>(() => {
    if (!openRound) return [];
    const existing: Seat[] = openRound.seats.map((s, idx) => ({
      name: playSeatLabels[idx] ?? s.nickname,
      misses: [],
      isLuck: false,
    }));
    return [
      ...existing,
      { name: friendBoardName, misses: [], isLuck: false },
      { name: PURE_LUCK, misses: [], isLuck: true },
    ];
  }, [friendBoardName, openRound, playSeatLabels]);

  const startingChances = useMemo(() => {
    if (!openRound || playSeats.length === 0) return { first: [] as number[], second: [] as number[] };
    const neutralAnswers = Array.from({ length: SHOWDOWN_CARDS }, () => PURE_LUCK_GUESS);
    return placeChancesByCards(
      playSeats,
      SHOWDOWN_CARDS,
      neutralAnswers,
      seededShowdownChanceRandom(openRound.round_code, 0),
    );
  }, [openRound, playSeats]);

  const startFriendPlay = useCallback(() => {
    if (!openRound || openRound.seats_remaining <= 0) return;
    setCardIndex(0);
    setCurrentGuess(PURE_LUCK_GUESS);
    setGuesses([]);
    setSubmitError(null);
    setNameNeedsChange(false);
    setPhase("play");
    rememberShowdownCard(openRound.cards[0].id);
    trackGuessShowdownStart({ player_count: Math.max(1, openRound.seat_count + 1) });
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [openRound]);

  const handleNextOrSubmit = useCallback(async () => {
    if (!openRound || submitting) return;
    const nextGuesses = [...guesses.slice(0, cardIndex), currentGuess];
    setGuesses(nextGuesses);
    setSubmitError(null);

    if (cardIndex + 1 < openRound.cards.length) {
      rememberShowdownCard(openRound.cards[cardIndex + 1].id);
      setCardIndex(cardIndex + 1);
      setCurrentGuess(PURE_LUCK_GUESS);
      if (typeof window !== "undefined") window.scrollTo(0, 0);
      return;
    }

    const requestAuthKey = authUserKey;
    const token = seatTokenRef.current ?? newShowdownToken("st");
    seatTokenRef.current = token;
    setSubmitting(true);
    setNameNeedsChange(false);
    try {
      const completed = await submitShowdownEntry(openRound.round_code, {
        nickname: friendDisplayName,
        guesses: nextGuesses,
        seatToken: token,
        seenIds: loadCardsSeenHere(),
      });
      if (requestAuthKey !== currentAuthKeyRef.current) return;
      if (!hasValidSubmittedRoundPayload(completed, openRound.cards.length)) {
        throw new Error("Could not save your guesses right now. Try again.");
      }
      saveShowdownSeatToken(openRound.round_code, token, requestAuthKey);
      setSubmittedRound(completed);
      setOpenRound(null);
      setPhase("final");
      const { seats } = buildServerRoundState(completed);
      if (auth?.isAuthenticated && requestAuthKey) {
        const syncCards: RodeoCard[] = completed.cards.map((c) => ({
          id: c.id,
          topic: RODEO_TOPICS.includes(c.topic as RodeoTopic) ? (c.topic as RodeoTopic) : "Sports",
          prompt: c.prompt,
          sub: cleanRodeoCardSub(c.sub),
          answer: c.answer,
        }));
        const viewerSeatIdx = completed.seats.findIndex((s) => s.seat_number === completed.viewer_seat);
        const orderedSeats: Seat[] =
          viewerSeatIdx > 0 && viewerSeatIdx < seats.length
            ? [seats[viewerSeatIdx], ...seats.filter((_, idx) => idx !== viewerSeatIdx)]
            : seats;
        const syncPayload = buildShowdownSyncPayload(
          syncCards,
          nextGuesses,
          orderedSeats,
          completed.round_code,
          { dayPt: pacificTodayPackId(), source: "live" },
        );
        void saveOrQueueGuessGame(requestAuthKey, syncPayload, { getToken: auth.getToken });
      }
      const pureLuckWon = winnersByCards(seats).some((w) => w.isLuck);
      trackGuessShowdownFinish({
        player_count: Math.max(1, completed.seats.length),
        pure_luck_won: pureLuckWon,
      });
      if (typeof window !== "undefined") window.scrollTo(0, 0);
    } catch (err) {
      if (requestAuthKey !== currentAuthKeyRef.current) return;
      const isNameRefusal =
        err instanceof GuessApiError && err.reason === "nickname_refused";
      if (isNameRefusal) setNameNeedsChange(true);
      setSubmitError(
        readerSafeBoardError(err, "Could not save your guesses right now. Try again."),
      );
    } finally {
      if (requestAuthKey === currentAuthKeyRef.current) {
        setSubmitting(false);
      }
    }
  }, [auth, authUserKey, cardIndex, currentGuess, friendDisplayName, guesses, openRound, submitting]);

  const card = openRound?.cards[cardIndex];
  const myChances = usePlayChances(openRound && phase !== "final" ? askAboutRound(openRound.round_code) : null);
  // The number is against one person, so it is only for a round that shows one. The first name is theirs.
  const winChance = openRound?.seats.length === 1 ? chanceOfBeating(myChances, playSeatLabels[0]) : null;
  const playerSliderSeats: Seat[] = [{ name: friendBoardName, misses: [], isLuck: false }, { name: PURE_LUCK, misses: [], isLuck: true }];

  return (
    <div className="min-h-[580px]" data-testid="showdown-link-slot">
      {phase === "loading" && (
        <div className={`${SHOWDOWN_PANEL} min-h-[540px] flex flex-col justify-between`}>
          <p className="text-center text-base font-bold text-text-primary" data-testid="guess-deck-opening" role="status">
            Opening.
          </p>
          <div className="space-y-3" aria-hidden="true">
            <div className="h-5 w-2/3 rounded-full bg-surface-elevated" />
            <div className="h-12 w-full rounded-2xl bg-surface-elevated" />
            <div className="h-[52px] w-full rounded-2xl bg-surface-elevated" />
          </div>
        </div>
      )}

      {phase === "error" && (() => {
        const errorView = describeShowdownLinkError(errorStatus, errorDetail);
        return (
          <div className={`${SHOWDOWN_PANEL} min-w-0 space-y-3`} data-testid="showdown-link-error" role="alert">
            <h2 className="text-xl font-black text-text-primary break-words [overflow-wrap:anywhere]">
              {errorView.title}
            </h2>
            <p className="text-base text-text-secondary break-words [overflow-wrap:anywhere]" data-testid="showdown-link-error-detail">
              {errorView.message}
            </p>
            {errorView.canRetry && (
              <button
                type="button"
                className={SHOWDOWN_QUIET}
                onClick={() => void loadRound(activeCode)}
                data-testid="showdown-link-retry"
              >
                Try again
              </button>
            )}
            <Link
              href="/guess/showdown"
              className={`${SHOWDOWN_PRIMARY} flex items-center justify-center`}
              data-testid="showdown-link-new"
            >
              Start a fresh Showdown
            </Link>
          </div>
        );
      })()}

      {phase === "setup" && openRound && (
        <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-link-setup">
          <p className="text-base font-bold text-text-primary" data-testid="showdown-rule-line">
            {SHOWDOWN_CARD_RULE_LINE}
          </p>
          {openRound.seats.length > 0 ? (
            <p className="text-base font-bold text-text-primary" data-testid="showdown-link-inviter">
              {buildServerSeatDisplayNames(openRound.seats).join(" and ")} already played. Play the same ten cards to see who won.
            </p>
          ) : (
            <p className="text-base font-bold text-text-primary" data-testid="showdown-link-inviter">
              Fresh ten-card rematch. Play the ten cards, then send the link back.
            </p>
          )}
          <ul className="list-disc space-y-1 pl-5 text-base text-text-primary">
            <li>No sign-in needed.</li>
            <li>Everyone&apos;s guesses stay hidden until you finish all ten cards.</li>
            <li>{PURE_LUCK_SETUP_LINE}</li>
          </ul>
          {openRound.seats_remaining <= 0 ? (
            <>
              <p className="text-sm font-semibold text-accent-danger" role="status">
                This Showdown round already has 6 players.
              </p>
              <Link
                href="/guess/showdown"
                className={`${SHOWDOWN_PRIMARY} flex items-center justify-center`}
                data-testid="showdown-link-full-new"
              >
                Start a fresh Showdown
              </Link>
            </>
          ) : (
            <>
              <label htmlFor="showdown-link-name" className="block text-sm font-bold text-text-primary">
                Your name (optional)
              </label>
              <input
                id="showdown-link-name"
                type="text"
                value={typedName}
                maxLength={MAX_NAME_LENGTH}
                autoComplete="off"
                placeholder={`Player ${openRound.seat_count + 1}`}
                aria-label="Your name"
                onChange={(e) => {
                  hasEditedNameRef.current = true;
                  setTypedName(e.target.value);
                }}
                className="min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-base font-semibold text-text-primary"
              />
              <button
                type="button"
                className={SHOWDOWN_PRIMARY}
                onClick={startFriendPlay}
                data-testid="showdown-link-start"
              >
                Play the ten cards
              </button>
              <YourChance chance={winChance} testId="showdown-win-chance" />
            </>
          )}
        </div>
      )}

      {phase === "play" && openRound && card && (
        <>
          <p className="text-center text-base font-black text-text-primary" data-testid="showdown-count">
            Card {cardIndex + 1} of {openRound.cards.length}
          </p>
          <div className={`${SHOWDOWN_PANEL} space-y-3`} data-testid="showdown-card">
            <span className="inline-block rounded-full border-2 border-surface-border bg-surface-elevated px-3 py-0.5 text-sm font-bold text-text-primary">
              {topicLabel(card.topic)}
            </span>
            <h2 className="text-2xl font-black leading-tight text-text-primary">{card.prompt}</h2>
            <p className="text-base text-text-secondary">{cleanRodeoCardSub(card.sub)}</p>
            <p className="text-base font-bold text-text-primary">
              What chance does the world give this?
            </p>
            <ShowdownSliderList
              seats={playerSliderSeats}
              guesses={[currentGuess]}
              onChangeGuess={(_seatIdx, val) => setCurrentGuess(val)}
            />
            {nameNeedsChange && cardIndex + 1 === openRound.cards.length && (
              <div className="space-y-1.5 rounded-2xl border border-surface-border bg-surface-elevated p-3">
                <label htmlFor="showdown-link-retry-name" className="block text-sm font-bold text-text-primary">
                  Pick another name to save these ten guesses
                </label>
                <input
                  id="showdown-link-retry-name"
                  type="text"
                  value={typedName}
                  maxLength={MAX_NAME_LENGTH}
                  autoComplete="off"
                  placeholder={`Player ${openRound.seat_count + 1}`}
                  aria-label="Pick another name"
                  data-testid="showdown-retry-name"
                  onChange={(e) => {
                    hasEditedNameRef.current = true;
                    setTypedName(e.target.value);
                  }}
                  className="min-h-[48px] w-full rounded-2xl border-2 border-surface-border bg-surface-card px-3 text-base font-semibold text-text-primary"
                />
              </div>
            )}
            {submitError && (
              <p role="status" className="text-sm font-semibold text-accent-danger" data-testid="showdown-submit-error">
                {submitError}
              </p>
            )}
            <button
              type="button"
              className={SHOWDOWN_PRIMARY}
              onClick={() => void handleNextOrSubmit()}
              disabled={submitting}
              data-testid={cardIndex + 1 < openRound.cards.length ? "showdown-next-card" : "showdown-submit"}
            >
              {submitting
                ? "Saving..."
                : cardIndex + 1 < openRound.cards.length
                  ? "Next card"
                  : "See who won"}
            </button>
            {/* Under the button, so it can arrive after the card without moving anything to tap. */}
            <YourChance chance={chanceOnCard(myChances, card.id)} testId="showdown-personal-hit-chance" />
          </div>
          {cardIndex === 0 && winChance ? (
            // The board below starts everybody level, which this knows better than.
            <div className={`${SHOWDOWN_PANEL} space-y-2`} data-testid="showdown-before-card-1">
              <p className="text-sm font-black uppercase tracking-wide text-text-secondary">Before card 1</p>
              <YourChance chance={winChance} testId="showdown-win-chance" />
            </div>
          ) : cardIndex === 0 ? (
            <ShowdownBoard
              title="Before card 1"
              seats={playSeats}
              chances={startingChances.first}
              secondChances={startingChances.second}
              before={null}
              beforeSecond={null}
              said={null}
              cardsRemain={true}
            />
          ) : (
            <p className="text-center text-sm text-text-secondary" data-testid="showdown-blind-note">
              Your guesses stay hidden until card {openRound.cards.length}.
            </p>
          )}
        </>
      )}

      {phase === "final" && submittedRound && (
        <ShowdownSharedResult
          round={submittedRound}
          seatToken={seatTokenRef.current ?? ""}
          onRefresh={() => loadRound(activeCode, true, authUserKey)}
          refreshing={refreshing}
          onOpenRound={handleOpenNextRound}
          onStartFresh={onBackToFresh}
        />
      )}
    </div>
  );
}
