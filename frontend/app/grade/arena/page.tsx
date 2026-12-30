"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import CloverCompanion from "@/components/grade/CloverCompanion";
import OwnerArenaCockpit from "@/components/grade/OwnerArenaCockpit";
import TasteArenaDuel from "@/components/grade/TasteArenaDuel";
import { adminFetchJSON } from "@/lib/adminFetch";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import {
  formatCents,
  type ArenaStateResponse,
  type DeckProgress,
  type DuelVerdict,
  type IssueTag,
  type NextDuelResponse,
  type OwnerHelperRow,
  type OwnerOverviewResponse,
  type TurnResponse,
  type UndoTurnResponse,
} from "@/lib/tasteArena/types";

const PENDING_PAYOUT_KEYS_STORAGE = "taste_arena_pending_payout_keys";
const PENDING_DEAL_KEYS_STORAGE = "taste_arena_pending_deal_keys";

function readStoredKeys(storageName: string): Record<string, string> {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.sessionStorage.getItem(storageName);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, string>) : {};
  } catch {
    return {};
  }
}

function writeStoredKeys(storageName: string, map: Record<string, string>): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(storageName, JSON.stringify(map));
  } catch {
    // Storage blocked or unavailable; in-memory ref still covers this mount.
  }
}

/**
 * The key a pair is asked for with, kept while the pair could still be lost (#16313).
 *
 * For one key the server gives the same pair until that pair is answered, and then a
 * new one. A reply can be lost, or can land after the page was left, so the key has to
 * outlive the page. A wave has only so many pairs, so its key stays: nothing has to
 * clear it, and an old page's late reply cannot. A live pair lets go of its key once
 * an open page has drawn it. One slot per grader and mode.
 */
function dealKeySlot(userId: number | null | undefined, freePlay: boolean): string {
  return `${userId ?? "unknown"}:${freePlay ? "practice" : "wave"}`;
}

