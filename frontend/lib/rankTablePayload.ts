/**
 * #16554 / #12288: what the server sends for the table of who is #1, #2 and #3, and the board
 * that `RankTableCard` draws from it. The server's side is `backend/app/utils/rank_table_payload.py`.
 *
 * Nothing sends this yet, and the switch is off.
 */

import type { ReactNode } from "react";

import type { RankBoard, RankChance } from "@/lib/rankTable";

/** A chance as the market's own page has it, with the whole percent that the page prints. */
export interface SentChance {
  probability: number;
  rendered_percent: number;
}

export interface RankTablePayload {
  kind: "rank_table";
  title: string;
  subject: string;
  /** The one period of all places, in a reader's words. */
  period: string;
  /** `total` is everybody's chances of the place together, also of those who are not in `rows`. */
  places: { place: number; market_id: string; highest: SentChance; total: number }[];
  rows: { name: string; detail: string | null; art_key: string | null; chances: SentChance[] }[];
  /** The most that one contender who is not in `rows` has over all places together. */
  most_outside: number;
  /** From this time on a chance may be a day old, or a market closed, and the table is dropped. */
  good_until: string;
}

/** No table: show the ordinary card of the #1 market. */
export interface RankFallbackPayload {
  kind: "ranked_fallback";
  market_id: string | null;
  reason: string;
}

export type RankPayload = RankTablePayload | RankFallbackPayload;

/** One setting for the website and the server. Off unless it is exactly "1". */
export const rankTableEnabled = () => process.env.NEXT_PUBLIC_RANK_TABLE === "1";

const chance = (sent: SentChance | null | undefined): RankChance | null =>
  sent ? { probability: sent.probability, renderedPercent: sent.rendered_percent } : null;

/**
 * The board for `RankTableCard`, or null when there is none to draw at this time. The card checks
 * the numbers itself. `art` turns a row's key into a picture that the surface has verified.
 */
export function rankBoardFromPayload(
  payload: RankPayload | null | undefined,
  now: number,
  art?: (key: string) => ReactNode,
): RankBoard | null {
  // A time that can't be read is not a time in the future.
  if (payload?.kind !== "rank_table" || !(Date.parse(payload.good_until) > now)) return null;
  const { title, subject, period, places, rows, most_outside } = payload;
  // Without these nobody knows if those who were left out can have what the lists say.
  if (![most_outside, ...places.map(({ total }) => total)].every(Number.isFinite)) return null;
  return {
    title,
    subject,
    mostOutside: most_outside,
    places: places.map(({ place, market_id, highest, total }) => ({
      place,
      period,
      marketId: market_id,
      highest: chance(highest),
      total,
    })),
    rows: rows.map((row) => ({
      name: row.name,
      detail: row.detail ?? undefined,
      art: row.art_key && art ? art(row.art_key) : undefined,
      chances: row.chances.map(chance),
    })),
  };
}
