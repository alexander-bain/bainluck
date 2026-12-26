"use client";

import { useEffect, useReducer, useRef } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import { API_URL } from "@/lib/api";
import { type PlayChances, readPlayChances } from "@/lib/guess/playChances";

type GetToken = () => Promise<string | null>;

/**
 * What has been asked, by account and game. It outlives a page, so when the start page has
 * asked about today's Daily its first card already has the number. One game is asked about
 * once, so a number never moves while somebody plays.
 */
const asked = new Map<string, { answer: PlayChances | null; settled: Promise<void> }>();

/** Other people join a Showdown between two visits to its link, so its answer is good for one visit. */
const forOneVisit = (ask: string) => ask.startsWith("showdown=");

function askServer(wanted: string, ask: string, getToken: GetToken) {
  const read = async () => {
    try {
      const token = await getToken();
      if (!token) return;
      const res = await fetch(`${API_URL}/api/radar/chances?${ask}`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (res.ok) entry.answer = readPlayChances(await res.json());
    } catch {
      // Not read. The card is whole without it, so nothing is said.
    }
  };
  const entry: { answer: PlayChances | null; settled: Promise<void> } = { answer: null, settled: Promise.resolve() };
  asked.set(wanted, entry);
  entry.settled = read().then(() => {
    // The next screen may ask again. A later visit may have asked already, and that answer stays.
    if (!entry.answer && asked.get(wanted) === entry) asked.delete(wanted);
  });
  return entry;
}

/**
 * The signed-in player's own chances in one game, from `GET /api/radar/chances` (#16674).
 *
 * `ask` says which game (`askAboutDay`, `askAboutRound` or `askAboutCards`). Null asks nothing.
 * The answer is null whenever there is nothing to show: signed out, still loading, or not
 * read. One account's answer is never shown to another.
 */
export function usePlayChances(ask: string | null): PlayChances | null {
  const auth = useOptionalAuthContext();
  const uid = auth?.isAuthenticated ? (auth.user?.uid ?? null) : null;
  const wanted = uid && ask ? `${uid} ${ask}` : null;
  const getToken = useRef<GetToken | undefined>(auth?.getToken);
  getToken.current = auth?.getToken;
  const [, redraw] = useReducer((n: number) => n + 1, 0);

  useEffect(() => {
    if (!wanted || !ask) return;
    let here = true;
    const entry = asked.get(wanted) ?? askServer(wanted, ask, async () => (await getToken.current?.()) ?? null);
    if (!entry.answer) {
      void entry.settled.then(() => {
        if (here && entry.answer) redraw();
      });
    }
    return () => {
      here = false;
      if (forOneVisit(ask)) asked.delete(wanted);
    };
  }, [ask, wanted]);

  return wanted ? (asked.get(wanted)?.answer ?? null) : null;
}

export function _resetPlayChancesForTest(): void {
  asked.clear();
}
