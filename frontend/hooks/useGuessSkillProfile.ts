"use client";

import { useEffect, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { API_URL } from "@/lib/api";
import { isValidGuessSkillProfile, type GuessSkillProfile } from "@/lib/guess/skillProfile";

const ISO_DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Fetches the signed-in player's hierarchical skill profile from
 * `GET /api/radar/skill` (#16674).
 *
 * - Signed out -> returns `null` and makes zero network requests.
 * - Accepts `excludeDay` (`YYYY-MM-DD`) so a Daily edition's own saved answers
 *   are excluded before, during, and after save/reopen — keeping earlier chart
 *   estimates immutable (#16694).
 * - Fetches once per `(uid, excludeDay)` and never reloads on post-save stats
 *   refreshes, so a completed round's odds never shift retroactively.
 * - Any error, non-200, abort, or unrecognized payload (e.g. generic Jest mocks)
 *   -> silently returns `null` so gameplay is never interrupted.
 * - Never returns a previous account's profile after a `uid` switch.
 */
export function useGuessSkillProfile(
  options: { excludeDay?: string | null; refreshKey?: string | number | null } = {},
): GuessSkillProfile | null {
  const auth = useOptionalAuthContext();
  const uid = auth?.isAuthenticated ? (auth.user?.uid ?? null) : null;
  const getToken = auth?.getToken;
  const signedIn = uid !== null && typeof getToken === "function";
  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  const excludeDay =
    options.excludeDay && ISO_DAY_RE.test(options.excludeDay) ? options.excludeDay : null;
  const refreshKey = options.refreshKey ?? null;
  const scopeKey = signedIn && uid ? `${uid}:${excludeDay ?? ""}` : null;

  const [state, setState] = useState<{ scopeKey: string; profile: GuessSkillProfile | null } | null>(null);

  useEffect(() => {
    if (!signedIn || !uid || !scopeKey) return;
    const stop = new AbortController();
    let live = true;
    (async () => {
      try {
        const token = await getTokenRef.current?.();
        if (!token || !live) return;
        const qs = excludeDay ? `?exclude_day=${encodeURIComponent(excludeDay)}` : "";
        const res = await fetch(`${API_URL}/api/radar/skill${qs}`, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          signal: stop.signal,
        });
        if (!res.ok || !live) return;
        const data: unknown = await res.json();
        if (!live) return;
        if (isValidGuessSkillProfile(data)) {
          setState({ scopeKey, profile: data });
        }
      } catch {
        // Silent fallback: personal hit-chance and skill weighting are optional enhancements.
      }
    })();
    return () => {
      live = false;
      stop.abort();
    };
  }, [signedIn, uid, scopeKey, excludeDay, refreshKey]);

  if (!scopeKey || !state || state.scopeKey !== scopeKey) return null;
  return state.profile;
}
