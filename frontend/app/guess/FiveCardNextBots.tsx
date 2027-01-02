"use client";

// Who plays the next cards, under an ad visitor's five-card score (#15273): a reason to come back,
// right above the way to be reminded. Half of those who get this screen before card 6 see it
// (`tomorrow_1` in `lib/guess/versions.ts`).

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

export function FiveCardNextBots({ roundKey, isToday, names, cards }: Props) {
  const on = isToday && versionOf(TOMORROW_TEST, TOMORROW_VERSIONS, roundKey) === "b";
  const line = on ? nextBotsLine(roundKey, names, cards) : null;
  const shown = line !== null;
  useEffect(() => {
    if (shown) keepNextBots(roundKey);
  }, [shown, roundKey]);

  if (!shown) return null;
  return (
    <p className="text-center text-sm font-semibold leading-snug text-text-primary" data-testid="five-card-next-bots">
      {line}
    </p>
  );
}
