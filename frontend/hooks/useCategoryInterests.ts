"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { useAuthContext } from "@/components/AuthProvider";
import { fetchUserPreferences, updateSportAffinities as sendLevels } from "@/lib/api";
import { resolveScope, type ClientScope } from "@/lib/clientPrincipal";
import { bucketKeyFor, reconcileLegacyBucket, browserStore } from "@/lib/principalStorage";
import {
  INTERESTS_POLICY,
  parseInterests,
  serializeInterests,
  type Interests,
} from "@/lib/categoryInterests";
import { clearFeedRestore } from "@/lib/discover/feedRestore";
import { clearFirstDeck } from "@/lib/discover/firstDeck";
import { createPrincipalDebouncer } from "@/lib/principalDebounce";
import { saveToAccount } from "@/lib/accountSaveNotice";

const SAVE_DEBOUNCE_MS = 2000;

/**
 * Interest levels — More (1.0), Normal (0.3), Less (0.1 / legacy 0), Hide (-1.0).
 * Thumbs up/down step between Less, Normal, and More (never auto-hiding).
 */
export const INTEREST_LEVELS = [-1.0, 0.1, 0.3, 1.0] as const;

export function stepUp(current: number): number {
  if (current < 0) return 0.1;
  if (current >= 0.8) return 1.0;
  if (current >= 0.2) return 1.0;
  if (current > 0.05) return 0.3;
  return 0.3;
}

export function stepDown(current: number): number {
  if (current < 0) return -1.0;
  if (current >= 0.8) return 0.3;
  if (current >= 0.2) return 0.1;
  return 0.1;
}

export function getLevelLabel(value: number): string {
  if (value < 0) return "Hide";
  if (value >= 0.8) return "More";
  if (value >= 0.2) return "Normal";
  return "Less";
}

/**
 * The label for a category the reader may never have touched (#2586).
 *
 * `undefined` means no choice has been recorded yet. Legacy `0` ("Nah") maps
 * to `"Less"` (rank-only, never auto-upgraded to `"Hide"`), while explicit
 * `-1.0` reads `"Hide"`. Pass `interests[key]` without coercing `undefined`.
 */
export const UNSET_INTEREST_LABEL = "Not set";

export function getInterestLabel(value: number | undefined): string {
  if (value === undefined) return UNSET_INTEREST_LABEL;
  return getLevelLabel(value);
}

/**
 * Whether one option of the four-level selector is the reader's current pick.
 *
 * Normalizes legacy `0` ("Nah") into `0.1` ("Less") so choosing Less stays
 * consistent across stored legacy profiles. An untouched category (`undefined`)
 * highlights nothing.
 */
export function isChosenLevel(value: number | undefined, option: number): boolean {
  if (value === undefined) return false;
  const normalized = value === 0 ? 0.1 : value;
  return Math.abs(normalized - option) < 0.05;
}

/**
 * Hook for reading/writing category interests.
 * Auth'd users: reads/writes via API (sport affinities).
 * Anonymous users: reads/writes via the device's anonymous bucket.
 *
 * Account boundary (UX-P017 / #1496): state is bound to the owner it was loaded
 * for, and the debounced server save is cancelled the moment the owner changes.
 * Before this, a 2s save holding account A's map fired after a switch to B and
 * was written to B with B's token — a durable cross-account write, not a stale
 * read.
 */
interface OwnedInterests {
  bucket: string | null;
  interests: Interests;
}

/**
 * The list that is on its way to the account (#16633). A page that opens now starts from it: the
 * account still answers with the list it replaces, and that page's next save would put it back.
 */
let onItsWay: OwnedInterests | null = null;

function saveLevels(list: OwnedInterests): Promise<void> {
  const save = sendLevels(list.interests);
  const settled = () => {
    if (onItsWay === list) onItsWay = null;
  };
  onItsWay = list;
  save.then(settled, settled);
  return save;
}

