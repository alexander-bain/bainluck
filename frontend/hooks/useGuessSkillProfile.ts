"use client";

import { useEffect, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { API_URL } from "@/lib/api";
import { isValidGuessSkillProfile, type GuessSkillProfile } from "@/lib/guess/skillProfile";

/**
 * Fetches the signed-in player's hierarchical skill profile from
 * `GET /api/radar/skill` (#16674).
 *
 * - Signed out -> returns `null` and makes zero network requests.
 * - Any error, non-200, abort, or unrecognized payload (e.g. generic Jest mocks)
 *   -> silently returns `null` so gameplay is never interrupted.
 * - Never returns a previous account's profile after a `uid` switch.
 */
export function useGuessSkillProfile(
  options: { refreshKey?: string | number | null } = {},
): GuessSkillProfile | null {
  const auth = useOptionalAuthContext();
  const uid = auth?.isAuthenticated ? (auth.user?.uid ?? null) : null;
  const getToken = auth?.getToken;
  const signedIn = uid !== null && typeof getToken === "function";
  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  const [state, setState] = useState<{ uid: string; profile: GuessSkillProfile | null } | null>(null);
  const refreshKey = options.refreshKey ?? null;

  useEffect(() => {
    if (!signedIn || !uid) return;
    const stop = new AbortController();
    let live = true;
    (async () => {
      try {
        const token = await getTokenRef.current?.();
        if (!token || !live) return;
        const res = await fetch(`${API_URL}/api/radar/skill`, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          signal: stop.signal,
        });
        if (!res.ok || !live) return;
        const data: unknown = await res.json();
        if (!live) return;
        if (isValidGuessSkillProfile(data)) {
          setState({ uid, profile: data });
        }
      } catch {
        // Silent fallback: personal hit-chance and skill weighting are optional enhancements.
      }
    })();
    return () => {
      live = false;
      stop.abort();
    };
  }, [signedIn, uid, refreshKey]);

  if (!signedIn || !uid || !state || state.uid !== uid) return null;
  return state.profile;
}
