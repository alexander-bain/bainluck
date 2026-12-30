/**
 * #16554 / #12288: the rank table for a hub or Discover, from what the server sends. It draws
 * `otherwise`, the card that the surface already has for #1, while the switch is off, when the
 * server sends no table, when its numbers are too old and when they can't all be true.
 */

import type { ReactNode } from "react";

import RankTableCard from "@/components/RankTableCard";
import { rankBoardFromPayload, rankTableEnabled, type RankPayload } from "@/lib/rankTablePayload";

interface RankTableFromPayloadProps {
  payload: RankPayload | null | undefined;
  /** The surface's own clock, in milliseconds, so that server and browser draw the same. */
  now: number;
  otherwise: ReactNode;
  art?: (key: string) => ReactNode;
}

export default function RankTableFromPayload({ payload, now, otherwise, art }: RankTableFromPayloadProps) {
  const board = rankTableEnabled() ? rankBoardFromPayload(payload, now, art) : null;
  return board ? <RankTableCard board={board} otherwise={otherwise} /> : <>{otherwise}</>;
}