export function useCategoryInterests() {
  const { isAuthenticated, isLoading: authLoading, user } = useAuthContext();
  const uid = user?.uid ?? null;

  const scope = useMemo<ClientScope>(
    () => resolveScope({ isLoading: authLoading, isAuthenticated, uid }),
    [authLoading, isAuthenticated, uid]
  );
  const bucket = bucketKeyFor(INTERESTS_POLICY, scope);

  // Interests carry the owner they belong to, so the render between an account
  // change and the reload effect shows nothing rather than the previous account.
  const [state, setState] = useState<OwnedInterests>({ bucket: null, interests: {} });
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);

  const retryLoad = useCallback(() => {
    setReloadNonce((n) => n + 1);
  }, []);

  const debouncerRef = useRef(createPrincipalDebouncer<Interests>(SAVE_DEBOUNCE_MS));

  // A synchronous mirror of `state`. Two thumb clicks in the same tick must
  // compose, and reading React state directly would give the pre-click value
  // for the second one. Every write goes through `publish` so the two cannot
  // drift.
  const stateRef = useRef<OwnedInterests>(state);
  const publish = useCallback((next: OwnedInterests) => {
    stateRef.current = next;
    setState(next);
  }, []);

  const interests = state.bucket === bucket && bucket !== null ? state.interests : {};

  // Cancel any save that no longer belongs to the current owner. This runs on
  // every identity change, which is the account-switch guard. Navigating away
  // mid-debounce sends the save at once: the last tap is a choice too (#16633).
  useEffect(() => {
    const debouncer = debouncerRef.current;
    debouncer.retarget(scope.kind === "principal" ? scope.principal : null);
  }, [scope]);

  useEffect(() => {
    const debouncer = debouncerRef.current;
    return () => debouncer.flush();
  }, []);

  // Load for the current owner.
  useEffect(() => {
    if (scope.kind === "pending") {
      publish({ bucket: null, interests: {} });
      setLoadError(false);
      setIsLoading(true);
      return;
    }

    const store = browserStore();
    if (store) reconcileLegacyBucket(INTERESTS_POLICY, scope, store);

    const key = bucketKeyFor(INTERESTS_POLICY, scope);
    if (!key) return;

    if (scope.kind === "anonymous") {
      publish({ bucket: key, interests: parseInterests(store?.getItem(key) ?? null) });
      setLoadError(false);
      setIsLoading(false);
      return;
    }

    if (onItsWay?.bucket === key) {
      publish(onItsWay);
      setLoadError(false);
      setIsLoading(false);
      return;
    }

    let cancelled = false;
    setLoadError(false);
    setIsLoading(true);

    fetchUserPreferences()
      .then((prefs) => {
        // A response that resolved after the account changed must not paint.
        if (cancelled) return;
        publish({ bucket: key, interests: (prefs.sport_affinities as Interests) || {} });
        setLoadError(false);
        setIsLoading(false);
      })
      .catch(() => {
        if (cancelled) return;
        setLoadError(true);
        setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [scope, reloadNonce, publish]);

  const setInterest = useCallback(
    (category: string, value: number): boolean => {
      // #14655: never build a server PUT from `{}` after a failed preferences
      // read — PUT replaces `sport_affinities` wholesale and would erase saved interests.
      if (!bucket) return false;
      if (scope.kind === "principal" && (loadError || isLoading || stateRef.current.bucket !== bucket)) {
        return false;
      }

      const current = stateRef.current.bucket === bucket ? stateRef.current.interests : {};
      const updated = { ...current, [category]: value };
      const updateSportAffinities = (levels: Interests) => saveLevels({ bucket, interests: levels });
      publish({ bucket, interests: updated });
      clearFeedRestore();
      clearFirstDeck();

      if (scope.kind === "principal") {
        // Each save sends the whole map, so the latest one stands for all of them.
        const save = (payload: Interests) =>
          void saveToAccount({
            kind: "interest",
            key: "all",
            owner: scope.principal,
            send: () => updateSportAffinities(payload),
          });
        if (value < 0) {
          // Explicit Hide saves right away so tapping Discover immediately
          // after never loses the Hide to an unmount-cancelled debounce.
          debouncerRef.current.cancel();
          save(updated);
        } else {
          // Debounce server saves to batch rapid thumb clicks. The save is owned
          // by this principal; if the account changes before it fires, the
          // `retarget` effect above drops it before it is ever dispatched.
          debouncerRef.current.schedule(scope.principal, updated, save);
        }
      } else {
        browserStore()?.setItem(bucket, serializeInterests(updated));
      }
      return true;
    },
    [bucket, scope, loadError, isLoading, publish]
  );

  return { interests, setInterest, isLoading, loadError, retryLoad };
}
