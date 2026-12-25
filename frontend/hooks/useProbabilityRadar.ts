"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  fetchProbabilityRadar,
  refreshProbabilityRadar,
  RADAR_LOAD_FAILED,
  type ProbabilityRadar,
} from "@/lib/probabilityRadar";

/**
 * The signed-in person's Probability Radar (#16662).
 *
 * Reads it, and when the read says an edition has been earned (or its report is
 * still owed), asks the server once to add it. Nothing is worked out here.
 *
 * - `signed_out`: nobody to show a radar to. The caller draws nothing.
 * - `error`: the radar could not be read. Never drawn as an empty radar.
 * - `unlockedNow`: the edition that was added while this page was open, so the
 *   page can say so. Null when the newest edition was already there.
 */
export type RadarState =
  | { status: "signed_out" }
  | { status: "loading" }
  | { status: "error"; message: string; retry: () => void }
  | { status: "ready"; radar: ProbabilityRadar; unlockedNow: number | null };

/** Whose radar to read, and how to prove it is them. */
export interface RadarAccount {
  /**
   * Any stable name for the signed-in account. It only tells accounts apart on this
   * page and is never sent: the token says who is asking. Null when nobody is signed in.
   */
  uid: string | null;
  getToken?: (() => Promise<string | null>) | null;
  /** The sign-in is still being restored: say "loading", not "signed out". */
  loading?: boolean;
}

interface RadarOptions {
  refreshKey?: string | number | null;
}

/** The radar of whoever is signed in on this page, read from the page's auth context. */
export function useProbabilityRadar(options: RadarOptions = {}): RadarState {
  const auth = useOptionalAuthContext();
  return useProbabilityRadarFor(
    {
      uid: auth?.isAuthenticated ? (auth.user?.uid ?? null) : null,
      getToken: auth?.getToken,
      loading: Boolean(auth?.isLoading),
    },
    options,
  );
}

/** The same, for a page that already holds the signed-in account itself. */
export function useProbabilityRadarFor(account: RadarAccount, options: RadarOptions = {}): RadarState {
  const uid = account.uid || null;
  const getToken = account.getToken ?? undefined;
  // With no way to prove who is asking there is nobody to read a radar for. That is
  // "draw nothing", not a failed read: there is nothing a second try could change.
  const signedIn = uid !== null && typeof getToken === "function";
  const authLoading = Boolean(account.loading);
  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const [result, setResult] = useState<
    | { uid: string; radar: ProbabilityRadar; unlockedNow: number | null }
    | { uid: string; failed: string }
    | null
  >(null);
  const refreshKey = options.refreshKey ?? null;

  useEffect(() => {
    if (!signedIn || !uid) return;
    const stop = new AbortController();
    let live = true;
    (async () => {
      try {
        const token = await getTokenRef.current?.();
        if (!token) throw new Error("no token");
        const read = await fetchProbabilityRadar(token, stop.signal);
        if (!live) return;
        let radar = read;
        if (read.refresh) {
          try {
            radar = await refreshProbabilityRadar(token, stop.signal);
          } catch {
            // The read worked. Show it; the edition is added on the next visit.
            radar = read;
          }
        }
        if (!live) return;
        const before = read.edition?.number ?? 0;
        const now = radar.edition?.number ?? 0;
        setResult((held) => ({
          uid,
          radar,
          // Once said on this page, it stays said until the page is left.
          unlockedNow:
            now > before ? now : held && "radar" in held && held.uid === uid ? held.unlockedNow : null,
        }));
      } catch (err) {
        if (!live || (err instanceof DOMException && err.name === "AbortError")) return;
        // Something already on screen stays there. A failed re-read is not a reason to take it away.
        setResult((held) => (held && "radar" in held && held.uid === uid ? held : { uid, failed: RADAR_LOAD_FAILED }));
      }
    })();
    return () => {
      live = false;
      stop.abort();
    };
  }, [signedIn, uid, refreshKey, attempt]);

  if (!signedIn || !uid) return authLoading ? { status: "loading" } : { status: "signed_out" };
  // Never somebody else's radar, not even for one frame after an account switch.
  if (!result || result.uid !== uid) return { status: "loading" };
  if ("failed" in result) return { status: "error", message: result.failed, retry };
  return { status: "ready", radar: result.radar, unlockedNow: result.unlockedNow };
}
