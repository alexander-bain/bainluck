/**
 * The shared implementation behind `usePinnedEvents` and `usePinnedFutures`
 * (UX-P017 / #1496).
 *
 * These two hooks were byte-identical apart from a storage key, a response
 * field and the string `'event'` / `'future'` — which is why #1496's P1
 * cross-account write existed twice and had to be fixed twice. It lives in one
 * place now so the account boundary has exactly one implementation to get right.
 *
 * What changed, beyond deduplication:
 *
 *   • The cache is partitioned by owner. `bainluck_pinnedEvents` was device
 *     global, so account B mounted, painted account A's ids, and then merged
 *     every A-only id into B's SERVER pins.
 *   • The merge input is the anonymous bucket only, consumed at most once. A
 *     signed-in account's cache is never migration input.
 *   • State is bound to the bucket it was loaded from, so a bucket change cannot
 *     flush the previous owner's ids into the new owner's storage during the
 *     render between the two effects.
 *   • Every server dispatch re-checks that its identity is still current, since
 *     the API client's auth-token getter is module-global and moves the instant
 *     the account does.
 */

"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { useAuthContext } from "@/components/AuthProvider";
import { fetchUserPins, addPin, removePin } from "@/lib/api";
import { resolveScope, type ClientScope } from "@/lib/clientPrincipal";
import {
  bucketKeyFor,
  reconcileLegacyBucket,
  pendingAnonymousMigration,
  completeAnonymousMigration,
  browserStore,
  type BucketPolicy,
} from "@/lib/principalStorage";
import { parseIds, serializeIds, mergeForMigration } from "@/lib/pinnedIds";
import { trackPinItem } from "@/lib/analytics/followPin";
import { notifyAnonymousFirstPin } from "@/lib/accountPitchMoments";
import { recordFirstFollowOnce } from "@/lib/funnelCount";
import { saveToAccount } from "@/lib/accountSaveNotice";

export interface UsePinnedIdsResult {
  /** Array of pinned ids for the CURRENT owner (empty while identity resolves) */
  pinnedIds: number[];
  isPinned: (id: number) => boolean;
  togglePin: (id: number) => void;
  /** Pin (no-op if already pinned, at max, or identity is unresolved) */
  pin: (id: number) => boolean;
  unpin: (id: number) => void;
  clearAll: () => void;
  isMaxReached: boolean;
}

/**
 * State carries the bucket it belongs to. Reading `ids` only when the bucket
 * still matches is the same guard `dataForPrincipal` applies to fetched bodies:
 * a value never outlives the identity it was loaded for, not even for the one
 * render between an owner change and the reload effect.
 */
interface BucketState {
  bucket: string | null;
  ids: number[];
}

const EMPTY: number[] = [];
/** Minimum gap between server pin re-syncs triggered by tab visibility/focus. */
export const PIN_RESYNC_MIN_INTERVAL_MS = 15_000;

