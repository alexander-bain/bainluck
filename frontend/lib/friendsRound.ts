/**
 * The server calls behind a friends-and-family round (#16556).
 *
 * Nothing here draws anything, and nothing here knows an answer before the server
 * sends it: a pair arrives without its numbers, and they come back with the guesses.
 */

import { hasStoredAccountSession } from "@/lib/adminAccountSession";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type Side = "a" | "b";
export type Verdict = "a_better" | "b_better" | "both_great" | "both_dull";

export interface RoundOption {
  id: string;
  label: string;
}

export interface RoundCard {
  market_id: number;
  title: string;
  kind: "yes_no" | "named";
  options: RoundOption[];
  category: string | null;
  llm_sport_category: string | null;
  image_url: string | null;
  resolution_date: string | null;
}

export interface CardAnswer {
  picked: string;
  picked_label: string;
  picked_percent: number;
  favorite_label: string;
  favorite_percent: number;
  off: number;
  right: boolean;
  options: (RoundOption & { percent: number })[];
}

export type Answers = Record<Side, CardAnswer>;

export interface RoundPair {
  id: string;
  a: RoundCard;
  b: RoundCard;
  answers: Answers | null;
  verdict: Verdict | null;
}

export interface RoundResult {
  pairs: number;
  guesses: number;
  right: number;
  closest_miss: number | null;
  streak: number;
  line: string;
}

/** Why there is no round: too few good cards for anybody, or this person has played them. */
export type NoCards = "too_few" | "played";

export interface RoundPage {
  /** A paid helper. With no round here either, their page is the one that pays. */
  helper?: boolean;
  /** The owner, whose private sets live on another page. */
  owner?: boolean;
  no_cards?: NoCards;
  streak?: number;
  round?: { id: string; number: number; pairs: RoundPair[]; result: RoundResult | null } | null;
}

export type WarmUpPair = Record<Side, RoundCard>;

/** The pair to practice on, or word that no round could follow it. */
export type Opened = WarmUpPair | { no_cards: NoCards };

/** What went wrong, with the server's code so a screen can tell the cases apart. */
export class RoundError extends Error {
  constructor(
    message: string,
    /** 0 when no answer came back at all. */
    readonly status: number,
  ) {
    super(message);
  }
}

async function send<T>(path: string, body: unknown, token?: string | null): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: "POST",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new RoundError("You seem to be offline. Try again.", 0);
  }
  if (!res.ok) {
    const detail = await res.json().then(
      (answer: { detail?: unknown }) => answer?.detail,
      () => null,
    );
    throw new RoundError(
      typeof detail === "string" ? detail : "That did not work. Try again.",
      res.status,
    );
  }
  return (await res.json()) as T;
}

const BASE = "/api/auth/friends";

// A link's code is sent as `token`, a name the server's error reporter always removes.
export const openLink = (code: string) => send<Opened>(`${BASE}/open`, { token: code });

export const answerWarmUp = (code: string, pair: WarmUpPair, picks: Record<Side, string>) =>
  send<Answers>(`${BASE}/warm-up`, {
    token: code,
    a: { market_id: pair.a.market_id, option: picks.a },
    b: { market_id: pair.b.market_id, option: picks.b },
  });

export const dealRound = (token: string) => send<RoundPage>(`${BASE}/round`, {}, token);

export const saveGuesses = (
  token: string,
  pairId: string,
  picks: Record<Side, string>,
  playMs: number,
) => send<Answers>(`${BASE}/guesses`, { pair_id: pairId, ...picks, play_ms: playMs }, token);

export const savePick = (token: string, pairId: string, verdict: Verdict) =>
  send<{ result: RoundResult | null }>(`${BASE}/pick`, { pair_id: pairId, verdict }, token);

const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

/**
 * Let a signed-in account in through its link.
 *
 * A first sign-in makes the account in the background, so this can get there
 * before the account does. The server then says 401. Making the account here, and
 * asking again, is safe however often it happens.
 */
export async function joinRound(token: string, code: string, seen: number[]): Promise<RoundPage> {
  for (let wait = 400; ; wait *= 2) {
    try {
      return await send<RoundPage>(`${BASE}/join`, { token: code, seen }, token);
    } catch (err) {
      if (!(err instanceof RoundError) || err.status !== 401) throw err;
      if (wait > 1600) throw new RoundError("Your account is not ready yet. Try again in a minute.", 503);
      await send("/api/auth/google", { id_token: token }).catch(() => undefined);
      await pause(wait);
    }
  }
}

/** The signed-in account's token, or null. Never loads the sign-in code for a newcomer. */
export async function accountToken({ justSignedIn = false } = {}): Promise<string | null> {
  if (!justSignedIn && !hasStoredAccountSession(SIGNED_IN_MARKER, BACKEND_AUTH_KEY)) return null;
  try {
    return await (await import("@/lib/firebase")).getIdTokenAfterAuthReady();
  } catch {
    return null;
  }
}
