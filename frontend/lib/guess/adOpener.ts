// The question an ad asked, when it isn't one of the day's fifteen (#15273, ruling 915).
//
// A paid ad's link can name it: `/guess?utm_medium=paid&...&opener=boston`. That visitor answers
// the ad's question first and then plays the day's cards as they are. The question is in nobody's
// Daily: it changes no score, streak or board.
//
// It must never stand between an ad visitor and the game. When the server has no such question,
// or is slow to say, they start on the day's own card 1.
//
// Easy to undo: take `opener=` off the ad's link.

import { isPaidAdLink } from "./adLink";
import { isValidGuess } from "./engine";
import type { VersusCard } from "./types";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const OPENER_NAME = /^[a-z0-9_]{1,24}$/;
/** How long an ad visitor waits for the ad's question before the game goes on without it. */
export const AD_OPENER_TIMEOUT_MS = 2_500;

const slotFor = (name: string) => `bainluck_guess_ad_opener:${name}`;

/** The question this ad's link names, unless this phone has answered it before. */
export function adOpenerFrom(params: URLSearchParams): string | null {
  const name = params.get("opener") ?? "";
  if (!isPaidAdLink(params) || !OPENER_NAME.test(name)) return null;
  try {
    if (window.localStorage.getItem(slotFor(name))) return null;
  } catch {
    // A browser that keeps nothing asks again after a reload.
  }
  return name;
}

/** Its answer is on screen from here on, so it is not asked again. */
export function keepAdOpenerAnswered(name: string): void {
  try {
    window.localStorage.setItem(slotFor(name), "1");
  } catch {
    // Nothing is kept. The game goes on.
  }
}

function isPlayable(card: unknown): card is VersusCard {
  const { kind, prompt, options } = (card ?? {}) as Partial<VersusCard>;
  return (
    kind === "versus" &&
    typeof prompt === "string" &&
    Array.isArray(options) &&
    options.length === 2 &&
    options.every((option) => Boolean(option?.label) && Number.isFinite(option.percent)) &&
    isValidGuess(card as VersusCard, 0)
  );
}

/** The ad's question at live prices. Null, never an error, when it can't be asked now. */
export async function fetchAdOpener(name: string): Promise<VersusCard | null> {
  const request = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tooSlow = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      resolve(null);
      request.abort();
    }, AD_OPENER_TIMEOUT_MS);
  });
  const answer = (async () => {
    try {
      const res = await fetch(`${API_URL}/api/guess/openers/${name}`, { signal: request.signal, credentials: "omit" });
      if (!res.ok) return null;
      const { card } = (await res.json()) as { card?: unknown };
      return isPlayable(card) ? card : null;
    } catch {
      return null;
    }
  })();
  try {
    return await Promise.race([answer, tooSlow]);
  } finally {
    clearTimeout(timer);
  }
}