export function usePinnedIds(
  policy: BucketPolicy,
  pinType: "event" | "future",
  serverField: "events" | "futures",
  max: number
): UsePinnedIdsResult {
  const { isAuthenticated, isLoading: authLoading, user } = useAuthContext();
  const uid = user?.uid ?? null;

  const scope = useMemo<ClientScope>(
    () => resolveScope({ isLoading: authLoading, isAuthenticated, uid }),
    [authLoading, isAuthenticated, uid]
  );
  const bucket = bucketKeyFor(policy, scope);

  const [state, setState] = useState<BucketState>({ bucket: null, ids: [] });
  const activeBucketRef = useRef<string | null>(null);
  const activePrincipalRef = useRef<string | null>(null);
  const inFlightMutationsRef = useRef<Map<string, number>>(new Map());
  const lastSyncAtRef = useRef<Map<string, number>>(new Map());

  activeBucketRef.current = scope.kind === "principal" ? bucket : null;
  activePrincipalRef.current = scope.kind === "principal" ? scope.principal : null;

  const trackMutation = useCallback(async <T,>(key: string, fn: () => Promise<T>): Promise<T> => {
    inFlightMutationsRef.current.set(key, (inFlightMutationsRef.current.get(key) ?? 0) + 1);
    try {
      return await fn();
    } finally {
      const next = (inFlightMutationsRef.current.get(key) ?? 1) - 1;
      if (next <= 0) inFlightMutationsRef.current.delete(key);
      else inFlightMutationsRef.current.set(key, next);
    }
  }, []);

  // Only this owner's ids are ever visible. A stale bucket reads as empty
  // rather than as the previous account's pins.
  const pinnedIds = state.bucket === bucket && bucket !== null ? state.ids : EMPTY;

  // Storage failures must never reach React — see `safeStore`.
  const store = useMemo(() => browserStore(), []);

  // Load whenever the owner changes (mount, sign-in, A→B, sign-out).
  useEffect(() => {
    if (!store) return;
    if (scope.kind === "pending") {
      setState({ bucket: null, ids: [] });
      return;
    }

    reconcileLegacyBucket(policy, scope, store);

    const key = bucketKeyFor(policy, scope);
    if (!key) return;
    setState({ bucket: key, ids: parseIds(store.getItem(key)) });
  }, [scope, policy, store]);

  // Signed in: the server is authoritative. Merge the device's ANONYMOUS pins
  // in once, then adopt the server set.
  useEffect(() => {
    if (!store) return;
    if (scope.kind !== "principal") return;

    const key = bucketKeyFor(policy, scope);
    if (!key) return;
    const principal = scope.principal;

    let cancelled = false;
    lastSyncAtRef.current.set(key, Date.now());

    (async () => {
      try {
        const serverPins = await fetchUserPins();
        if (cancelled || activeBucketRef.current !== key || activePrincipalRef.current !== principal) return;

        const serverIds = serverPins[serverField] ?? [];
        const migrateRaw = pendingAnonymousMigration(policy, store);
        const migrateIds = parseIds(migrateRaw);

        const { merged, toPush } = mergeForMigration(serverIds, migrateIds, max);

        // Do not overwrite an optimistic pin/unpin mutation that started while this read was in flight.
        if ((inFlightMutationsRef.current.get(key) ?? 0) === 0) {
          setState({ bucket: key, ids: merged });
          store.setItem(key, serializeIds(merged));
        }

        let allPushed = true;
        for (const id of toPush) {
          // Re-check before EVERY dispatch: the auth-token getter is global, so
          // a request started after the account changed would be written to the
          // new account. Cancel-before-dispatch is the only real guard.
          if (cancelled || activePrincipalRef.current !== principal) return;
          try {
            await trackMutation(key, () => addPin(pinType, id));
          } catch {
            allPushed = false;
          }
        }

        // Mark consumed only on a fully successful merge, so a failed push
        // retries on the next mount instead of silently dropping the pins.
        if (!cancelled && activePrincipalRef.current === principal && migrateIds.length > 0 && allPushed) {
          completeAnonymousMigration(policy, store);
        }
      } catch {
        // Offline or a failed fetch: keep whatever the local bucket loaded.
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [scope, policy, store, serverField, pinType, max, trackMutation]);

  // Cross-device sync: re-fetch server pins when a signed-in user returns to
  // this tab (`visibilitychange` -> visible) or focuses the window.
  useEffect(() => {
    if (!store || scope.kind !== "principal") return;

    const key = bucketKeyFor(policy, scope);
    if (!key) return;
    const principal = scope.principal;

    let cancelled = false;
    let resyncInFlight = false;

    const resyncIfDue = () => {
      if (cancelled || resyncInFlight) return;
      if (activeBucketRef.current !== key || activePrincipalRef.current !== principal) return;
      if ((inFlightMutationsRef.current.get(key) ?? 0) > 0) return;
      if (pendingAnonymousMigration(policy, store)) return;
      const now = Date.now();
      const last = lastSyncAtRef.current.get(key) ?? 0;
      if (now - last < PIN_RESYNC_MIN_INTERVAL_MS) return;

      lastSyncAtRef.current.set(key, now);
      resyncInFlight = true;
      void (async () => {
        try {
          const serverPins = await fetchUserPins();
          if (cancelled) return;
          if (activeBucketRef.current !== key || activePrincipalRef.current !== principal) return;
          if ((inFlightMutationsRef.current.get(key) ?? 0) > 0) return;
          const serverIds = serverPins[serverField] ?? [];
          setState({ bucket: key, ids: serverIds });
          store.setItem(key, serializeIds(serverIds));
        } catch {
          // Offline or transient error: keep current bucket state.
        } finally {
          resyncInFlight = false;
        }
      })();
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        resyncIfDue();
      }
    };
    const handleFocus = () => {
      resyncIfDue();
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    window.addEventListener("focus", handleFocus);
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      window.removeEventListener("focus", handleFocus);
    };
  }, [scope, policy, store, serverField]);

  // Cross-tab sync, scoped to THIS owner's bucket.
  useEffect(() => {
    if (!store || !bucket) return;

    const handleStorageChange = (e: StorageEvent) => {
      if (e.key !== bucket) return;
      setState({ bucket, ids: parseIds(e.newValue) });
    };

    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, [bucket, store]);

  /** Apply a local change and persist it to the owner's bucket. */
  const commit = useCallback(
    (next: (current: number[]) => number[]) => {
      if (!bucket) return;
      setState((prev) => {
        const current = prev.bucket === bucket ? prev.ids : [];
        const ids = next(current);
        if (store) store.setItem(bucket, serializeIds(ids));
        return { bucket, ids };
      });
    },
    [bucket, store]
  );

  const isPinned = useCallback((id: number): boolean => pinnedIds.includes(id), [pinnedIds]);

  const pin = useCallback(
    (id: number): boolean => {
      // No stable owner yet — refuse rather than write into the wrong bucket.
      if (!bucket) return false;
      if (pinnedIds.includes(id)) return false;
      if (pinnedIds.length >= max) return false;

      commit((current) => [...current, id]);
      recordFirstFollowOnce();
      trackPinItem({
        item_type: pinType,
        action: "pin",
      });

      if (scope.kind === "principal") {
        void saveToAccount({
          kind: "pin",
          key: `${pinType}:${id}`,
          owner: scope.principal,
          send: () => trackMutation(bucket, () => addPin(pinType, id)),
        });
      } else if (scope.kind === "anonymous") {
        notifyAnonymousFirstPin(pinType);
      }
      return true;
    },
    [bucket, pinnedIds, max, commit, scope, pinType, trackMutation]
  );

  const unpin = useCallback(
    (id: number): void => {
      if (!bucket) return;
      const wasPinned = pinnedIds.includes(id);
      commit((current) => current.filter((existing) => existing !== id));
      if (wasPinned) {
        trackPinItem({
          item_type: pinType,
          action: "unpin",
        });
      }

      if (scope.kind === "principal") {
        void saveToAccount({
          kind: "pin",
          key: `${pinType}:${id}`,
          owner: scope.principal,
          send: () => trackMutation(bucket, () => removePin(pinType, id)),
        });
      }
    },
    [bucket, pinnedIds, commit, scope, pinType, trackMutation]
  );

  const togglePin = useCallback(
    (id: number): void => {
      if (pinnedIds.includes(id)) unpin(id);
      else pin(id);
    },
    [pinnedIds, pin, unpin]
  );

  const clearAll = useCallback((): void => {
    if (!bucket) return;
    if (scope.kind === "principal") {
      for (const id of pinnedIds) {
        void saveToAccount({
          kind: "pin",
          key: `${pinType}:${id}`,
          owner: scope.principal,
          send: () => trackMutation(bucket, () => removePin(pinType, id)),
        });
      }
    }
    commit(() => []);
  }, [bucket, scope, pinnedIds, commit, pinType, trackMutation]);

  return {
    pinnedIds,
    isPinned,
    togglePin,
    pin,
    unpin,
    clearAll,
    isMaxReached: pinnedIds.length >= max,
  };
}