function keepDealKey(slot: string, fallback?: Map<string, string>): string {
  const stored = readStoredKeys(PENDING_DEAL_KEYS_STORAGE);
  if (stored[slot]) {
    fallback?.set(slot, stored[slot]);
    return stored[slot];
  }
  const inMemory = fallback?.get(slot);
  if (inMemory) {
    writeStoredKeys(PENDING_DEAL_KEYS_STORAGE, { ...stored, [slot]: inMemory });
    return inMemory;
  }
  const requestId =
    typeof globalThis.crypto?.randomUUID === "function"
      ? `next-${globalThis.crypto.randomUUID()}`
      : `next-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  fallback?.set(slot, requestId);
  writeStoredKeys(PENDING_DEAL_KEYS_STORAGE, { ...stored, [slot]: requestId });
  return requestId;
}

function dropDealKey(slot: string, expectedKey?: string, fallback?: Map<string, string>): void {
  if (!expectedKey || fallback?.get(slot) === expectedKey) {
    fallback?.delete(slot);
  }
  const stored = readStoredKeys(PENDING_DEAL_KEYS_STORAGE);
  if (!stored[slot]) return;
  if (expectedKey && stored[slot] !== expectedKey) return;
  delete stored[slot];
  writeStoredKeys(PENDING_DEAL_KEYS_STORAGE, stored);
}

interface CompletedDuelSnapshot {
  duel: NextDuelResponse;
  guessA: number | string | null;
  guessB: number | string | null;
  selectedTags: IssueTag[];
  verdict: DuelVerdict;
  result: TurnResponse;
  playMs: number;
}

interface StashedDuelSnapshot {
  duel: NextDuelResponse;
  guessA: number | string | null;
  guessB: number | string | null;
  selectedTags: IssueTag[];
  elapsedMsSoFar: number;
  freePlay?: boolean;
}

function advanceStagedDeckProgress(
  deck: DeckProgress | undefined,
  res: TurnResponse,
  alreadyCountedInUi: boolean,
): DeckProgress | undefined {
  if (res.deck) return res.deck;
  if (!deck || deck.mode !== "staged_wave" || alreadyCountedInUi) return deck;
  const prevAnswered = deck.answered_cards ?? deck.completed_cards ?? 0;
  const total = deck.total_cards ?? prevAnswered + 2;
  // Each Taste Arena turn grades a pair of 2 cards; clear unconfirmed remaining,
  // unpaired, and offered-unanswered counts until the server returns an updated deck.
  const nextAnswered = Math.min(total, prevAnswered + 2);
  return {
    ...deck,
    completed_cards: nextAnswered,
    answered_cards: nextAnswered,
    remaining_cards: null,
    unpaired_cards: undefined,
    offered_unanswered_cards: undefined,
    all_answered: total > 0 && nextAnswered >= total,
  };
}

export default function TasteArenaPage() {
  // Mandatory GA4 hooks BEFORE any conditional return.
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  return (
    <AdminAuthProvider minLevel="labeler">
      <TasteArenaShell />
    </AdminAuthProvider>
  );
}

function TasteArenaShell() {
  const { secret, accessLevel, email, mode, userId } = useAdminAuth();
  const secretRef = useRef(secret);
  useEffect(() => {
    secretRef.current = secret;
  }, [secret]);
  // Key initial arena fetch on stable account identity (preferring server userId
  // over display email), NOT raw rotating token string, so focus/online token
  // refresh preserves the active duel while equal/absent emails still reset cleanly.
  const accountId =
    userId !== undefined && userId !== null ? `uid:${userId}` : (email ?? "");
  const identityKey = `${mode ?? ""}:${accessLevel ?? ""}:${accountId}`;
  const identityKeyRef = useRef(identityKey);
  identityKeyRef.current = identityKey;

  const [arena, setArena] = useState<ArenaStateResponse | null>(null);
  const [duel, setDuel] = useState<NextDuelResponse | null>(null);
  const [guessA, setGuessA] = useState<number | string | null>(null);
  const [guessB, setGuessB] = useState<number | string | null>(null);
  const [selectedTags, setSelectedTags] = useState<IssueTag[]>([]);
  const [result, setResult] = useState<TurnResponse | null>(null);
  const [xpPulse, setXpPulse] = useState<number | null>(null);
  const [stageUp, setStageUp] = useState(false);
  const [walletPulse, setWalletPulse] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cockpitOpen, setCockpitOpen] = useState(false);
  const [howItWorksOpen, setHowItWorksOpen] = useState(false);
  const [overview, setOverview] = useState<OwnerOverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [previousTurn, setPreviousTurn] = useState<CompletedDuelSnapshot | null>(null);
  const [hasPreviousDuel, setHasPreviousDuel] = useState(false);
  const [isRevising, setIsRevising] = useState(false);
  const [priorVerdict, setPriorVerdict] = useState<DuelVerdict | null>(null);
  const [loadingNext, setLoadingNext] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const [nextLoadFailed, setNextLoadFailed] = useState(false);
  const [initialLoadFailed, setInitialLoadFailed] = useState(false);
  const [freePlayMode, setFreePlayMode] = useState(false);
  const nextDuelGenRef = useRef(0);
  const sessionGenRef = useRef(0);
  const submitGenRef = useRef(0);
  const overviewGenRef = useRef(0);
  const initialLoadGenRef = useRef(0);
  const mountedRef = useRef(true);
  const freePlayIntentRef = useRef(false);
  const stashedNextDuelRef = useRef<StashedDuelSnapshot | null>(null);
  const pendingNextRequestIdRef = useRef<{
    sessionGen: number;
    useFreePlay: boolean;
    requestId: string;
  } | null>(null);
  const pendingNextOfferRef = useRef<{
    sessionGen: number;
    ownerGen: number;
    useFreePlay: boolean;
    requestId: string;
    promise: Promise<NextDuelResponse>;
  } | null>(null);
  const lastUserIdRef = useRef<number | null>(null);
  const resolvedAccountRef = useRef<{
    mode: string;
    accessLevel: string;
    userId: number;
  } | null>(null);
  const initialLoadPartialRef = useRef<{
    identityKey: string;
    stateRes: ArenaStateResponse | null;
    duelRes: NextDuelResponse | null;
    dealSlot: string | null;
    requestId: string | null;
  } | null>(null);
  // In-memory backup for deal keys when sessionStorage is blocked in this mount.
  const pendingDealKeysRef = useRef<Map<string, string>>(new Map());
  // The pair that belongs to the stored key, until an open page has drawn it.
  const keyedPairRef = useRef<{ slot: string; duelId: string; requestId?: string } | null>(null);

  const updateStashedNextDuel = useCallback((next: StashedDuelSnapshot | null) => {
    stashedNextDuelRef.current = next;
  }, []);
  const pendingPayoutKeysRef = useRef<Map<string, string>>(new Map());
  const activeDuelIdRef = useRef<string | null>(null);
  const duelStartRef = useRef<number>(Date.now());
  const elapsedMsSoFarRef = useRef<number>(0);

  useEffect(() => {
    activeDuelIdRef.current = duel?.duel_id ?? null;
  }, [duel]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      initialLoadGenRef.current += 1;
    };
  }, []);

  // An effect runs only on a page that is still open and has drawn the pair, so a
  // reply that lands after the page was left never lets go of the key.
  useEffect(() => {
    const keyed = keyedPairRef.current;
    if (!duel || keyed?.duelId !== duel.duel_id) return;
    keyedPairRef.current = null;
    if ((duel.deck?.mode ?? "live_pool") === "live_pool") {
      dropDealKey(keyed.slot, keyed.requestId, pendingDealKeysRef.current);
    }
  }, [duel]);

  const isOwner = Boolean(arena?.is_owner || accessLevel === "owner");

  const loadDuel = useCallback(async (opts?: { freePlay?: boolean }) => {
    if (submitting || undoing) return;
    if (opts?.freePlay === true) {
      freePlayIntentRef.current = true;
    } else if (opts?.freePlay === false) {
      freePlayIntentRef.current = false;
      setFreePlayMode(false);
    }
    const useFreePlay = opts?.freePlay ?? (freePlayMode || freePlayIntentRef.current);
    const gen = ++nextDuelGenRef.current;
    const reqSessionGen = sessionGenRef.current;
    submitGenRef.current += 1;
    setNextLoadFailed(false);
    setError(null);
    if (
      opts?.freePlay !== undefined &&
      pendingNextRequestIdRef.current &&
      pendingNextRequestIdRef.current.useFreePlay !== opts.freePlay
    ) {
      pendingNextRequestIdRef.current = null;
    }
    const stashed = stashedNextDuelRef.current;
    const effectiveUserId =
      typeof userId === "number"
        ? userId
        : typeof arena?.user_id === "number"
          ? arena.user_id
          : lastUserIdRef.current;
    const dealSlot = dealKeySlot(effectiveUserId, useFreePlay);
    if (stashed && Boolean(stashed.freePlay) === useFreePlay) {
      updateStashedNextDuel(null);
      keyedPairRef.current = { slot: dealSlot, duelId: stashed.duel.duel_id };
      setDuel(stashed.duel);
      activeDuelIdRef.current = stashed.duel.duel_id;
      setGuessA(stashed.guessA);
      setGuessB(stashed.guessB);
      setSelectedTags(stashed.selectedTags);
      elapsedMsSoFarRef.current = stashed.elapsedMsSoFar;
      setResult(null);
      setIsRevising(false);
      setPriorVerdict(null);
      setStageUp(false);
      setXpPulse(null);
      setWalletPulse(null);
      setLoadingNext(false);
      duelStartRef.current = Date.now();
      return;
    }
    if (stashed && opts?.freePlay !== undefined && Boolean(stashed.freePlay) !== useFreePlay) {
      updateStashedNextDuel(null);
    }
    setLoadingNext(true);
    let offerPromise: Promise<NextDuelResponse>;
    let offerRef: {
      sessionGen: number;
      ownerGen: number;
      useFreePlay: boolean;
      requestId: string;
      promise: Promise<NextDuelResponse>;
    };
    const pending = pendingNextOfferRef.current;
    if (
      pending &&
      pending.sessionGen === reqSessionGen &&
      pending.useFreePlay === useFreePlay
    ) {
      pending.ownerGen = gen;
      offerRef = pending;
      offerPromise = pending.promise;
    } else {
      let requestId: string;
      const existingReq = pendingNextRequestIdRef.current;
      if (
        existingReq &&
        existingReq.sessionGen === reqSessionGen &&
        existingReq.useFreePlay === useFreePlay
      ) {
        requestId = existingReq.requestId;
      } else {
        requestId = keepDealKey(dealSlot, pendingDealKeysRef.current);
        pendingNextRequestIdRef.current = {
          sessionGen: reqSessionGen,
          useFreePlay,
          requestId,
        };
      }
      const encodedReqId = encodeURIComponent(requestId);
      const nextUrl = useFreePlay
        ? `/api/admin/taste-arena/next-duel?free_play=true&client_request_id=${encodedReqId}`
        : `/api/admin/taste-arena/next-duel?client_request_id=${encodedReqId}`;
      offerPromise = adminFetchJSON<NextDuelResponse>(
        nextUrl,
        secretRef.current,
        { cache: "no-store" },
      );
      offerRef = {
        sessionGen: reqSessionGen,
        ownerGen: gen,
        useFreePlay,
        requestId,
        promise: offerPromise,
      };
      pendingNextOfferRef.current = offerRef;
    }
    try {
      const next = await offerPromise;
      if (offerRef.ownerGen !== gen) return;
      const isCurrentPending = pendingNextOfferRef.current?.promise === offerPromise;
      if (isCurrentPending) {
        pendingNextOfferRef.current = null;
      }
      if (reqSessionGen !== sessionGenRef.current) return;
      if (
        isCurrentPending &&
        pendingNextRequestIdRef.current?.requestId === offerRef.requestId
      ) {
        pendingNextRequestIdRef.current = null;
      }
      const isStopResponse =
        !next.duel_id ||
        next.duel_id.startsWith("stop_") ||
        next.deck?.mode === "wave_complete" ||
        next.deck?.mode === "no_pairs_left" ||
        next.deck?.mode === "practice_exhausted";
      if (gen !== nextDuelGenRef.current) {
        // Back was pressed while /next-duel was in flight (or another Next superseded it).
        // Never overwrite the visible restored duel, but keep an already-registered
        // non-stop offer from this active request so the next Next click shows it.
        if (
          isCurrentPending &&
          !isStopResponse &&
          next.duel_id &&
          next.duel_id !== activeDuelIdRef.current
        ) {
          updateStashedNextDuel({
            duel: next,
            guessA: null,
            guessB: null,
            selectedTags: [],
            elapsedMsSoFar: 0,
            freePlay: useFreePlay,
          });
        }
        return;
      }
      if (!useFreePlay) {
        freePlayIntentRef.current = false;
        setFreePlayMode(false);
        if (opts?.freePlay === false) {
          updateStashedNextDuel(null);
        }
      } else if (!isStopResponse || next.deck?.mode === "practice_exhausted") {
        setFreePlayMode(true);
      }
      if (stashedNextDuelRef.current?.duel.duel_id === next.duel_id) {
        updateStashedNextDuel(null);
      }
      keyedPairRef.current = { slot: dealSlot, duelId: next.duel_id, requestId: offerRef.requestId };
      setDuel(next);
      activeDuelIdRef.current = next.duel_id;
      setGuessA(null);
      setGuessB(null);
      setSelectedTags([]);
      setResult(null);
      setIsRevising(false);
      setPriorVerdict(null);
      setStageUp(false);
      setXpPulse(null);
      setWalletPulse(null);
      elapsedMsSoFarRef.current = 0;
      duelStartRef.current = Date.now();
    } catch (err) {
      if (offerRef.ownerGen !== gen) return;
      if (pendingNextOfferRef.current?.promise === offerPromise) {
        pendingNextOfferRef.current = null;
      }
      if (reqSessionGen !== sessionGenRef.current || gen !== nextDuelGenRef.current) return;
      // Preserve the current duel's submitted state on failure so the user
      // cannot accidentally re-submit empty guesses for an already-graded pair.
      setNextLoadFailed(true);
      setError(err instanceof Error ? err.message : "Could not load the next duel.");
    } finally {
      if (reqSessionGen === sessionGenRef.current && gen === nextDuelGenRef.current) {
        setLoadingNext(false);
      }
    }
  }, [arena?.user_id, freePlayMode, submitting, undoing, updateStashedNextDuel, userId]);

  const resetSessionState = useCallback(() => {
    sessionGenRef.current += 1;
    nextDuelGenRef.current += 1;
    submitGenRef.current += 1;
    overviewGenRef.current += 1;
    initialLoadGenRef.current += 1;
    pendingNextRequestIdRef.current = null;
    pendingNextOfferRef.current = null;
    initialLoadPartialRef.current = null;
    keyedPairRef.current = null;
    activeDuelIdRef.current = null;
    elapsedMsSoFarRef.current = 0;
    freePlayIntentRef.current = false;
    setArena(null);
    setDuel(null);
    setGuessA(null);
    setGuessB(null);
    setSelectedTags([]);
    setResult(null);
    setPreviousTurn(null);
    setHasPreviousDuel(false);
    updateStashedNextDuel(null);
    setIsRevising(false);
    setPriorVerdict(null);
    setNextLoadFailed(false);
    setInitialLoadFailed(false);
    setFreePlayMode(false);
    setLoadingNext(false);
    setUndoing(false);
    setSubmitting(false);
    setXpPulse(null);
    setStageUp(false);
    setWalletPulse(null);
    setCockpitOpen(false);
    setHowItWorksOpen(false);
    setOverview(null);
    setOverviewLoading(false);
    setOverviewError(null);
    setError(null);
  }, [updateStashedNextDuel]);

  const runInitialLoad = useCallback(
    async (opts?: { isRetry?: boolean }) => {
      const reqGen = ++initialLoadGenRef.current;
      const reqIdentity = identityKeyRef.current;
      const existingPartial =
        opts?.isRetry && initialLoadPartialRef.current?.identityKey === reqIdentity
          ? initialLoadPartialRef.current
          : null;
      let stateRes: ArenaStateResponse | null = existingPartial?.stateRes ?? null;
      let duelRes: NextDuelResponse | null = existingPartial?.duelRes ?? null;
      let dealSlot: string | null = existingPartial?.dealSlot ?? null;
      let firstRequestId: string | null = existingPartial?.requestId ?? null;
      let firstErr: unknown = null;

      setLoading(true);
      setInitialLoadFailed(false);
      setError(null);

      try {
        const knownUid =
          typeof userId === "number"
            ? userId
            : typeof stateRes?.user_id === "number"
              ? stateRes.user_id
              : null;

        if (knownUid !== null) {
          // Fast path when grader identity is already known: fetch in parallel,
          // skipping whichever half already succeeded before an in-page retry.
          dealSlot = dealSlot ?? dealKeySlot(knownUid, false);
          firstRequestId =
            firstRequestId ?? keepDealKey(dealSlot, pendingDealKeysRef.current);
          const statePromise = stateRes
            ? Promise.resolve(stateRes)
            : adminFetchJSON<ArenaStateResponse>("/api/admin/taste-arena/state", secretRef.current, {
                cache: "no-store",
              });
          const duelPromise = duelRes
            ? Promise.resolve(duelRes)
            : adminFetchJSON<NextDuelResponse>(
                `/api/admin/taste-arena/next-duel?client_request_id=${encodeURIComponent(firstRequestId)}`,
                secretRef.current,
                { cache: "no-store" },
              );
          const [stateOutcome, duelOutcome] = await Promise.allSettled([
            statePromise,
            duelPromise,
          ]);
          if (!mountedRef.current || reqGen !== initialLoadGenRef.current) return;
          if (stateOutcome.status === "fulfilled") {
            stateRes = stateOutcome.value;
          } else {
            firstErr = stateOutcome.reason;
          }
          if (duelOutcome.status === "fulfilled") {
            duelRes = duelOutcome.value;
          } else if (firstErr === null) {
            firstErr = duelOutcome.reason;
          }
        } else {
          // When auth has not yet supplied userId, resolve /state first so we
          // never deal or strand a wave offer under the shared "unknown" slot.
          if (!stateRes) {
            try {
              stateRes = await adminFetchJSON<ArenaStateResponse>(
                "/api/admin/taste-arena/state",
                secretRef.current,
                { cache: "no-store" },
              );
            } catch (err) {
              if (!mountedRef.current || reqGen !== initialLoadGenRef.current) return;
              firstErr = err;
            }
          }
          if (!mountedRef.current || reqGen !== initialLoadGenRef.current) return;
          if (stateRes) {
            const resolvedUid =
              typeof stateRes.user_id === "number" ? stateRes.user_id : null;
            if (typeof stateRes.user_id === "number") {
              resolvedAccountRef.current = {
                mode: mode ?? "",
                accessLevel: accessLevel ?? "",
                userId: stateRes.user_id,
              };
            }
            if (!duelRes) {
              dealSlot = dealSlot ?? dealKeySlot(resolvedUid, false);
              firstRequestId =
                firstRequestId ?? keepDealKey(dealSlot, pendingDealKeysRef.current);
              try {
                duelRes = await adminFetchJSON<NextDuelResponse>(
                  `/api/admin/taste-arena/next-duel?client_request_id=${encodeURIComponent(firstRequestId)}`,
                  secretRef.current,
                  { cache: "no-store" },
                );
              } catch (err) {
                if (!mountedRef.current || reqGen !== initialLoadGenRef.current) return;
                firstErr = err;
              }
            }
          }
        }

        if (!mountedRef.current || reqGen !== initialLoadGenRef.current) return;
        if (!stateRes || !duelRes) {
          initialLoadPartialRef.current = {
            identityKey: reqIdentity,
            stateRes,
            duelRes,
            dealSlot,
            requestId: firstRequestId,
          };
          if (stateRes) {
            setArena(stateRes);
            setHasPreviousDuel(Boolean(stateRes.has_previous_duel));
          }
          setInitialLoadFailed(true);
          setError(
            firstErr instanceof Error ? firstErr.message : "Could not load Taste Arena.",
          );
          return;
        }

        initialLoadPartialRef.current = null;
        if (
          typeof stateRes.user_id === "number" &&
          lastUserIdRef.current !== null &&
          lastUserIdRef.current !== stateRes.user_id
        ) {
          resetSessionState();
        }
        if (typeof stateRes.user_id === "number") {
          lastUserIdRef.current = stateRes.user_id;
          resolvedAccountRef.current = {
            mode: mode ?? "",
            accessLevel: accessLevel ?? "",
            userId: stateRes.user_id,
          };
        }
        setArena(stateRes);
        setHasPreviousDuel(Boolean(stateRes.has_previous_duel));
        keyedPairRef.current = {
          slot: dealSlot ?? dealKeySlot(stateRes.user_id ?? userId, false),
          duelId: duelRes.duel_id,
          requestId: firstRequestId ?? undefined,
        };
        setDuel(duelRes);
        activeDuelIdRef.current = duelRes.duel_id;
        elapsedMsSoFarRef.current = 0;
        duelStartRef.current = Date.now();
        setInitialLoadFailed(false);
        setError(null);
      } finally {
        if (mountedRef.current && reqGen === initialLoadGenRef.current) {
          setLoading(false);
        }
      }
    },
    [accessLevel, mode, resetSessionState, userId],
  );

  useEffect(() => {
    const resolved = resolvedAccountRef.current;
    // If useAdminAuth().userId simply finished hydrating to the exact userId
    // already resolved by /state for the same mode and role, preserve the
    // active duel and in-flight offer instead of resetting and re-dealing.
    if (
      resolved &&
      typeof userId === "number" &&
      resolved.userId === userId &&
      resolved.mode === (mode ?? "") &&
      resolved.accessLevel === (accessLevel ?? "")
    ) {
      lastUserIdRef.current = userId;
      if (initialLoadPartialRef.current) {
        initialLoadPartialRef.current.identityKey = identityKey;
      }
      return;
    }
    resolvedAccountRef.current = null;
    // Atomically reset ALL session state whenever the signed-in account changes
    // (same-account token refresh keeps identityKey unchanged, so active duels survive).
    resetSessionState();
    lastUserIdRef.current = userId !== undefined && userId !== null ? userId : null;
    void runInitialLoad();
  }, [accessLevel, identityKey, mode, resetSessionState, runInitialLoad, userId]);

  const handleToggleTag = (tag: IssueTag) => {
    setSelectedTags((prev) =>
      prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag],
    );
  };

  const handleSubmitVerdict = useCallback(
    async (verdict: DuelVerdict) => {
      if (!duel || submitting || loadingNext || undoing || (result && !isRevising)) return;
      const targetDuel = duel;
      const targetDuelId = targetDuel.duel_id;
      const sGen = ++submitGenRef.current;
      const isRevisionSubmit = Boolean(
        result && isRevising && previousTurn?.duel.duel_id === targetDuelId,
      );
      // Preserve the original first-play timing on revisions so returning to A
      // after visiting B never contaminates A's attention-check play_ms.
      const playMs = isRevisionSubmit && previousTurn
        ? Math.min(600_000, Math.max(0, previousTurn.playMs))
        : Math.min(
            600_000,
            elapsedMsSoFarRef.current + Math.max(0, Date.now() - duelStartRef.current),
          );
      setSubmitting(true);
      setError(null);
      try {
        const res = await adminFetchJSON<TurnResponse>(
          "/api/admin/taste-arena/turn",
          secretRef.current,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              duel_id: targetDuelId,
              card_a_id: targetDuel.card_a.id,
              card_b_id: targetDuel.card_b.id,
              guess_a: guessA,
              guess_b: guessB,
              verdict,
              issue_tags: selectedTags,
              play_ms: playMs,
            }),
          },
        );
        if (sGen !== submitGenRef.current || targetDuelId !== activeDuelIdRef.current) {
          return;
        }
        const alreadyCountedInUi = Boolean(
          result && previousTurn?.duel.duel_id === targetDuelId,
        );
        const updatedDeck = advanceStagedDeckProgress(
          targetDuel.deck,
          res,
          alreadyCountedInUi,
        );
        const updatedDuel =
          updatedDeck !== targetDuel.deck ? { ...targetDuel, deck: updatedDeck } : targetDuel;
        if (updatedDuel !== targetDuel) {
          setDuel(updatedDuel);
        }
        setResult(res);
        setIsRevising(false);
        setPriorVerdict(verdict);
        setPreviousTurn({
          duel: updatedDuel,
          guessA,
          guessB,
          selectedTags,
          verdict,
          result: res,
          playMs,
        });
        setHasPreviousDuel(true);
        setXpPulse(res.xp_gained !== 0 ? res.xp_gained : null);
        setStageUp(res.stage_up);
        setWalletPulse(res.earned_cents > 0 ? res.earned_cents : null);
        setArena((prev) => ({
          ...(typeof prev?.user_id === "number" ? { user_id: prev.user_id } : {}),
          clover: res.clover_state,
          wallet: res.wallet,
          is_owner: prev?.is_owner ?? false,
          has_previous_duel: true,
        }));
      } catch (err) {
        if (sGen !== submitGenRef.current || targetDuelId !== activeDuelIdRef.current) {
          return;
        }
        // Exclude failed network wait from play_ms on the next retry.
        if (!isRevisionSubmit) {
          elapsedMsSoFarRef.current = playMs;
          duelStartRef.current = Date.now();
        }
        setError(err instanceof Error ? err.message : "Could not save this round.");
      } finally {
        if (sGen === submitGenRef.current) {
          setSubmitting(false);
        }
      }
    },
    [duel, guessA, guessB, isRevising, loadingNext, previousTurn, result, selectedTags, submitting, undoing],
  );

  const handleBack = useCallback(async () => {
    if (submitting || undoing) return;
    const wasLoadingNext = loadingNext;
    // Invalidate any in-flight /next-duel or /turn request so a late response
    // cannot overwrite the restored duel or mix pair 1's guesses onto pair 2.
    nextDuelGenRef.current += 1;
    submitGenRef.current += 1;
    setLoadingNext(false);
    setNextLoadFailed(false);
    setError(null);
    // Case 1: Current duel already submitted — immediately unlock it for 1-click revision
    if (result && duel && previousTurn?.duel.duel_id === duel.duel_id) {
      setIsRevising(true);
      setPriorVerdict(previousTurn.verdict);
      return;
    }
    // Case 2: On a fresh next duel (or cancelled pending Next) — restore previous duel
    if (previousTurn) {
      if (
        duel &&
        !duel.duel_id.startsWith("stop_") &&
        !result &&
        !wasLoadingNext &&
        previousTurn.duel.duel_id !== duel.duel_id
      ) {
        updateStashedNextDuel({
          duel,
          guessA,
          guessB,
          selectedTags,
          elapsedMsSoFar: Math.min(
            600_000,
            elapsedMsSoFarRef.current + Math.max(0, Date.now() - duelStartRef.current),
          ),
          freePlay: freePlayMode,
        });
      }
      setDuel(previousTurn.duel);
      activeDuelIdRef.current = previousTurn.duel.duel_id;
      setGuessA(previousTurn.guessA);
      setGuessB(previousTurn.guessB);
      setSelectedTags(previousTurn.selectedTags);
      setResult(previousTurn.result);
      setPriorVerdict(previousTurn.verdict);
      setIsRevising(true);
      return;
    }
    // Case 3: Fresh page reload with server-side previous duel
    if (hasPreviousDuel) {
      const backGen = nextDuelGenRef.current;
      // Snapshot elapsed play time BEFORE awaiting /undo so server latency is
      // never billed as active play time on the current unplayed duel.
      const elapsedBeforeBack = Math.min(
        600_000,
        elapsedMsSoFarRef.current + Math.max(0, Date.now() - duelStartRef.current),
      );
      setUndoing(true);
      try {
        const restored = await adminFetchJSON<UndoTurnResponse>(
          "/api/admin/taste-arena/undo",
          secretRef.current,
          { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) },
        );
        if (backGen !== nextDuelGenRef.current) return;
        if (duel && !duel.duel_id.startsWith("stop_") && !result && !wasLoadingNext) {
          updateStashedNextDuel({
            duel,
            guessA,
            guessB,
            selectedTags,
            elapsedMsSoFar: elapsedBeforeBack,
            freePlay: freePlayMode,
          });
        }
        const restoredDuel: NextDuelResponse = {
          duel_id: restored.duel_id,
          card_a: restored.card_a,
          card_b: restored.card_b,
        };
        const fallbackClover = arena?.clover;
        const fallbackWallet = arena?.wallet;
        if (fallbackClover && fallbackWallet) {
          const fullResult: TurnResponse = {
            ...restored.result,
            clover_state: fallbackClover,
            wallet: fallbackWallet,
          };
          setDuel(restoredDuel);
          activeDuelIdRef.current = restoredDuel.duel_id;
          setGuessA(restored.guess_a);
          setGuessB(restored.guess_b);
          setSelectedTags(restored.issue_tags || []);
          setResult(fullResult);
          setPriorVerdict(restored.verdict);
          setIsRevising(true);
          setPreviousTurn({
            duel: restoredDuel,
            guessA: restored.guess_a,
            guessB: restored.guess_b,
            selectedTags: restored.issue_tags || [],
            verdict: restored.verdict,
            result: fullResult,
            playMs: typeof restored.play_ms === "number" ? restored.play_ms : 0,
          });
        }
      } catch (err) {
        if (backGen !== nextDuelGenRef.current) return;
        // Exclude failed /undo wait from play_ms on the current unplayed duel.
        elapsedMsSoFarRef.current = elapsedBeforeBack;
        duelStartRef.current = Date.now();
        setError(err instanceof Error ? err.message : "Could not restore the previous duel.");
      } finally {
        if (backGen === nextDuelGenRef.current) {
          setUndoing(false);
        }
      }
    }
  }, [arena, duel, freePlayMode, guessA, guessB, hasPreviousDuel, loadingNext, previousTurn, result, selectedTags, submitting, undoing, updateStashedNextDuel]);

  const loadOwnerOverview = useCallback(async () => {
    const ovGen = ++overviewGenRef.current;
    const reqIdentity = identityKeyRef.current;
    setOverviewLoading(true);
    setOverviewError(null);
    try {
      const res = await adminFetchJSON<OwnerOverviewResponse>(
        "/api/admin/taste-arena/owner/overview",
        secretRef.current,
        { cache: "no-store" },
      );
      if (ovGen !== overviewGenRef.current || reqIdentity !== identityKeyRef.current) return;
      setOverview(res);
    } catch (err) {
      if (ovGen !== overviewGenRef.current || reqIdentity !== identityKeyRef.current) return;
      setOverviewError(err instanceof Error ? err.message : "Could not load overview.");
    } finally {
      if (ovGen === overviewGenRef.current && reqIdentity === identityKeyRef.current) {
        setOverviewLoading(false);
      }
    }
  }, []);

  const handleOpenCockpit = () => {
    setCockpitOpen(true);
    void loadOwnerOverview();
  };

  const handleUpdateRate = async (userIdParam: number, rateCents: number) => {
    const reqIdentity = identityKeyRef.current;
    await adminFetchJSON("/api/admin/taste-arena/owner/helper-rate", secretRef.current, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: userIdParam, rate_cents: rateCents }),
    });
    if (reqIdentity === identityKeyRef.current) {
      await loadOwnerOverview();
    }
  };

  const handleMarkPaid = async (helper: OwnerHelperRow, amountCents: number) => {
    const reqIdentity = identityKeyRef.current;
    const keySlot = `${reqIdentity}:${helper.user_id}`;
    const stored = readStoredKeys(PENDING_PAYOUT_KEYS_STORAGE);
    let idempotencyKey = pendingPayoutKeysRef.current.get(keySlot) ?? stored[keySlot];
    if (!idempotencyKey) {
      idempotencyKey =
        typeof globalThis.crypto?.randomUUID === "function"
          ? `pay-${globalThis.crypto.randomUUID()}`
          : `pay-${helper.user_id}-${amountCents}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    }
    pendingPayoutKeysRef.current.set(keySlot, idempotencyKey);
    stored[keySlot] = idempotencyKey;
    writeStoredKeys(PENDING_PAYOUT_KEYS_STORAGE, stored);

    await adminFetchJSON("/api/admin/taste-arena/owner/mark-paid", secretRef.current, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_id: helper.user_id,
        amount_cents: amountCents,
        note: "Recorded from Taste Arena cockpit",
        idempotency_key: idempotencyKey,
      }),
    });

    // Delete the exact completed key in its identity-scoped slot even if the
    // user switched accounts before the 2xx reply arrived, so returning to
    // account A without remount generates a fresh key for the next payout
    // while account B's disjoint slot remains untouched.
    if (pendingPayoutKeysRef.current.get(keySlot) === idempotencyKey) {
      pendingPayoutKeysRef.current.delete(keySlot);
    }
    const latestStored = readStoredKeys(PENDING_PAYOUT_KEYS_STORAGE);
    if (latestStored[keySlot] === idempotencyKey) {
      delete latestStored[keySlot];
      writeStoredKeys(PENDING_PAYOUT_KEYS_STORAGE, latestStored);
    }
    if (reqIdentity === identityKeyRef.current) {
      await loadOwnerOverview();
    }
  };

  const rateCents = arena?.wallet.rate_cents ?? 0;
  const showWalletPill = Boolean(
    arena && (arena.wallet.rate_cents > 0 || arena.wallet.unpaid_balance_cents > 0),
  );
  const rateLabel = arena ? formatCents(arena.wallet.rate_cents) : "$0.25";

  return (
    <div className="min-h-screen bg-surface-deep px-3 py-5 md:px-6">
      <main className="mx-auto max-w-[1000px] space-y-4">
        {/* Top bar */}
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-semibold text-text-primary">Taste Arena</h1>
              <Link
                href="/grade/label"
                data-testid="classic-inbox-link"
                className="rounded-full border border-surface-border bg-surface-card px-2.5 py-0.5 text-[11px] font-medium text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
              >
                Classic Inbox
              </Link>
              <button
                type="button"
                data-testid="arena-how-it-works-btn"
                aria-expanded={howItWorksOpen}
                aria-controls="arena-how-it-works-panel"
                onClick={() => setHowItWorksOpen((open) => !open)}
                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                  howItWorksOpen
                    ? "border-accent-brand bg-accent-brand/10 text-accent-brand"
                    : "border-surface-border bg-surface-card text-text-secondary hover:border-accent-brand hover:text-text-primary"
                }`}
              >
                How it works
              </button>
            </div>
            <p className="mt-0.5 text-xs text-text-secondary">
              {arena && rateCents === 0 ? (
                "Play both cards, then pick which one belongs higher."
              ) : (
                <>
                  Play both cards, pick which one is better, earn{" "}
                  <span className="font-mono font-semibold text-text-primary tabular-nums">
                    {rateLabel}
                  </span>{" "}
                  a duel.
                </>
              )}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {showWalletPill && arena && (
              <div
                data-testid="wallet-pill"
                className="flex items-center gap-2 rounded-full border border-surface-border bg-surface-card px-3 py-1.5 shadow-card"
              >
                <span className="text-[11px] font-medium text-text-secondary">Wallet</span>
                <span className="font-mono text-xs font-bold text-text-primary tabular-nums">
                  {formatCents(arena.wallet.unpaid_balance_cents)}
                </span>
                {walletPulse ? (
                  <span className="rounded-full bg-accent-live/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-accent-live tabular-nums">
                    +{formatCents(walletPulse)}
                  </span>
                ) : null}
              </div>
            )}

            {isOwner && (
              <button
                type="button"
                data-testid="open-cockpit-btn"
                onClick={handleOpenCockpit}
                className="rounded-full border border-surface-border bg-surface-card px-3.5 py-1.5 text-xs font-semibold text-text-primary shadow-card transition-colors hover:border-accent-brand"
              >
                Impact &amp; Helpers
              </button>
            )}
          </div>
        </header>

        {howItWorksOpen && (
          <section
            id="arena-how-it-works-panel"
            data-testid="arena-how-it-works-panel"
            aria-label="How Taste Arena works"
            className="rounded-card border border-surface-border bg-surface-card p-4 shadow-card"
          >
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-text-primary">How Taste Arena works</h2>
              <button
                type="button"
                data-testid="arena-how-it-works-close"
                onClick={() => setHowItWorksOpen(false)}
                className="rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-[11px] font-medium text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
              >
                Got it
              </button>
            </div>
            <ol className="mt-3 space-y-2.5 text-xs leading-relaxed text-text-secondary">
              <li className="flex items-start gap-2.5">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent-brand/10 font-mono text-[11px] font-bold text-accent-brand">
                  1
                </span>
                <span>
                  <strong className="font-semibold text-text-primary">Play both cards first:</strong>{" "}
                  Lock in your real guess on Card A and Card B so you feel whether each card is fun, clear, or too obvious before judging.
                </span>
              </li>
              <li className="flex items-start gap-2.5">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent-brand/10 font-mono text-[11px] font-bold text-accent-brand">
                  2
                </span>
                <span>
                  <strong className="font-semibold text-text-primary">Pick which card belongs higher:</strong>{" "}
                  Choose <strong className="font-semibold text-text-primary">Card A</strong>,{" "}
                  <strong className="font-semibold text-text-primary">Card B</strong>,{" "}
                  <strong className="font-semibold text-text-primary">Both were great</strong>, or{" "}
                  <strong className="font-semibold text-text-primary">Skip both</strong> (plus optional quick flags). Winning cards promote into Discover, Rodeo, and Daily; duds get filtered out.
                </span>
              </li>
              <li className="flex items-start gap-2.5">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-accent-brand/10 font-mono text-[11px] font-bold text-accent-brand">
                  3
                </span>
                <span>
                  <strong className="font-semibold text-text-primary">Waves, Live Practice &amp; Rewards:</strong>{" "}
                  <strong className="font-semibold text-text-primary">Staged waves</strong> are finite blind{" "}
                  <span className="font-mono tabular-nums">100</span>-card sets. Once a wave finishes,{" "}
                  <strong className="font-semibold text-text-primary">Practice on live markets</strong>{" "}
                  deals fresh live pairs while the next wave is prepared. Helpers earn per duel in their wallet, and every round grows your Oracle companion.
                </span>
              </li>
            </ol>
          </section>
        )}

        {/* Clover companion */}
        {arena?.clover && (
          <CloverCompanion
            clover={arena.clover}
            xpGainPulse={xpPulse}
            stageUp={stageUp}
          />
        )}

        {/* Deck progress / open practice indicator */}
        {duel?.deck?.mode === "staged_wave" &&
          typeof (duel.deck.answered_cards ?? duel.deck.completed_cards) === "number" &&
          typeof duel.deck.total_cards === "number" &&
          duel.deck.total_cards > 0 && (() => {
            const answered = duel.deck.answered_cards ?? duel.deck.completed_cards ?? 0;
            const total = duel.deck.total_cards;
            const unpaired = duel.deck.unpaired_cards ?? 0;
            const offeredUnanswered = duel.deck.offered_unanswered_cards ?? 0;
            return (
              <div
                data-testid="arena-wave-progress"
                className="rounded-card border border-surface-border bg-surface-card px-4 py-3 shadow-card"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-semibold text-text-primary">{duel.deck.batch_label}</span>
                  <span className="font-mono text-[11px] font-semibold text-text-secondary tabular-nums">
                    {answered} of {total} answered
                    {typeof duel.deck.remaining_cards === "number"
                      ? ` · ${duel.deck.remaining_cards} pairable`
                      : ""}
                    {unpaired > 0 ? ` · ${unpaired} unpaired` : ""}
                    {offeredUnanswered > 0
                      ? ` · ${offeredUnanswered} unanswered offer${offeredUnanswered === 1 ? "" : "s"}`
                      : ""}
                  </span>
                </div>
                <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-surface-elevated">
                  <div
                    className="h-full rounded-full bg-accent-brand transition-all ease-out"
                    style={{
                      width: `${Math.min(
                        100,
                        Math.max(4, Math.round((answered / total) * 100)),
                      )}%`,
                      transitionDuration: "300ms",
                    }}
                  />
                </div>
              </div>
            );
          })()}

        {duel?.deck?.mode === "live_pool" && (
          <div className="flex items-center">
            <span
              data-testid="arena-open-practice-pill"
              className="inline-flex items-center rounded-full border border-surface-border bg-surface-card px-3 py-1 text-[11px] font-semibold text-text-secondary"
            >
              Open Practice · Live Markets
            </span>
          </div>
        )}

        {error && (
          <div
            data-testid="arena-error-banner"
            className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-accent-danger/30 bg-accent-danger/10 px-4 py-3 text-sm text-accent-danger"
          >
            <span>{error}</span>
            {initialLoadFailed && !loading && !duel && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-testid="initial-load-retry-btn"
                  onClick={() => void runInitialLoad({ isRetry: true })}
                  className="rounded-full bg-accent-brand px-3.5 py-1.5 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90"
                >
                  Try again
                </button>
                <Link
                  href="/grade/label"
                  className="rounded-full border border-surface-border bg-surface-card px-3 py-1.5 text-xs font-semibold text-text-primary transition-colors hover:border-accent-brand"
                >
                  Classic Inbox
                </Link>
              </div>
            )}
          </div>
        )}

        {loading ? (
          <div className="rounded-card border border-surface-border bg-surface-card p-8 text-center text-sm text-text-muted">
            Dealing your next duel…
          </div>
        ) : duel?.deck?.mode === "practice_exhausted" ||
          (duel?.deck?.no_pairs_available && freePlayMode) ? (
          <div
            data-testid="arena-practice-exhausted"
            className="rounded-card border border-surface-border bg-surface-card p-6 text-center shadow-card"
          >
            <p className="text-base font-semibold text-text-primary">
              No eligible live market pairs left right now
            </p>
            <p className="mt-1 text-sm text-text-secondary">
              No fresh pair was found among the markets checked. Check again as new markets arrive.
            </p>
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              <button
                type="button"
                data-testid="practice-retry-btn"
                onClick={() => void loadDuel({ freePlay: true })}
                className="rounded-full bg-accent-brand px-4 py-2 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90"
              >
                Check again
              </button>
              <Link
                href="/grade/label"
                className="rounded-full border border-surface-border bg-surface-elevated px-4 py-2 text-xs font-semibold text-text-primary transition-colors hover:border-accent-brand"
              >
                Open Classic Inbox
              </Link>
              {(previousTurn || hasPreviousDuel) && (
                <button
                  type="button"
                  data-testid="practice-exhausted-back-btn"
                  onClick={() => void handleBack()}
                  className="rounded-full border border-surface-border bg-surface-card px-4 py-2 text-xs font-semibold text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
                >
                  Back
                </button>
              )}
            </div>
          </div>
        ) : duel?.deck?.wave_complete && !freePlayMode ? (
          <div
            data-testid="arena-wave-complete"
            className="rounded-card border border-surface-border bg-surface-card p-6 text-center shadow-card"
          >
            <p className="text-base font-semibold text-text-primary">
              {duel.deck.wave_label ?? "Wave"} complete!
            </p>
            <p className="mt-1 text-sm text-text-secondary">
              {typeof duel.deck.total_cards === "number"
                ? `You answered all ${duel.deck.total_cards} staged cards in this wave.`
                : "You answered every staged card in this wave."}
            </p>
            <p className="mt-1.5 text-xs text-text-secondary">
              Tap Check for new wave to look for the next staged wave — or practice on live markets in the meantime.
            </p>
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              <button
                type="button"
                data-testid="wave-complete-check-new-btn"
                disabled={loadingNext}
                onClick={() => void loadDuel({ freePlay: false })}
                className="rounded-full bg-accent-brand px-4 py-2 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                {loadingNext ? "Checking…" : "Check for new wave"}
              </button>
              <button
                type="button"
                data-testid="practice-live-markets-btn"
                disabled={loadingNext}
                onClick={() => void loadDuel({ freePlay: true })}
                className="rounded-full border border-surface-border bg-surface-elevated px-4 py-2 text-xs font-semibold text-text-primary transition-colors hover:border-accent-brand disabled:opacity-50"
              >
                Practice on live markets
              </button>
              <Link
                href="/grade/label"
                className="rounded-full border border-surface-border bg-surface-card px-4 py-2 text-xs font-semibold text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
              >
                Open Classic Inbox
              </Link>
              {(previousTurn || hasPreviousDuel) && (
                <button
                  type="button"
                  data-testid="wave-complete-back-btn"
                  onClick={() => void handleBack()}
                  className="rounded-full border border-surface-border bg-surface-card px-4 py-2 text-xs font-semibold text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
                >
                  Back
                </button>
              )}
            </div>
          </div>
        ) : (duel?.deck?.mode === "no_pairs_left" || duel?.deck?.no_pairs_available) && !freePlayMode ? (() => {
          const answered = duel.deck.answered_cards ?? duel.deck.completed_cards ?? 0;
          const total = duel.deck.total_cards ?? 0;
          const unpaired = duel.deck.unpaired_cards ?? 0;
          const offeredUnanswered = duel.deck.offered_unanswered_cards ?? 0;
          return (
            <div
              data-testid="arena-no-pairs-left"
              className="rounded-card border border-surface-border bg-surface-card p-6 text-center shadow-card"
            >
              <p className="text-base font-semibold text-text-primary">
                No compatible pairs left in {duel.deck.wave_label ?? "this wave"}
              </p>
              <p className="mt-1 text-sm text-text-secondary">
                {answered} of {total} cards answered.
              </p>
              {(unpaired > 0 || offeredUnanswered > 0) && (
                <p className="mt-1 text-xs text-text-muted">
                  {unpaired > 0
                    ? `${unpaired} ${unpaired === 1 ? "card" : "cards"} left without a partner — finish single cards in Classic Inbox.`
                    : null}
                  {unpaired > 0 && offeredUnanswered > 0 ? " " : null}
                  {offeredUnanswered > 0
                    ? `${offeredUnanswered} ${offeredUnanswered === 1 ? "card" : "cards"} previously offered without a saved answer (may not have reached your screen).`
                    : null}
                </p>
              )}
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                <Link
                  href="/grade/label"
                  className="rounded-full bg-accent-brand px-4 py-2 text-xs font-semibold text-text-inverse transition-opacity hover:opacity-90"
                >
                  Open Classic Inbox
                </Link>
                <button
                  type="button"
                  data-testid="practice-live-markets-btn"
                  onClick={() => void loadDuel({ freePlay: true })}
                  className="rounded-full border border-surface-border bg-surface-elevated px-4 py-2 text-xs font-semibold text-text-primary transition-colors hover:border-accent-brand"
                >
                  Practice on live markets
                </button>
                {(previousTurn || hasPreviousDuel) && (
                  <button
                    type="button"
                    data-testid="no-pairs-back-btn"
                    onClick={() => void handleBack()}
                    className="rounded-full border border-surface-border bg-surface-card px-4 py-2 text-xs font-semibold text-text-secondary transition-colors hover:border-accent-brand hover:text-text-primary"
                  >
                    Back
                  </button>
                )}
              </div>
            </div>
          );
        })() : duel && !duel.duel_id.startsWith("stop_") ? (
          <TasteArenaDuel
            duelId={duel.duel_id}
            cardA={duel.card_a}
            cardB={duel.card_b}
            guessA={guessA}
            guessB={guessB}
            selectedTags={selectedTags}
            result={result}
            submitting={submitting}
            loadingNext={loadingNext}
            undoing={undoing}
            nextLoadFailed={nextLoadFailed}
            hotkeysDisabled={cockpitOpen}
            canGoBack={Boolean(previousTurn || hasPreviousDuel) && !isRevising}
            isRevising={isRevising}
            priorVerdict={priorVerdict}
            onGuessA={(v) => {
              if (!loadingNext && !submitting && !undoing) setGuessA(v);
            }}
            onGuessB={(v) => {
              if (!loadingNext && !submitting && !undoing) setGuessB(v);
            }}
            onToggleTag={(t) => {
              if (!loadingNext && !submitting && !undoing) handleToggleTag(t);
            }}
            onSubmitVerdict={(v) => void handleSubmitVerdict(v)}
            onNextDuel={() => void loadDuel()}
            onBack={() => void handleBack()}
          />
        ) : null}

        <OwnerArenaCockpit
          key={identityKey}
          open={cockpitOpen}
          overview={overview}
          loading={overviewLoading}
          error={overviewError}
          onClose={() => setCockpitOpen(false)}
          onUpdateRate={handleUpdateRate}
          onMarkPaid={handleMarkPaid}
        />
      </main>
    </div>
  );
}
