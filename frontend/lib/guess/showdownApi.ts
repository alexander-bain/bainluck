// Client helpers for link-shared 10-card Showdown rounds (#15350, Calls 272 & 273).
// All responses use `Cache-Control: no-store`. Answers and Pure Luck's draws are
// withheld by the server until the caller submits a seat entry.

import { API_URL } from "../api";
import { GuessApiError, readErrorInfo } from "./api";
import { loadCardsMetInDaily } from "./rodeoStorage";

export const SHOWDOWN_ROUND_CODE_RE = /^[A-Za-z0-9_-]{4,32}$/;

export interface ShowdownPublicCard {
  id: string;
  card_id?: number;
  prompt: string;
  sub: string;
  topic: string;
  emoji?: string;
}

export interface ShowdownAnsweredCard extends ShowdownPublicCard {
  answer: number;
}

export interface ShowdownSeatSummary {
  seat_number: number;
  nickname: string;
  submitted_at: string;
}

export interface ShowdownSeatSubmission extends ShowdownSeatSummary {
  guesses: number[];
}

export interface ShowdownRankingRow {
  seat_number: number;
  nickname: string;
  cards_won: number;
  total_miss: number;
}

export interface ShowdownRoundResult {
  rankings: ShowdownRankingRow[];
  winner_seat_numbers: number[];
  is_tie: boolean;
  pure_luck: {
    total_miss: number;
  };
}

export interface ShowdownRoundCreateResponse {
  round_code: string;
  share_path: string;
  cards: ShowdownPublicCard[];
  created_at: string;
  expires_at: string;
}

export interface ShowdownUnsubmittedRoundView {
  round_code: string;
  share_path: string;
  created_at: string;
  expires_at: string;
  seat_count: number;
  seats_remaining: number;
  cards: ShowdownPublicCard[];
  seats: ShowdownSeatSummary[];
  viewer_seat?: undefined;
}

export interface ShowdownSubmittedRoundView {
  round_code: string;
  share_path: string;
  created_at: string;
  expires_at: string;
  seat_count: number;
  seats_remaining: number;
  viewer_seat: number;
  cards: ShowdownAnsweredCard[];
  luck_guesses: number[];
  seats: ShowdownSeatSubmission[];
  result: ShowdownRoundResult;
  rematch_round_code: string | null;
}

export type ShowdownRoundView = ShowdownUnsubmittedRoundView | ShowdownSubmittedRoundView;

export interface ShowdownRematchResponse {
  round_code: string;
  share_path: string;
  parent_round_code: string;
  created_at: string;
  expires_at: string;
}

export function isValidShowdownRoundCode(code: string | null | undefined): code is string {
  return typeof code === "string" && SHOWDOWN_ROUND_CODE_RE.test(code);
}

