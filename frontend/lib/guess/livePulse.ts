/**
 * Client for GET /api/guess/daily/{day_pt}/live-pulse (#15273, #16993).
 *
 * Strictly zero cookies (`credentials: "omit"`), zero localStorage or
 * sessionStorage writes, and zero client-side probability rounding: renders
 * server-allocated `frozen_display`, `now_display`, and `delta_pp` verbatim
 * (so open near-certain rows read `>99%`, never `100%`).
 */

import { API_URL } from "../api";

export type LivePulseStatus = "settled" | "moved" | "closing_soon";

export interface LivePulseItem {
  card_id: string;
  market_id: number;
  outcome_name: string;
  title: string;
  status: LivePulseStatus;
  frozen_percent: number;
  frozen_display: string;
  now_percent: number;
  now_display: string;
  delta_pp: number;
  closes_at: string | null;
  href: string;
}

/** A follow-up with its card's place in that day's cards, so a browser can keep to the ones it answered. */
export interface LivePulseCard extends LivePulseItem {
  /** From 1. */
  card_number: number;
}

export interface LivePulseResponse {
  day: string;
  frozen_at: string;
  checked_at: string;
  items: LivePulseItem[];
}

/** Points between the published chance and now that are worth telling a player about. */
export const BIG_MOVE_POINTS = 5;
const MAX_ROWS = 3;
const MAX_CARDS = 15;

const VALID_DAY_PT = /^\d{4}-\d{2}-\d{2}$/;
const VALID_STATUSES = new Set<LivePulseStatus>(["settled", "moved", "closing_soon"]);

export function isValidLivePulseItem(value: unknown): value is LivePulseItem {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.card_id === "string" &&
    item.card_id.length > 0 &&
    typeof item.market_id === "number" &&
    Number.isInteger(item.market_id) &&
    item.market_id > 0 &&
    typeof item.title === "string" &&
    item.title.trim().length > 0 &&
    typeof item.outcome_name === "string" &&
    typeof item.status === "string" &&
    VALID_STATUSES.has(item.status as LivePulseStatus) &&
    typeof item.frozen_display === "string" &&
    item.frozen_display.length > 0 &&
    typeof item.now_display === "string" &&
    item.now_display.length > 0 &&
    typeof item.delta_pp === "number" &&
    Number.isFinite(item.delta_pp) &&
    typeof item.href === "string"
  );
}

function isValidLivePulseCard(value: unknown): value is LivePulseCard {
  if (!isValidLivePulseItem(value)) return false;
  const number = (value as Partial<LivePulseCard>).card_number;
  return typeof number === "number" && Number.isInteger(number) && number >= 1 && number <= MAX_CARDS;
}

/** Allow only relative `/futures/<id>` or `/events/<id>` links. */
export function safeLivePulseHref(item: LivePulseItem): string {
  const raw = typeof item.href === "string" ? item.href.trim() : "";
  if (
    (raw.startsWith("/futures/") || raw.startsWith("/events/")) &&
    !raw.startsWith("//") &&
    !/\s/.test(raw)
  ) {
    return raw;
  }
  return `/futures/${item.market_id}`;
}

/** Format the status/move pill using server values verbatim (no re-rounding). */
export function formatLivePulseBadge(item: LivePulseItem): string {
  if (item.status === "settled") {
    if (item.now_percent === 100 || item.now_display === "100%") {
      return "Settled Yes";
    }
    if (item.now_percent === 0 || item.now_display === "0%") {
      return "Settled No";
    }
    return "Settled";
  }
  if (item.status === "closing_soon") {
    return "Closing soon";
  }
  const sign = item.delta_pp > 0 ? "+" : "";
  return `${sign}${item.delta_pp} pts`;
}

async function readPulse(dayPt: string, signal?: AbortSignal): Promise<Record<string, unknown> | null> {
  if (typeof dayPt !== "string" || !VALID_DAY_PT.test(dayPt)) {
    return null;
  }
  const url = `${API_URL}/api/guess/daily/${encodeURIComponent(dayPt)}/live-pulse`;
  try {
    const resp = await fetch(url, {
      method: "GET",
      credentials: "omit",
      cache: "no-store",
      signal,
    });
    if (!resp.ok) return null;
    const data: unknown = await resp.json();
    return data && typeof data === "object" ? (data as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/**
 * Fetch the public live pulse for a published Daily edition day (YYYY-MM-DD).
 * Fails closed to `null` on invalid day, non-OK HTTP status, malformed body,
 * empty `items`, or network/abort errors.
 */
export async function fetchDailyLivePulse(
  dayPt: string,
  options?: { signal?: AbortSignal },
): Promise<LivePulseResponse | null> {
  const data = await readPulse(dayPt, options?.signal);
  if (!data || !Array.isArray(data.items)) return null;
  const items = data.items.filter(isValidLivePulseItem);
  if (items.length === 0) return null;
  return {
    day: typeof data.day === "string" ? data.day : dayPt,
    frozen_at: typeof data.frozen_at === "string" ? data.frozen_at : "",
    checked_at: typeof data.checked_at === "string" ? data.checked_at : "",
    items,
  };
}

/**
 * Every card of that day that settled, moved or closes soon, not only the first three.
 * `null` when it can't be read, or when the server is an older one that sends no `cards`. Also when
 * they are of another set than `asOf`, the one answered here: card 3 of that day is then another card.
 */
export async function fetchDayFollowUps(
  dayPt: string,
  options?: { signal?: AbortSignal; asOf?: string | null },
): Promise<LivePulseCard[] | null> {
  const data = await readPulse(dayPt, options?.signal);
  if (!data || !Array.isArray(data.cards)) return null;
  if (options?.asOf && typeof data.as_of === "string" && data.as_of !== options.asOf) return null;
  return data.cards.filter(isValidLivePulseCard);
}

export interface SinceYouPlayed {
  settled: number;
  movedBig: number;
  rows: LivePulseCard[];
}

/** What happened to the cards this browser answered. `null` when none settled or moved by much. */
export function sinceYouPlayed(
  cards: readonly LivePulseCard[],
  answeredCardNumbers: readonly number[],
): SinceYouPlayed | null {
  const mine = cards.filter((card) => answeredCardNumbers.includes(card.card_number));
  const settled = mine.filter((card) => card.status === "settled");
  const movedBig = mine
    .filter((card) => card.status !== "settled" && Math.abs(card.delta_pp) >= BIG_MOVE_POINTS)
    .sort((a, b) => Math.abs(b.delta_pp) - Math.abs(a.delta_pp));
  if (settled.length + movedBig.length === 0) return null;
  return { settled: settled.length, movedBig: movedBig.length, rows: [...settled, ...movedBig].slice(0, MAX_ROWS) };
}
