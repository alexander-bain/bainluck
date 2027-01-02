"use client";

// Who plays the next game's cards, on an ad visitor's stop after card 10 (#15273): a reason to come
// back, for those who leave there too. Half of them see it (`tomorrow_2` in `lib/guess/versions.ts`).

import { useEffect } from "react";

import { keepNextBots, nextBotsLine } from "@/lib/guess/nextBots";
import { TOMORROW_TEST, TOMORROW_VERSIONS, versionOf } from "@/lib/guess/versions";

interface Props {
  roundKey: string;
  isToday: boolean;
  /** The bots that played today's cards. */
  names: readonly string[];
  cards: number;
}

export function NextGameBots({ roundKey, isToday, names, cards }: Props) {
  const on = isToday && versionOf(TOMORROW_TEST, TOMORROW_VERSIONS, roundKey) === "b";
  const line = on ? nextBotsLine(roundKey, names, cards) : null;
  const shown = line !== null;
  useEffect(() => {
    if (shown) keepNextBots(roundKey);
  }, [shown, roundKey]);

  if (!shown) return null;
  return (
    <p className="mt-3 text-center text-sm font-semibold leading-snug text-text-primary" data-testid="next-game-bots">
      {line}
    </p>
  );
}