/** Generate a URL-safe client token of at least 20 characters for seat/create replay safety. */
export function newShowdownToken(prefix = "st"): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID().replace(/-/g, "")}`;
  }
  const ts = Date.now().toString(36);
  let rand = "";
  while (rand.length < 16) {
    rand += Math.random().toString(36).slice(2);
  }
  return `${prefix}-${ts}-${rand.slice(0, 16)}`;
}

/** The server keeps this many; anything older is dropped before it is sent. */
const SEEN_CARDS_SENT = 300;

/**
 * The server's numbers for the cards this device has seen, most recent last.
 * The page's own starter cards have no server number and are left out.
 */
export function serverCardIds(seenIds: readonly string[]): number[] {
  const numbers: number[] = [];
  for (const id of seenIds) {
    const match = /^srv-([1-9]\d{0,8})$/.exec(id);
    if (match) numbers.push(Number(match[1]));
  }
  return numbers.slice(-SEEN_CARDS_SENT);
}

/**
 * `{ seen_card_ids }`, or nothing for a device that has seen no server card.
 * Cards met in the Daily go in as the ones seen longest ago: the server deals
 * them after every new card and before one that was dealt here (#15481).
 */
function seenCardsField(seenIds: readonly string[] = []): { seen_card_ids?: number[] } {
  const dealt = new Set(seenIds);
  const numbers = serverCardIds([...loadCardsMetInDaily().filter((id) => !dealt.has(id)), ...seenIds]);
  return numbers.length > 0 ? { seen_card_ids: numbers } : {};
}

/**
 * Deal a fresh 10-card server Showdown round (public card fields only until
 * entry). `seenIds` lets the server leave out cards this device has shown.
 */
export async function createShowdownRound(
  createKey?: string | null,
  seenIds?: readonly string[],
): Promise<ShowdownRoundCreateResponse> {
  const cleanKey = typeof createKey === "string" && createKey.trim() ? createKey.trim() : null;
  const res = await fetch(`${API_URL}/api/guess/showdown/rounds`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(cleanKey ? { "X-Showdown-Create-Key": cleanKey } : {}),
    },
    body: JSON.stringify({ ...(cleanKey ? { create_key: cleanKey } : {}), ...seenCardsField(seenIds) }),
    cache: "no-store",
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not deal a shared Showdown round right now.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  const data = (await res.json()) as ShowdownRoundCreateResponse;
  if (!data || !isValidShowdownRoundCode(data.round_code) || !Array.isArray(data.cards) || data.cards.length !== 10) {
    throw new GuessApiError(502, "Unexpected Showdown round response.");
  }
  return data;
}

/** Read a shared Showdown round; passes any saved seat token to unlock results after playing. */
export async function fetchShowdownRound(
  roundCode: string,
  seatToken?: string | null,
  signal?: AbortSignal,
): Promise<ShowdownRoundView> {
  if (!isValidShowdownRoundCode(roundCode)) {
    throw new GuessApiError(404, "Showdown round not found.");
  }
  const cleanToken = typeof seatToken === "string" && seatToken.trim().length >= 16 ? seatToken.trim() : null;
  const res = await fetch(`${API_URL}/api/guess/showdown/rounds/${encodeURIComponent(roundCode)}`, {
    method: "GET",
    headers: cleanToken ? { "X-Showdown-Seat-Token": cleanToken } : undefined,
    cache: "no-store",
    signal,
  });
  if (!res.ok) {
    const fallback =
      res.status === 410
        ? "This Showdown link has expired."
        : res.status === 404
          ? "Showdown round not found."
          : "Could not open this Showdown round right now.";
    const info = await readErrorInfo(res, fallback);
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as ShowdownRoundView;
}

/**
 * Submit 10 guesses for one seat on a shared Showdown round, unlocking answers
 * and Pure Luck's draws. `seenIds` is held with the round so that a rematch
 * leaves out cards this player has seen, whoever starts it.
 */
export async function submitShowdownEntry(
  roundCode: string,
  payload: { nickname: string; guesses: number[]; seatToken: string; seenIds?: readonly string[] },
): Promise<ShowdownSubmittedRoundView> {
  if (!isValidShowdownRoundCode(roundCode)) {
    throw new GuessApiError(404, "Showdown round not found.");
  }
  const cleanToken = payload.seatToken.trim();
  const res = await fetch(`${API_URL}/api/guess/showdown/rounds/${encodeURIComponent(roundCode)}/entries`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Showdown-Seat-Token": cleanToken,
    },
    body: JSON.stringify({
      nickname: payload.nickname,
      guesses: payload.guesses,
      seat_token: cleanToken,
      ...seenCardsField(payload.seenIds),
    }),
    cache: "no-store",
  });
  if (!res.ok) {
    const fallback =
      res.status === 410
        ? "This Showdown link has expired."
        : res.status === 404
          ? "Showdown round not found."
          : "Could not save your guesses right now. Try again.";
    const info = await readErrorInfo(res, fallback);
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as ShowdownSubmittedRoundView;
}

/** Create or retrieve the single rematch round linked from a completed Showdown round. */
export async function createShowdownRematch(
  roundCode: string,
  seatToken: string,
  seenIds?: readonly string[],
): Promise<ShowdownRematchResponse> {
  if (!isValidShowdownRoundCode(roundCode)) {
    throw new GuessApiError(404, "Showdown round not found.");
  }
  const cleanToken = seatToken.trim();
  const res = await fetch(`${API_URL}/api/guess/showdown/rounds/${encodeURIComponent(roundCode)}/rematch`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Showdown-Seat-Token": cleanToken,
    },
    body: JSON.stringify(seenCardsField(seenIds)),
    cache: "no-store",
  });
  if (!res.ok) {
    const info = await readErrorInfo(res, "Could not start a rematch right now. Try again.");
    throw new GuessApiError(res.status, info.detail, info.reason);
  }
  return (await res.json()) as ShowdownRematchResponse;
}
